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


def _fetch_hs300_history(ak, cutoff_20w: str) -> list[dict]:
    """Fetch HS300 daily close via AKShare 1.20+ interfaces with resilient source fallbacks."""
    start_compact = cutoff_20w.replace("-", "")
    attempts = [
        ("index_zh_daily_sina", lambda fn: fn(symbol="sh000300")),
        ("index_zh_daily_tx", lambda fn: fn(symbol="sh000300")),
        ("index_zh_hist_em", lambda fn: fn(symbol="000300", period="daily", start_date=start_compact)),
        ("index_zh_a_hist", lambda fn: fn(symbol="000300", period="daily", start_date=start_compact)),
    ]
    errors: list[str] = []
    for fn_name, call in attempts:
        fn = getattr(ak, fn_name, None)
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
                if d_str < cutoff_20w:
                    continue
                series.append({"date": d_str, "close": round(float(row[close_col]), 2)})
            if series:
                series.sort(key=lambda x: x["date"])
                return series
        except Exception as exc:
            errors.append(f"{fn_name}:{type(exc).__name__}")
    raise RuntimeError(f"HS300 history fetch failed ({', '.join(errors) or 'no_interface'})")


def build_sw_crowding_series(
    daily_sector_amt: dict[str, dict[str, float]],
    close_history_by_sec: dict[str, list[tuple[str, float]]],
    *,
    history_weeks: int = 24,
) -> tuple[str, dict, dict[str, dict]]:
    """Compute point-in-time 3Y Shenwan crowding snapshots with strictly zero lookahead.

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

    sorted_closes: dict[str, list[tuple[str, float]]] = {}
    for sw_name, pts in close_history_by_sec.items():
        dedup = {d_str: val for d_str, val in pts}
        sorted_closes[sw_name] = sorted(dedup.items())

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
            closes = [pt for pt in sorted_closes.get(sw_name, []) if pt[0] <= target_d]
            ret_5d = None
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


def merge_market_snapshots(existing: dict, fresh: dict, *, max_history_dates: int = 36) -> dict:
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

    if ex_sw_date and (not fr_sw_date or fr_sw_date < ex_sw_date):
        sw_as_of = ex_sw_date
        sw_crowding = existing.get("sw_crowding") or merged_sw_hist.get(ex_sw_date, {})
    else:
        sw_as_of = fr_sw_date
        sw_crowding = fresh.get("sw_crowding") or merged_sw_hist.get(fr_sw_date, {})

    return {
        "as_of": sw_as_of,
        "hs300_as_of": hs300_as_of,
        "sw_crowding_as_of": sw_as_of,
        "source_note": fresh.get("source_note") or existing.get("source_note"),
        "hs300_latest": hs300_latest,
        "hs300_history": hs300_history,
        "sw_crowding": sw_crowding,
        "sw_crowding_history": merged_sw_hist,
    }


def fetch_via_akshare() -> dict:
    import akshare as ak

    # Extend Shenwan lookback by 200 days beyond 3Y so historical weekly points up to 24w ago still have full 3Y windows
    cutoff_3y = (datetime.now(BEIJING).date() - timedelta(days=365 * 3 + 200)).isoformat()
    cutoff_24w = (datetime.now(BEIJING).date() - timedelta(days=180)).isoformat()

    # 1) HS300 daily close for weekly benchmark & 12-week analyst trajectory overlay
    hs300_series = _fetch_hs300_history(ak, cutoff_24w)
    hs300_as_of = hs300_series[-1]["date"] if hs300_series else None

    # 2) 31 Shenwan Level-1 daily turnover -> point-in-time daily turnover share & 3Y percentile history
    daily_sector_amt: dict[str, dict[str, float]] = {}
    latest_close_by_sec: dict[str, list[tuple[str, float]]] = {}

    for code, sw_name in SW_L1_CODES.items():
        df = ak.index_hist_sw(symbol=code, period="day")
        for _, row in df.iterrows():
            d_str = str(row["日期"])[:10]
            if d_str < cutoff_3y:
                continue
            amt = float(row["成交额"])
            cls_val = float(row["收盘"])
            daily_sector_amt.setdefault(d_str, {})[sw_name] = amt
            latest_close_by_sec.setdefault(sw_name, []).append((d_str, cls_val))

    sw_as_of, crowding, sw_history = build_sw_crowding_series(daily_sector_amt, latest_close_by_sec)

    return {
        "as_of": sw_as_of,
        "hs300_as_of": hs300_as_of,
        "sw_crowding_as_of": sw_as_of,
        "source_note": "申万宏源一级行业日度成交占比近3年历史分位 & 沪深300日线",
        "hs300_latest": hs300_series[-1]["close"] if hs300_series else None,
        "hs300_history": hs300_series[-120:],
        "sw_crowding": crowding,
        "sw_crowding_history": sw_history,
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
        fresh = fetch_via_akshare()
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
        f"history_dates={len(merged.get('sw_crowding_history', {}))}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
