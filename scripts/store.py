"""Sharded report storage helper (data/reports/YYYY-MM/<sha16>.json) to prevent Git rebase conflicts."""
from __future__ import annotations

from datetime import date, timedelta
import json
import os
from pathlib import Path
import tempfile

if __package__:
    from .report_scope import covered_broker, infer_week_mon, series_role_for
else:
    from report_scope import covered_broker, infer_week_mon, series_role_for

ROOT = Path(__file__).resolve().parents[1]
REPORTS_DIR = ROOT / "data" / "reports"
SYNTHESIS_CACHE_PATH = ROOT / "data" / "synthesis_cache.json"
MARKET_PATH = ROOT / "data" / "market_benchmark.json"
DEMO_SEED_PATH = ROOT / "data" / "demo_seed.json"


def atomic_write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=path.parent, suffix=".tmp", mode="w", encoding="utf-8", delete=False
    ) as f:
        tmp = Path(f.name)
        try:
            json.dump(payload, f, ensure_ascii=False, indent=2, sort_keys=False, allow_nan=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    os.replace(tmp, path)


def shard_path_for(report: dict) -> Path:
    ym = str(report["report_date"])[:7]
    rid = str(report["report_id"])
    return REPORTS_DIR / ym / f"{rid[:16]}.json"


def save_report(report: dict) -> Path:
    target = shard_path_for(report)
    atomic_write_json(target, report)
    return target


def load_all_reports() -> list[dict]:
    if not REPORTS_DIR.exists():
        return []
    records = []
    for path in sorted(REPORTS_DIR.rglob("*.json")):
        if path.name.startswith("."):
            continue
        records.append(json.loads(path.read_bytes()))
    records.sort(key=lambda r: (r.get("report_date", ""), r.get("report_id", "")))
    return records


def legacy_previous_issue_report(broker: str, report_date: str, reports: list[dict]) -> dict | None:
    """Reproduce the pre-fix previous_issue_for selector to detect legacy cross-series mismatches."""
    priors = [
        r for r in reports
        if r.get("broker") == broker and r.get("report_date", "") < report_date
    ]
    if not priors:
        return None
    priors.sort(
        key=lambda r: (
            r.get("report_date", ""),
            1 if r.get("market_stance_slot") else 0,
        )
    )
    return priors[-1]


def find_previous_issue_report(
    broker: str,
    report_date: str,
    reports: list[dict],
    *,
    series: str | None = None,
    series_role: str | None = None,
    week_mon: str | None = None,
    max_lookback_days: int = 60,
    require_stance_for_flagship: bool = True,
) -> dict | None:
    """Find the most recent comparable prior-week report of the same broker and series role.

    Guards against:
    - Cross-series contamination (e.g. a flow/meso/golden sub-report hijacking a flagship weekly);
    - Same-week reports treating each other as prior issues;
    - Null-stance thematic briefs interrupting flagship market-stance continuity.
    """
    target_broker = covered_broker(broker) or broker
    target_week = week_mon or infer_week_mon(report_date)
    target_role = series_role or (series_role_for(target_broker, series) if series else "flagship")
    min_date = (date.fromisoformat(report_date) - timedelta(days=max_lookback_days)).isoformat()

    priors: list[tuple[tuple, dict]] = []
    for r in reports:
        r_date = r.get("report_date", "")
        if not r_date or not (min_date <= r_date < report_date):
            continue
        r_broker = covered_broker(r.get("broker", "")) or r.get("broker")
        if r_broker != target_broker:
            continue
        r_week = r.get("week_mon") or infer_week_mon(r_date)
        if r_week >= target_week:
            continue
        r_series = r.get("series", "")
        r_role = r.get("series_role") or series_role_for(target_broker, r_series)
        if r_role != target_role:
            continue
        if target_role == "flagship":
            if require_stance_for_flagship:
                st = r.get("market_stance_slot")
                if not st or not st.get("stance_tier") or not st.get("vote_eligible", True):
                    continue
        else:
            if series and r_series != series:
                continue

        same_series = 1 if (series and r_series == series) else 0
        priors.append(((r_week, same_series, r_date, r.get("report_id", "")), r))

    if not priors:
        return None
    priors.sort(key=lambda item: item[0])
    return priors[-1][1]


def previous_issue_for(
    broker: str,
    report_date: str,
    reports: list[dict],
    *,
    series: str | None = None,
    series_role: str | None = None,
    week_mon: str | None = None,
    max_lookback_days: int = 60,
) -> dict | None:
    """Build structured previous_issue_context from the comparable prior-week report."""
    prev = find_previous_issue_report(
        broker,
        report_date,
        reports,
        series=series,
        series_role=series_role,
        week_mon=week_mon,
        max_lookback_days=max_lookback_days,
    )
    if not prev:
        return None
    target_broker = covered_broker(broker) or broker
    stance = prev.get("market_stance_slot") or {}
    overweights = [
        {
            "sw": item.get("sw_level1_list", []),
            "theme": item.get("raw_theme_phrase", ""),
        }
        for item in (prev.get("sector_allocation_slot", {}).get("overweight_lines") or [])[:4]
    ]
    return {
        "prev_report_id": prev.get("report_id"),
        "prev_report_date": prev.get("report_date"),
        "prev_week_mon": prev.get("week_mon") or infer_week_mon(prev["report_date"]),
        "prev_series": prev.get("series"),
        "prev_series_role": prev.get("series_role") or series_role_for(target_broker, prev.get("series", "")),
        "prev_title": prev.get("title"),
        "prev_one_line_takeaway": prev.get("report_meta", {}).get("one_line_takeaway"),
        "prev_stance_tier": stance.get("stance_tier"),
        "prev_position_guidance": stance.get("position_guidance"),
        "prev_thesis_summary": stance.get("thesis_summary"),
        "prev_overweight_themes": overweights,
    }
