"""Refresh A-share benchmark (HS300 & CSI All Share) and 31 Shenwan Level-1 3Y turnover crowding percentiles."""
from __future__ import annotations

import argparse
import csv
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.store import MARKET_PATH, atomic_write_json

BEIJING = timezone(timedelta(hours=8))

# Standard 31 Shenwan Level-1 Industry Codes -> Exact Canonical Names
SW_L1_CODES = {
    "801010": "农林牧渔", "801030": "基础化工", "801040": "钢铁", "801050": "有色金属",
    "801080": "电子", "801110": "家用电器", "801120": "食品饮料", "801130": "纺织服饰",
    "801140": "轻工制造", "801150": "医药生物", "801160": "公用事业", "801170": "交通运输",
    "801180": "房地产", "801200": "商贸零售", "801210": "社会服务", "801230": "综合",
    "801710": "建筑材料", "801720": "建筑装饰", "801730": "电力设备", "801740": "国防军工",
    "801750": "计算机", "801760": "传媒", "801770": "通信", "801780": "银行",
    "801790": "非银金融", "801880": "汽车", "801890": "机械设备", "801950": "煤炭",
    "801960": "石油石化", "801970": "环保", "801980": "美容护理",
}


def percentile_rank(series: list[float], latest: float) -> float:
    if not series:
        return 50.0
    below = sum(1 for x in series if x <= latest)
    return round((below / len(series)) * 100.0, 1)


def _fetch_hs300_sina_direct(cutoff_date: str) -> list[dict]:
    """Direct Sina KLine fallback for HS300 daily closes (zero third-party dependency)."""
    import re
    import urllib.request

    url = (
        "https://quotes.sina.cn/cn/api/jsonp_v2.php/"
        "var%20_sh000300_day=/CN_MarketDataService.getKLineData"
        "?symbol=sh000300&scale=240&ma=no&datalen=300"
    )
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn/"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        txt = resp.read().decode("utf-8", errors="ignore")
    m = re.search(r"\[.*\]", txt, re.S)
    if not m:
        return []
    rows = json.loads(m.group(0))
    series = []
    for row in rows:
        d_str = str(row.get("day", ""))[:10]
        if len(d_str) == 10 and d_str >= cutoff_date:
            series.append({"date": d_str, "close": round(float(row["close"]), 2)})
    series.sort(key=lambda x: x["date"])
    return series


def _fetch_hs300_history(ak, cutoff_date: str) -> list[dict]:
    """Fetch HS300 daily close via AKShare 1.20+ interfaces with direct Sina fallback."""
    start_compact = cutoff_date.replace("-", "")
    attempts = [
        ("index_zh_daily_sina", lambda fn: fn(symbol="sh000300")),
        ("stock_zh_index_daily", lambda fn: fn(symbol="sh000300")),
        ("index_zh_daily_tx", lambda fn: fn(symbol="sh000300")),
        ("index_zh_hist_em", lambda fn: fn(symbol="000300", period="daily", start_date=start_compact)),
        ("index_zh_a_hist", lambda fn: fn(symbol="000300", period="daily", start_date=start_compact)),
    ]
    errors: list[str] = []
    best_series: list[dict] = []
    for fn_name, call in attempts:
        fn = getattr(ak, fn_name, None) if ak is not None else None
        if fn is None:
            continue
        try:
            df = call(fn)
            if df is None or df.empty:
                continue
            date_col = "日期" if "日期" in df.columns else "date"
            close_col = "收盘" if "收盘" in df.columns else "close"
            series = []
            for _, row in df.iterrows():
                d_str = str(row[date_col])[:10]
                if d_str < cutoff_date:
                    continue
                series.append({"date": d_str, "close": round(float(row[close_col]), 2)})
            if series:
                series.sort(key=lambda x: x["date"])
                if not best_series or series[-1]["date"] > best_series[-1]["date"]:
                    best_series = series
                break
        except Exception as exc:
            errors.append(f"{fn_name}:{type(exc).__name__}")
    # Also check direct Sina KLine if AKShare failed or returned a stale tail
    try:
        direct = _fetch_hs300_sina_direct(cutoff_date)
        if direct and (not best_series or direct[-1]["date"] > best_series[-1]["date"]):
            best_series = direct
    except Exception as exc:
        errors.append(f"sina_direct:{type(exc).__name__}")
    if best_series:
        return best_series
    raise RuntimeError(f"HS300 history fetch failed ({', '.join(errors) or 'no_interface'})")


def _fetch_sw_week_prev_close(code: str, target_date: str) -> float | None:
    """Recover exact prior week-end close (closeindex - hike) from Shenwan's official WEEK endpoint."""
    import ssl
    import time
    import urllib.request

    url = f"https://www.swsresearch.com/institute-sw/api/index_publish/trend/?swindexcode={code}&period=WEEK"
    ctx = ssl._create_unverified_context()
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
                rows = json.loads(resp.read().decode("utf-8")).get("data") or []
            for row in rows:
                if str(row.get("bargaindate", ""))[:10] == target_date:
                    c_now = float(row["closeindex"])
                    hike = float(row["hike"])
                    prev_close = round(c_now - hike, 2)
                    return prev_close if prev_close > 0 else None
            return None
        except Exception as exc:
            last_exc = exc
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
    if last_exc:
        raise last_exc
    return None


def _is_week_end_boundary(cal_days: list[str], base_idx: int, target_idx: int) -> bool:
    """Return True iff base_idx is the last trading day of the prior ISO week and target_idx ends the next."""
    if base_idx < 0 or target_idx >= len(cal_days) or target_idx - base_idx != 5:
        return False
    base_wk = date.fromisoformat(cal_days[base_idx]).isocalendar()[:2]
    first_next_wk = date.fromisoformat(cal_days[base_idx + 1]).isocalendar()[:2]
    target_wk = date.fromisoformat(cal_days[target_idx]).isocalendar()[:2]
    if base_wk == first_next_wk or first_next_wk != target_wk:
        return False
    if target_idx + 1 < len(cal_days):
        after_wk = date.fromisoformat(cal_days[target_idx + 1]).isocalendar()[:2]
        if after_wk == target_wk:
            return False
    return True


def build_sw_crowding_series(
    daily_sector_amt: dict[str, dict[str, float]],
    close_history_by_sec: dict[str, list[tuple[str, float]]],
    *,
    history_weeks: int = 24,
    trading_days: list[str] | None = None,
) -> tuple[str, dict, dict[str, dict]]:
    """Compute point-in-time 3Y Shenwan crowding snapshots with strictly zero lookahead.

    5-day returns (ret_5d_pct) are strictly anchored to the official A-share trading calendar
    (`trading_days[idx - 5]`) when provided; if the exact base trading day's close is missing,
    ret_5d_pct is left None rather than substituting an earlier trading day's close.

    Returns (sw_crowding_as_of, latest_sw_crowding, sw_crowding_history_by_date).
    """
    complete_days = sorted(d for d, m in daily_sector_amt.items() if len(m) >= 28)
    if not complete_days:
        raise ValueError("Insufficient Shenwan Level-1 daily history returned")

    valid_days: list[str] = []
    daily_shares: dict[str, dict[str, float]] = {}
    for d_str in complete_days:
        day_map = daily_sector_amt[d_str]
        total_amt = sum(day_map.values())
        if total_amt <= 0:
            continue
        valid_days.append(d_str)
        daily_shares[d_str] = {
            sw_name: (amt / total_amt) * 100.0
            for sw_name, amt in day_map.items()
        }

    if not valid_days:
        raise ValueError("Insufficient positive Shenwan Level-1 daily turnover returned")

    as_of = valid_days[-1]

    # Pick the last complete trading day of each ISO week for the most recent `history_weeks`
    week_end_day: dict[tuple[int, int], str] = {}
    for d_str in valid_days:
        iso_y, iso_w, _ = date.fromisoformat(d_str).isocalendar()
        week_end_day[(iso_y, iso_w)] = d_str
    selected_dates = sorted(week_end_day.values())[-history_weeks:]
    if as_of not in selected_dates:
        selected_dates.append(as_of)

    close_by_sec_date: dict[str, dict[str, float]] = {}
    sorted_closes: dict[str, list[tuple[str, float]]] = {}
    for sw_name, pts in close_history_by_sec.items():
        dedup = {d_str: float(val) for d_str, val in pts if val is not None}
        close_by_sec_date[sw_name] = dedup
        sorted_closes[sw_name] = sorted(dedup.items())

    cal_days = sorted(set(trading_days)) if trading_days else []
    cal_pos = {d: i for i, d in enumerate(cal_days)}

    history: dict[str, dict] = {}
    for target_d in selected_dates:
        win_start = (date.fromisoformat(target_d) - timedelta(days=365 * 3)).isoformat()
        window_days = [d for d in valid_days if win_start <= d <= target_d]
        day_shares = daily_shares[target_d]
        snap: dict[str, dict] = {}
        for code, sw_name in SW_L1_CODES.items():
            if sw_name not in day_shares:
                continue
            latest_share = day_shares[sw_name]
            hist = [daily_shares[d][sw_name] for d in window_days if sw_name in daily_shares[d]]
            pct = percentile_rank(hist, latest_share) if hist else None

            sec_closes = close_by_sec_date.get(sw_name, {})
            c_now = sec_closes.get(target_d)
            ret_5d = None
            if c_now is not None:
                if cal_days:
                    t_idx = cal_pos.get(target_d)
                    if t_idx is not None and t_idx >= 5:
                        base_d = cal_days[t_idx - 5]
                        c_base = sec_closes.get(base_d)
                        if c_base is not None and c_base > 0:
                            ret_5d = round(((c_now / c_base) - 1.0) * 100.0, 2)
                else:
                    closes = [pt for pt in sorted_closes.get(sw_name, []) if pt[0] <= target_d]
                    if len(closes) >= 6 and closes[-1][0] == target_d and closes[-6][1] > 0:
                        ret_5d = round(((closes[-1][1] / closes[-6][1]) - 1.0) * 100.0, 2)

            snap[sw_name] = {
                "code": code + ".SI",
                "turnover_share_pct": round(latest_share, 2),
                "crowding_percentile_3y": pct,
                "ret_5d_pct": ret_5d,
            }
        history[target_d] = snap

    return as_of, history[as_of], history


def merge_market_snapshots(
    existing: dict,
    fresh: dict,
    *,
    max_history_dates: int = 36,
    max_close_dates: int = 60,
) -> dict:
    """Merge freshly fetched market benchmark into existing snapshot without regressing either feed."""
    is_demo_seed = "演示" in str(existing.get("source_note") or "")
    if not existing or is_demo_seed:
        return fresh

    ex_hs_hist = existing.get("hs300_history") or []
    fr_hs_hist = fresh.get("hs300_history") or []
    ex_hs_date = existing.get("hs300_as_of") or (ex_hs_hist[-1]["date"] if ex_hs_hist else None)
    fr_hs_date = fresh.get("hs300_as_of") or (fr_hs_hist[-1]["date"] if fr_hs_hist else None)

    if ex_hs_date and (not fr_hs_date or fr_hs_date < ex_hs_date):
        hs300_as_of = ex_hs_date
        hs300_latest = existing.get("hs300_latest")
        hs300_history = ex_hs_hist
    else:
        hs300_as_of = fr_hs_date
        hs300_latest = fresh.get("hs300_latest")
        hs300_history = fr_hs_hist

    ex_sw_date = existing.get("sw_crowding_as_of") or existing.get("as_of")
    fr_sw_date = fresh.get("sw_crowding_as_of") or fresh.get("as_of")

    merged_sw_hist: dict[str, dict] = {}
    if isinstance(existing.get("sw_crowding_history"), dict):
        for d_str, sec_map in existing["sw_crowding_history"].items():
            if isinstance(d_str, str) and isinstance(sec_map, dict) and sec_map:
                merged_sw_hist[d_str] = sec_map
    if ex_sw_date and isinstance(existing.get("sw_crowding"), dict) and existing["sw_crowding"]:
        merged_sw_hist.setdefault(ex_sw_date, existing["sw_crowding"])
    if isinstance(fresh.get("sw_crowding_history"), dict):
        for d_str, sec_map in fresh["sw_crowding_history"].items():
            if isinstance(d_str, str) and isinstance(sec_map, dict) and sec_map:
                merged_sw_hist[d_str] = sec_map
    if fr_sw_date and isinstance(fresh.get("sw_crowding"), dict) and fresh["sw_crowding"]:
        merged_sw_hist[fr_sw_date] = fresh["sw_crowding"]

    keep_dates = sorted(merged_sw_hist.keys())[-max_history_dates:]
    merged_sw_hist = {d_str: merged_sw_hist[d_str] for d_str in keep_dates}

    # Union rolling official Shenwan daily closes so previously captured sessions survive upstream drops
    merged_closes: dict[str, dict[str, float]] = {}
    for src in (existing.get("sw_daily_closes"), fresh.get("sw_daily_closes")):
        if isinstance(src, dict):
            for d_str, sec_closes in src.items():
                if isinstance(d_str, str) and isinstance(sec_closes, dict):
                    bucket = merged_closes.setdefault(d_str, {})
                    for sw_name, val in sec_closes.items():
                        if isinstance(val, (int, float)) and val > 0:
                            bucket[sw_name] = round(float(val), 2)
    keep_close_dates = sorted(merged_closes.keys())[-max_close_dates:]
    merged_closes = {d_str: merged_closes[d_str] for d_str in keep_close_dates}

    # Reconcile ret_5d_pct for all retained dates covered by the official HS300 trading calendar & close cache
    cal_days = sorted({pt["date"] for pt in hs300_history if isinstance(pt, dict) and pt.get("date")})
    if merged_closes and len(cal_days) >= 6:
        cal_pos = {d: i for i, d in enumerate(cal_days)}
        for d_str, sec_map in merged_sw_hist.items():
            t_idx = cal_pos.get(d_str)
            if t_idx is None or t_idx < 5 or d_str not in merged_closes:
                continue
            base_d = cal_days[t_idx - 5]
            base_closes = merged_closes.get(base_d, {})
            now_closes = merged_closes.get(d_str, {})
            reconciled: dict[str, dict] = {}
            for sw_name, info in sec_map.items():
                c_now = now_closes.get(sw_name)
                c_base = base_closes.get(sw_name)
                if c_now is not None and c_base is not None and c_base > 0:
                    ret_5d = round(((c_now / c_base) - 1.0) * 100.0, 2)
                else:
                    ret_5d = None
                reconciled[sw_name] = {**info, "ret_5d_pct": ret_5d}
            merged_sw_hist[d_str] = reconciled

    if ex_sw_date and (not fr_sw_date or fr_sw_date < ex_sw_date):
        sw_as_of = ex_sw_date
        sw_crowding = merged_sw_hist.get(ex_sw_date) or existing.get("sw_crowding", {})
    else:
        sw_as_of = fr_sw_date
        sw_crowding = merged_sw_hist.get(fr_sw_date) or fresh.get("sw_crowding", {})

    out = {
        "as_of": sw_as_of,
        "hs300_as_of": hs300_as_of,
        "sw_crowding_as_of": sw_as_of,
        "source_note": fresh.get("source_note") or existing.get("source_note"),
        "hs300_latest": hs300_latest,
        "hs300_history": hs300_history,
        "sw_crowding": sw_crowding,
        "sw_crowding_history": merged_sw_hist,
    }
    if merged_closes:
        out["sw_daily_closes"] = merged_closes
    return out


def _fetch_sw_daily_rows(ak, code: str) -> list[tuple[str, float, float]]:
    """Fetch (date, amt, close) rows for one Shenwan Level-1 index via AKShare or direct official API."""
    import ssl
    import time
    import urllib.request

    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            if ak is not None and hasattr(ak, "index_hist_sw"):
                df = ak.index_hist_sw(symbol=code, period="day")
                out = []
                for _, row in df.iterrows():
                    out.append((str(row["日期"])[:10], float(row["成交额"]), float(row["收盘"])))
                return out
            url = f"https://www.swsresearch.com/institute-sw/api/index_publish/trend/?swindexcode={code}&period=DAY"
            ctx = ssl._create_unverified_context()
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
                rows = json.loads(resp.read().decode("utf-8")).get("data") or []
            return [
                (str(x["bargaindate"])[:10], float(x["bargainamount"]), float(x["closeindex"]))
                for x in rows
                if x.get("bargaindate") and x.get("closeindex") is not None and x.get("bargainamount") is not None
            ]
        except Exception as exc:
            last_exc = exc
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
    raise last_exc if last_exc is not None else RuntimeError(f"Shenwan daily fetch failed for {code}")


def fetch_via_akshare(existing_closes: dict[str, dict[str, float]] | None = None) -> dict:
    try:
        import akshare as ak
    except ImportError:
        ak = None

    # Extend Shenwan lookback by 200 days beyond 3Y so historical weekly points up to 24w ago still have full 3Y windows
    cutoff_3y = (datetime.now(BEIJING).date() - timedelta(days=365 * 3 + 200)).isoformat()
    cutoff_cal = (datetime.now(BEIJING).date() - timedelta(days=260)).isoformat()

    # 1) HS300 daily close for weekly benchmark, 12-week trajectory overlay, and official A-share trading calendar
    hs300_series = _fetch_hs300_history(ak, cutoff_cal)
    hs300_as_of = hs300_series[-1]["date"] if hs300_series else None
    trading_days = [pt["date"] for pt in hs300_series]
    cal_pos = {d: i for i, d in enumerate(trading_days)}

    # 2) 31 Shenwan Level-1 daily turnover & closes
    daily_sector_amt: dict[str, dict[str, float]] = {}
    close_by_sec_date: dict[str, dict[str, float]] = {sw_name: {} for sw_name in SW_L1_CODES.values()}

    # Seed from previously persisted official closes first; live daily data overwrites when present
    if isinstance(existing_closes, dict):
        for d_str, sec_map in existing_closes.items():
            if isinstance(d_str, str) and isinstance(sec_map, dict):
                for sw_name, val in sec_map.items():
                    if sw_name in close_by_sec_date and isinstance(val, (int, float)) and val > 0:
                        close_by_sec_date[sw_name][d_str] = round(float(val), 2)

    for code, sw_name in SW_L1_CODES.items():
        for d_str, amt, cls_val in _fetch_sw_daily_rows(ak, code):
            if d_str < cutoff_3y:
                continue
            daily_sector_amt.setdefault(d_str, {})[sw_name] = amt
            close_by_sec_date[sw_name][d_str] = round(cls_val, 2)

    # 3) If Shenwan's DAY endpoint retroactively dropped a prior week-end session (e.g. 2026-12-04)
    #    needed by a weekly close (e.g. 2026-12-11), lazily recover the exact prior week-end close
    #    from Shenwan's own official WEEK endpoint (closeindex - hike). Never substitute an earlier day.
    complete_days = sorted(d for d, m in daily_sector_amt.items() if len(m) >= 28)
    week_end_by_iso: dict[tuple[int, int], str] = {}
    for d_str in complete_days:
        iso_y, iso_w, _ = date.fromisoformat(d_str).isocalendar()
        week_end_by_iso[(iso_y, iso_w)] = d_str
    recent_week_ends = sorted(week_end_by_iso.values())[-12:]

    for target_d in recent_week_ends:
        t_idx = cal_pos.get(target_d)
        if t_idx is None or t_idx < 5 or not _is_week_end_boundary(trading_days, t_idx - 5, t_idx):
            continue
        base_d = trading_days[t_idx - 5]
        for code, sw_name in SW_L1_CODES.items():
            sec_map = close_by_sec_date[sw_name]
            if target_d in sec_map and base_d not in sec_map:
                try:
                    recovered = _fetch_sw_week_prev_close(code, target_d)
                    if recovered is not None:
                        sec_map[base_d] = recovered
                except Exception:
                    pass

    latest_close_by_sec = {sw_name: sorted(dmap.items()) for sw_name, dmap in close_by_sec_date.items()}
    sw_as_of, crowding, sw_history = build_sw_crowding_series(
        daily_sector_amt,
        latest_close_by_sec,
        trading_days=trading_days,
    )

    # Persist rolling 60 trading days of verified Shenwan daily closes
    all_close_dates = sorted({d for dmap in close_by_sec_date.values() for d in dmap})[-60:]
    sw_daily_closes: dict[str, dict[str, float]] = {}
    for d_str in all_close_dates:
        day_closes = {
            sw_name: close_by_sec_date[sw_name][d_str]
            for sw_name in SW_L1_CODES.values()
            if d_str in close_by_sec_date[sw_name]
        }
        if day_closes:
            sw_daily_closes[d_str] = day_closes

    return {
        "as_of": sw_as_of,
        "hs300_as_of": hs300_as_of,
        "sw_crowding_as_of": sw_as_of,
        "source_note": "申万宏源一级行业日度成交占比近3年历史分位 & 沪深300日线",
        "hs300_latest": hs300_series[-1]["close"] if hs300_series else None,
        "hs300_history": hs300_series[-120:],
        "sw_crowding": crowding,
        "sw_crowding_history": sw_history,
        "sw_daily_closes": sw_daily_closes,
    }


def import_wind_csv(csv_path: Path, existing: dict, *, as_of_date: str | None = None) -> dict:
    """Optional offline Wind CSV importer (columns: sector,turnover_share_pct,crowding_percentile_3y,ret_5d_pct)."""
    import_date = as_of_date or datetime.now(BEIJING).date().isoformat()
    crowding = {}
    with csv_path.open("r", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            sec = row["sector"].strip()
            if sec in SW_L1_CODES.values():
                crowding[sec] = {
                    "code": row.get("code", ""),
                    "turnover_share_pct": round(float(row["turnover_share_pct"]), 2),
                    "crowding_percentile_3y": round(float(row["crowding_percentile_3y"]), 1),
                    "ret_5d_pct": round(float(row["ret_5d_pct"]), 2) if str(row.get("ret_5d_pct", "")).strip() else None,
                }
    hs_hist = existing.get("hs300_history") or []
    hs_as_of = existing.get("hs300_as_of") or (hs_hist[-1]["date"] if hs_hist else None)
    sw_history = dict(existing.get("sw_crowding_history") or {})
    prev_sw_as_of = existing.get("sw_crowding_as_of") or existing.get("as_of")
    if prev_sw_as_of and existing.get("sw_crowding"):
        sw_history.setdefault(prev_sw_as_of, existing["sw_crowding"])
    if crowding:
        sw_history[import_date] = crowding
    return {
        **existing,
        "as_of": import_date,
        "hs300_as_of": hs_as_of,
        "sw_crowding_as_of": import_date,
        "source_note": "Wind 申万一级行业成交占比分位导入",
        "sw_crowding": crowding,
        "sw_crowding_history": {d: sw_history[d] for d in sorted(sw_history)},
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--import-wind-csv", type=Path, help="Import pre-computed Wind Shenwan crowding CSV")
    parser.add_argument("--as-of", type=str, help="Explicit YYYY-MM-DD date for Wind CSV import")
    args = parser.parse_args()

    existing = json.loads(MARKET_PATH.read_bytes()) if MARKET_PATH.exists() else {}
    if args.import_wind_csv:
        updated = import_wind_csv(args.import_wind_csv, existing, as_of_date=args.as_of)
        atomic_write_json(MARKET_PATH, updated)
        print(f"Imported Wind CSV sw_crowding_as_of={updated['sw_crowding_as_of']}")
        return 0

    try:
        fresh = fetch_via_akshare(existing_closes=existing.get("sw_daily_closes"))
    except Exception as exc:
        if existing:
            print(
                f"::warning::Market refresh skipped ({type(exc).__name__}: {str(exc)[:180]}); "
                f"retaining hs300_as_of={existing.get('hs300_as_of')} sw_crowding_as_of={existing.get('sw_crowding_as_of') or existing.get('as_of')}"
            )
            return 0
        raise

    merged = merge_market_snapshots(existing, fresh)
    if existing == merged:
        print("Market benchmark unchanged.")
        return 0

    atomic_write_json(MARKET_PATH, merged)
    print(
        f"MARKET_UPDATED hs300_as_of={merged['hs300_as_of']} hs300={merged['hs300_latest']} "
        f"sw_crowding_as_of={merged['sw_crowding_as_of']} sectors={len(merged['sw_crowding'])} "
        f"history_dates={len(merged.get('sw_crowding_history', {}))} "
        f"close_dates={len(merged.get('sw_daily_closes', {}))}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
