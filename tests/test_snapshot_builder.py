"""Unit tests for Experience 7 multi-series priority dedup, shifts, market date alignment, and snapshot generation."""
from datetime import date, timedelta
import unittest
from unittest.mock import patch

from scripts.build_snapshot import (
    aggregate_week_view,
    build_full_snapshot,
    compute_broker_profiles,
    resolve_hs300_for_week,
    resolve_sw_crowding_for_week,
)
from scripts.seed_generator import build_demo_market
from scripts.update_market import SW_L1_CODES, build_sw_crowding_series, merge_market_snapshots


def _sample_report(report_id: str, report_date: str, week_mon: str, sector: str = "医药生物") -> dict:
    return {
        "report_id": report_id,
        "broker": "华泰证券",
        "series": "策略国内周报",
        "series_role": "flagship",
        "title": "样本周报",
        "report_date": report_date,
        "week_mon": week_mon,
        "is_core": True,
        "report_meta": {"archetype": "regular_periodic", "one_line_takeaway": "关注结构机会"},
        "market_stance_slot": {
            "stance_tier": "structural_bull",
            "position_guidance": "high_overweight",
            "self_declared_shift": "maintain_stance",
            "marginal_shift_note": None,
            "index_target": None,
            "vote_eligible": True,
            "thesis_summary": "结构偏多",
            "evidence_pids": ["P1-S1"],
            "evidence": [{"page": 1, "pid": "P1-S1", "heading": "摘要", "text": "结构偏多", "truncated": False}],
        },
        "ddm_driver_slots": {
            "earnings_macro_slot": None,
            "liquidity_chip_slot": None,
            "policy_risk_slot": None,
        },
        "style_slots": {"size_style_slot": None, "valuation_style_slot": None},
        "sector_allocation_slot": {
            "overweight_lines": [
                {
                    "sw_level1_list": [sector],
                    "canonical_narrative": "healthcare_innovative_drug",
                    "raw_theme_phrase": "创新药",
                    "catalyst_logic": "医保目录催化",
                    "vote_eligible": True,
                    "evidence_pids": ["P3-S1"],
                    "evidence": [{"page": 3, "pid": "P3-S1", "heading": "行业", "text": f"超配{sector}", "truncated": False}],
                }
            ],
            "cautious_lines": [],
        },
        "data_nuggets_slot": [],
        "catalysts_slot": [],
        "golden_stocks_slot": [],
        "risk_invalidator_slot": None,
    }


class TestSnapshotBuilder(unittest.TestCase):
    def test_multi_series_same_week_one_vote_dedup(self):
        """If Huatai publishes both a flagship weekly and a flow sub-report in the same week,
        stance votes once (from flagship) while DDM slots complement each other cleanly."""
        market = build_demo_market()
        r_flagship = {
            "report_id": "ht_flagship_01",
            "broker": "华泰证券",
            "series": "策略国内周报",
            "series_role": "flagship",
            "title": "底部夯实",
            "report_date": "2026-11-23",
            "week_mon": "2026-11-23",
            "is_core": True,
            "report_meta": {"archetype": "regular_periodic", "one_line_takeaway": "看多"},
            "market_stance_slot": {
                "stance_tier": "structural_bull",
                "position_guidance": "high_overweight",
                "self_declared_shift": "maintain_stance",
                "marginal_shift_note": None,
                "index_target": None,
                "vote_eligible": True,
                "thesis_summary": "主周报定调结构偏多",
                "evidence_pids": ["P1-S1"],
                "evidence": [{"page": 1, "pid": "P1-S1", "heading": "摘要", "text": "结构偏多", "truncated": False}],
            },
            "ddm_driver_slots": {
                "earnings_macro_slot": {
                    "direction": "bullish_support",
                    "canonical_topic": "credit_m1_pulse",
                    "claim_summary": "M1回升",
                    "vote_eligible": True,
                    "evidence_pids": ["P2-S1"],
                    "evidence": [{"page": 2, "pid": "P2-S1", "heading": "正文", "text": "M1回升", "truncated": False}],
                },
                "liquidity_chip_slot": None,
                "policy_risk_slot": None,
            },
            "style_slots": {"size_style_slot": None, "valuation_style_slot": None},
            "sector_allocation_slot": {
                "overweight_lines": [
                    {
                        "sw_level1_list": ["电子"],
                        "canonical_narrative": "ai_compute_semicon_autonomy",
                        "raw_theme_phrase": "半导体",
                        "catalyst_logic": "订单上修",
                        "vote_eligible": True,
                        "evidence_pids": ["P3-S1"],
                        "evidence": [{"page": 3, "pid": "P3-S1", "heading": "行业", "text": "超配电子", "truncated": False}],
                    }
                ],
                "cautious_lines": [],
            },
            "data_nuggets_slot": [],
            "catalysts_slot": [],
            "golden_stocks_slot": [],
            "risk_invalidator_slot": None,
        }
        r_flow = {
            "report_id": "ht_flow_02",
            "broker": "华泰证券",
            "series": "策略资金透视",
            "series_role": "flow",
            "title": "托底资金流入",
            "report_date": "2026-11-24",
            "week_mon": "2026-11-23",
            "is_core": True,
            "report_meta": {"archetype": "liquidity_crowding", "one_line_takeaway": "ETF净流入"},
            "market_stance_slot": None,  # Sub-report has null stance — must NOT clobber flagship!
            "ddm_driver_slots": {
                "earnings_macro_slot": None,
                "liquidity_chip_slot": {
                    "direction": "bullish_support",
                    "canonical_topic": "etf_institutional_inflow",
                    "claim_summary": "ETF流入300亿",
                    "vote_eligible": True,
                    "evidence_pids": ["P1-S2"],
                    "evidence": [{"page": 1, "pid": "P1-S2", "heading": "资金", "text": "ETF流入", "truncated": False}],
                },
                "policy_risk_slot": None,
            },
            "style_slots": {"size_style_slot": None, "valuation_style_slot": None},
            "sector_allocation_slot": {
                "overweight_lines": [
                    {
                        "sw_level1_list": ["电子"],
                        "canonical_narrative": "ai_compute_semicon_autonomy",
                        "raw_theme_phrase": "算力ETF",
                        "catalyst_logic": "ETF加仓",
                        "vote_eligible": True,
                        "evidence_pids": ["P2-S2"],
                        "evidence": [{"page": 2, "pid": "P2-S2", "heading": "行业", "text": "电子流入", "truncated": False}],
                    }
                ],
                "cautious_lines": [],
            },
            "data_nuggets_slot": [],
            "catalysts_slot": [],
            "golden_stocks_slot": [],
            "risk_invalidator_slot": None,
        }
        reports = [r_flagship, r_flow]
        profiles = compute_broker_profiles(reports, ["2026-11-23"], market["hs300_history"])
        wk = aggregate_week_view("2026-11-23", None, reports, profiles, market)

        # Exactly 1 voter in thermometer, and both earnings & liquidity DDM slots merged!
        self.assertEqual(wk["thermometer"]["all"]["total_voters"], 1)
        self.assertEqual(len(wk["ddm_claims"]), 2)
        # Electronics counted once (100% of 1 unique broker, NOT 200%!)
        elec = next(s for s in wk["sector_matrix"] if s["sw_name"] == "电子")
        self.assertEqual(elec["count_ow_all"], 1)
        self.assertEqual(elec["consensus_all"], 100.0)

    def test_historical_week_leaves_unpublished_crowding_blank_and_uses_pit_hs300(self):
        """A historical week must NEVER leak future crowding (e.g. Nov 16 into Oct 12)
        and must NOT fabricate fallback crowding values when unavailable."""
        market = {
            "as_of": "2026-11-16",
            "hs300_as_of": "2026-11-27",
            "sw_crowding_as_of": "2026-11-16",
            "hs300_latest": 4063.06,
            "hs300_history": [
                {"date": "2026-10-16", "close": 4170.61},
                {"date": "2026-11-27", "close": 4063.06},
            ],
            "sw_crowding": {
                "医药生物": {
                    "code": "801150.SI",
                    "turnover_share_pct": 5.3,
                    "crowding_percentile_3y": 37.6,
                    "ret_5d_pct": -3.86,
                }
            },
        }
        reports = [_sample_report("r_oct12", "2026-10-12", "2026-10-12", "医药生物")]
        profiles = compute_broker_profiles(reports, ["2026-10-12"], market["hs300_history"])
        wk = aggregate_week_view("2026-10-12", None, reports, profiles, market)

        mc = wk["market_context"]
        self.assertEqual(mc["hs300_as_of"], "2026-10-16")
        self.assertEqual(mc["hs300_close"], 4170.61)
        self.assertFalse(mc["hs300_lagging"])
        self.assertIsNone(mc["sw_crowding_as_of"])
        self.assertFalse(mc["sw_crowding_available"])

        pharma = next(s for s in wk["sector_matrix"] if s["sw_name"] == "医药生物")
        self.assertIsNone(pharma["crowding_pct"])
        self.assertIsNone(pharma["turnover_share_pct"])
        self.assertIsNone(pharma["ret_5d_pct"])
        self.assertIsNone(pharma["crowding_status"])
        self.assertIsNone(pharma["crowding_as_of"])

    def test_historical_week_uses_published_crowding_history_and_flags_lag(self):
        """When sw_crowding_history has historical dates, each week gets its own <= week_sun reading
        and lagging feeds are explicitly flagged."""
        market = {
            "as_of": "2026-11-16",
            "hs300_as_of": "2026-11-27",
            "sw_crowding_as_of": "2026-11-16",
            "hs300_latest": 4063.06,
            "hs300_history": [
                {"date": "2026-10-16", "close": 4170.61},
                {"date": "2026-11-20", "close": 3954.57},
                {"date": "2026-11-27", "close": 4063.06},
            ],
            "sw_crowding": {
                "医药生物": {"code": "801150.SI", "turnover_share_pct": 5.3, "crowding_percentile_3y": 37.6, "ret_5d_pct": -3.86}
            },
            "sw_crowding_history": {
                "2026-10-16": {
                    "医药生物": {"code": "801150.SI", "turnover_share_pct": 6.4, "crowding_percentile_3y": 62.5, "ret_5d_pct": 1.2}
                },
                "2026-11-16": {
                    "医药生物": {"code": "801150.SI", "turnover_share_pct": 5.3, "crowding_percentile_3y": 37.6, "ret_5d_pct": -3.86}
                },
            },
        }
        r_oct = _sample_report("r_oct12", "2026-10-12", "2026-10-12", "医药生物")
        r_nov = _sample_report("r_nov23", "2026-11-24", "2026-11-23", "医药生物")
        reports = [r_oct, r_nov]
        profiles = compute_broker_profiles(reports, ["2026-10-12", "2026-11-23"], market["hs300_history"])

        wk_oct = aggregate_week_view("2026-10-12", None, reports, profiles, market)
        self.assertEqual(wk_oct["market_context"]["sw_crowding_as_of"], "2026-10-16")
        self.assertFalse(wk_oct["market_context"]["sw_crowding_lagging"])
        pharma_oct = next(s for s in wk_oct["sector_matrix"] if s["sw_name"] == "医药生物")
        self.assertEqual(pharma_oct["crowding_pct"], 62.5)
        self.assertEqual(pharma_oct["crowding_as_of"], "2026-10-16")

        wk_nov = aggregate_week_view("2026-11-23", "2026-10-12", reports, profiles, market)
        self.assertEqual(wk_nov["market_context"]["hs300_as_of"], "2026-11-27")
        self.assertFalse(wk_nov["market_context"]["hs300_lagging"])
        self.assertEqual(wk_nov["market_context"]["sw_crowding_as_of"], "2026-11-16")
        self.assertTrue(wk_nov["market_context"]["sw_crowding_lagging"])
        pharma_nov = next(s for s in wk_nov["sector_matrix"] if s["sw_name"] == "医药生物")
        self.assertEqual(pharma_nov["crowding_pct"], 37.6)
        self.assertEqual(pharma_nov["crowding_as_of"], "2026-11-16")

    def test_build_sw_crowding_series_has_zero_lookahead(self):
        """Historical crowding percentiles must depend strictly on data <= that date."""
        sectors = list(SW_L1_CODES.values())
        dates = [
            "2026-10-09", "2026-10-12", "2026-10-13", "2026-10-14", "2026-10-15", "2026-10-16",
            "2026-10-23", "2026-11-16",
        ]
        daily_amt = {}
        closes = {s: [] for s in sectors}
        for idx, d_str in enumerate(dates):
            day_map = {}
            for s in sectors:
                day_map[s] = 100.0 if s != "医药生物" else (100.0 + idx * 20.0)
                closes[s].append((d_str, 1000.0 + idx * 10.0))
            daily_amt[d_str] = day_map

        _, _, hist_base = build_sw_crowding_series(daily_amt, closes, history_weeks=10)
        oct16_base = hist_base["2026-10-16"]["医药生物"]

        # Drastically alter future dates after 2026-10-16
        daily_amt_mut = {d: dict(m) for d, m in daily_amt.items()}
        daily_amt_mut["2026-10-23"]["医药生物"] = 99999.0
        daily_amt_mut["2026-11-16"]["医药生物"] = 1.0
        closes_mut = {s: list(pts) for s, pts in closes.items()}
        closes_mut["医药生物"][-1] = ("2026-11-16", 5000.0)

        _, _, hist_mut = build_sw_crowding_series(daily_amt_mut, closes_mut, history_weeks=10)
        self.assertEqual(hist_mut["2026-10-16"]["医药生物"], oct16_base)
        # 6 points <= 2026-10-16 means 5d return is computed cleanly from 2026-10-09 -> 2026-10-16
        self.assertAlmostEqual(oct16_base["ret_5d_pct"], 5.0, places=2)

    def test_merge_market_snapshots_preserves_each_feed_independently(self):
        existing = {
            "as_of": "2026-11-16",
            "hs300_as_of": "2026-11-27",
            "sw_crowding_as_of": "2026-11-16",
            "source_note": "实盘",
            "hs300_latest": 4063.06,
            "hs300_history": [{"date": "2026-11-27", "close": 4063.06}],
            "sw_crowding": {"电子": {"code": "801080.SI", "turnover_share_pct": 24.0, "crowding_percentile_3y": 85.0, "ret_5d_pct": -4.0}},
            "sw_crowding_history": {
                "2026-11-16": {"电子": {"code": "801080.SI", "turnover_share_pct": 24.0, "crowding_percentile_3y": 85.0, "ret_5d_pct": -4.0}}
            },
        }
        fresh = {
            "as_of": "2026-11-20",
            "hs300_as_of": "2026-11-20",  # Stale HS300 should NOT overwrite newer 11-27
            "sw_crowding_as_of": "2026-11-20",  # Newer Shenwan SHOULD advance
            "source_note": "实盘",
            "hs300_latest": 3954.57,
            "hs300_history": [{"date": "2026-11-20", "close": 3954.57}],
            "sw_crowding": {"电子": {"code": "801080.SI", "turnover_share_pct": 20.0, "crowding_percentile_3y": 70.0, "ret_5d_pct": 1.0}},
            "sw_crowding_history": {
                "2026-11-20": {"电子": {"code": "801080.SI", "turnover_share_pct": 20.0, "crowding_percentile_3y": 70.0, "ret_5d_pct": 1.0}}
            },
        }
        merged = merge_market_snapshots(existing, fresh)
        self.assertEqual(merged["hs300_as_of"], "2026-11-27")
        self.assertEqual(merged["hs300_latest"], 4063.06)
        self.assertEqual(merged["sw_crowding_as_of"], "2026-11-20")
        self.assertEqual(merged["sw_crowding"]["电子"]["crowding_percentile_3y"], 70.0)
        self.assertIn("2026-11-16", merged["sw_crowding_history"])
        self.assertIn("2026-11-20", merged["sw_crowding_history"])

    def test_demo_snapshot_end_to_end(self):
        with patch("scripts.build_snapshot.load_all_reports", return_value=[]):
            snap = build_full_snapshot(run_stage3=False)
        self.assertTrue(snap["demo_mode"])
        latest = snap["latest_week"]
        wk = snap["weeks"][latest]
        self.assertGreaterEqual(len(wk["marginal_shifts"]), 3)
        # Verify fresh vs crowded golden stock differentiation
        statuses = {s["stock_name"]: s["status"] for s in wk["golden_stocks"]}
        self.assertEqual(statuses.get("北方华创"), "crowded")
        self.assertEqual(statuses.get("先导智能"), "fresh")

    def test_real_archive_snapshot_has_no_future_market_leakage(self):
        snap = build_full_snapshot(run_stage3=False)
        self.assertFalse(snap["demo_mode"])
        mb = snap["market_benchmark"]
        self.assertIsNotNone(mb["hs300_as_of"])
        self.assertIsNotNone(mb["sw_crowding_as_of"])

        for week_mon, wk in snap["weeks"].items():
            week_sun = (date.fromisoformat(week_mon) + timedelta(days=6)).isoformat()
            mc = wk["market_context"]
            if mc["hs300_as_of"] is not None:
                self.assertLessEqual(mc["hs300_as_of"], week_sun)
            if mc["sw_crowding_as_of"] is not None:
                self.assertLessEqual(mc["sw_crowding_as_of"], week_sun)
            for sec in wk["sector_matrix"]:
                if sec["crowding_as_of"] is not None:
                    self.assertLessEqual(sec["crowding_as_of"], week_sun)
                else:
                    self.assertIsNone(sec["crowding_pct"])
                    self.assertIsNone(sec["turnover_share_pct"])
                    self.assertIsNone(sec["ret_5d_pct"])


if __name__ == "__main__":
    unittest.main()
