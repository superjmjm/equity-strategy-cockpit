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
from scripts.store import previous_issue_for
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

    def test_build_sw_crowding_series_never_substitutes_earlier_day_on_gap(self):
        """Missing base session (e.g. 2026-12-04) must yield ret_5d_pct=None, NEVER earlier-day fallback (2026-12-03)."""
        sectors = list(SW_L1_CODES.values())
        cal_days = [
            "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04",
            "2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11",
        ]
        # Simulate Shenwan dropping 2026-12-02 and 2026-12-04
        present_days = [d for d in cal_days if d not in ("2026-12-02", "2026-12-04")]
        daily_amt = {d: {s: 100.0 for s in sectors} for d in present_days}
        closes = {s: [(d, 1000.0) for d in present_days] for s in sectors}
        # Exact Dec 3 & Dec 11 closes that previously produced bogus -2.25% / -5.91%
        closes["基础化工"] = [(d, 3633.34 if d == "2026-12-03" else 3551.75) for d in present_days]
        closes["电子"] = [(d, 6778.44 if d == "2026-12-03" else 6377.68) for d in present_days]

        _, latest_missing, _ = build_sw_crowding_series(
            daily_amt, closes, history_weeks=10, trading_days=cal_days
        )
        self.assertIsNone(latest_missing["基础化工"]["ret_5d_pct"])
        self.assertIsNone(latest_missing["电子"]["ret_5d_pct"])

        # Once exact 2026-12-04 closes are present (even with 2026-12-02 still missing), exact 5d returns match +2.55% / -2.13%
        closes_fixed = {s: list(pts) for s, pts in closes.items()}
        closes_fixed["基础化工"].append(("2026-12-04", 3463.47))
        closes_fixed["电子"].append(("2026-12-04", 6516.32))
        _, latest_fixed, _ = build_sw_crowding_series(
            daily_amt, closes_fixed, history_weeks=10, trading_days=cal_days
        )
        self.assertEqual(latest_fixed["基础化工"]["ret_5d_pct"], 2.55)
        self.assertEqual(latest_fixed["电子"]["ret_5d_pct"], -2.13)

    def test_merge_market_snapshots_reconciles_ret_5d_and_preserves_closes(self):
        cal_days = [
            "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04",
            "2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11",
        ]
        hs_hist = [{"date": d, "close": 4000.0} for d in cal_days]
        existing = {
            "as_of": "2026-12-11",
            "hs300_as_of": "2026-12-11",
            "sw_crowding_as_of": "2026-12-11",
            "source_note": "实盘",
            "hs300_latest": 4000.0,
            "hs300_history": hs_hist,
            "sw_crowding": {"基础化工": {"code": "801030.SI", "turnover_share_pct": 3.6, "crowding_percentile_3y": 11.8, "ret_5d_pct": -2.25}},
            "sw_crowding_history": {
                "2026-12-09": {"基础化工": {"code": "801030.SI", "turnover_share_pct": 4.0, "crowding_percentile_3y": 28.0, "ret_5d_pct": -1.75}},
                "2026-12-11": {"基础化工": {"code": "801030.SI", "turnover_share_pct": 3.6, "crowding_percentile_3y": 11.8, "ret_5d_pct": -2.25}},
            },
            "sw_daily_closes": {
                "2026-12-04": {"基础化工": 3463.47},
            },
        }
        fresh = {
            "as_of": "2026-12-11",
            "hs300_as_of": "2026-12-11",
            "sw_crowding_as_of": "2026-12-11",
            "source_note": "实盘",
            "hs300_latest": 4000.0,
            "hs300_history": hs_hist,
            "sw_crowding": {"基础化工": {"code": "801030.SI", "turnover_share_pct": 3.6, "crowding_percentile_3y": 11.8, "ret_5d_pct": None}},
            "sw_crowding_history": {
                "2026-12-11": {"基础化工": {"code": "801030.SI", "turnover_share_pct": 3.6, "crowding_percentile_3y": 11.8, "ret_5d_pct": None}},
            },
            "sw_daily_closes": {
                "2026-12-09": {"基础化工": 3517.68},
                "2026-12-11": {"基础化工": 3551.75},
            },
        }
        merged = merge_market_snapshots(existing, fresh)
        # 2026-12-04 survived from existing sw_daily_closes -> 2026-12-11 recomputed cleanly as +2.55%
        self.assertEqual(merged["sw_crowding"]["基础化工"]["ret_5d_pct"], 2.55)
        self.assertEqual(merged["sw_crowding_history"]["2026-12-11"]["基础化工"]["ret_5d_pct"], 2.55)
        # 2026-12-02 is absent -> 2026-12-09 reconciled to None (no earlier-day fallback)
        self.assertIsNone(merged["sw_crowding_history"]["2026-12-09"]["基础化工"]["ret_5d_pct"])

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

    def test_direct_shenwan_parser_uses_bargainsum_not_bargainamount(self):
        from io import BytesIO
        import json
        from scripts.update_market import _fetch_sw_daily_rows

        fake_payload = json.dumps(
            {
                "data": [
                    {
                        "bargaindate": "2026-12-11",
                        "bargainamount": 109.29,  # 成交量（亿股），绝不能当成交额使用
                        "bargainsum": 4232.73,    # 成交额（亿元）
                        "closeindex": 6377.68,
                    }
                ]
            }
        ).encode("utf-8")

        class _FakeResp(BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        with patch("urllib.request.urlopen", return_value=_FakeResp(fake_payload)):
            rows = _fetch_sw_daily_rows(None, "801080")
        self.assertEqual(rows, [("2026-12-11", 4232.73, 6377.68)])

    def test_real_archive_snapshot_has_no_future_market_leakage(self):
        snap = build_full_snapshot(run_stage3=False)
        self.assertFalse(snap["demo_mode"])
        mb = snap["market_benchmark"]
        self.assertIsNotNone(mb["hs300_as_of"])
        if "2026-12-07" in snap["weeks"]:
            wk50 = snap["weeks"]["2026-12-07"]
            if wk50["market_context"]["sw_crowding_as_of"] == "2026-12-11":
                by_sw = {s["sw_name"]: s for s in wk50["sector_matrix"]}
                if "基础化工" in by_sw:
                    self.assertEqual(by_sw["基础化工"]["ret_5d_pct"], 2.55)
                    self.assertEqual(by_sw["基础化工"]["turnover_share_pct"], 3.6)
                if "电子" in by_sw:
                    self.assertEqual(by_sw["电子"]["ret_5d_pct"], -2.13)
                    self.assertEqual(by_sw["电子"]["turnover_share_pct"], 24.75)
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

    def test_previous_issue_for_ignores_later_flow_meso_golden_subreports(self):
        """A flagship weekly must match the prior flagship weekly, never a later flow/meso/golden sub-report."""
        csc_flagship_w48 = _sample_report("csc_1122", "2026-11-22", "2026-11-23")
        csc_flagship_w48["broker"] = "中信建投证券"
        csc_flagship_w48["series"] = "策略周思考"
        csc_flagship_w48["title"] = "策略周思考：紧盯流动性，静待转机"
        csc_flagship_w48["market_stance_slot"]["stance_tier"] = "defensive_cautious"

        csc_flow_w48 = _sample_report("csc_1123_flow", "2026-11-23", "2026-11-23")
        csc_flow_w48["broker"] = "中信建投证券"
        csc_flow_w48["series"] = "流动性周观察"
        csc_flow_w48["series_role"] = "flow"
        csc_flow_w48["title"] = "流动性周观察11月第4期：ETF资金流入超过1800亿元"
        csc_flow_w48["market_stance_slot"] = None

        gj_golden_oct = _sample_report("gj_1030_golden", "2026-10-30", "2026-10-26")
        gj_golden_oct["broker"] = "国金证券"
        gj_golden_oct["series"] = "月度策略及金股"
        gj_golden_oct["series_role"] = "golden"
        gj_golden_oct["title"] = "十一月策略及金股"

        gj_flagship_nov = _sample_report("gj_1115_flag", "2026-11-15", "2026-11-16")
        gj_flagship_nov["broker"] = "国金证券"
        gj_flagship_nov["series"] = "A股策略周报"
        gj_flagship_nov["series_role"] = "flagship"
        gj_flagship_nov["title"] = "A股策略周报：最黑暗处最光明"

        reports = [csc_flagship_w48, csc_flow_w48, gj_golden_oct, gj_flagship_nov]

        prev_csc = previous_issue_for(
            "中信建投证券",
            "2026-11-29",
            reports,
            series="策略周思考",
            series_role="flagship",
            week_mon="2026-11-30",
        )
        self.assertIsNotNone(prev_csc)
        self.assertEqual(prev_csc["prev_report_id"], "csc_1122")
        self.assertEqual(prev_csc["prev_report_date"], "2026-11-22")
        self.assertEqual(prev_csc["prev_series"], "策略周思考")
        self.assertEqual(prev_csc["prev_stance_tier"], "defensive_cautious")

        # Golden monthly report must match prior golden monthly report, NOT intervening flagship weekly
        prev_gj_golden = previous_issue_for(
            "国金证券",
            "2026-11-28",
            reports,
            series="月度策略及金股",
            series_role="golden",
            week_mon="2026-11-30",
        )
        self.assertIsNotNone(prev_gj_golden)
        self.assertEqual(prev_gj_golden["prev_report_id"], "gj_1030_golden")
        self.assertEqual(prev_gj_golden["prev_series_role"], "golden")

    def test_previous_issue_for_skips_null_stance_thematic_and_same_week_reports(self):
        """Flagship lookup must skip same-week entries and null-stance thematic briefs to keep stance continuity."""
        cicc_w46 = _sample_report("cicc_1108", "2026-11-08", "2026-11-09")
        cicc_w46["broker"] = "中金公司"
        cicc_w46["series"] = "A股策略周报"
        cicc_w46["market_stance_slot"]["stance_tier"] = "structural_bull"

        cicc_msci_null = _sample_report("cicc_1112_msci", "2026-11-12", "2026-11-09")
        cicc_msci_null["broker"] = "中金公司"
        cicc_msci_null["series"] = "A股策略周报"
        cicc_msci_null["title"] = "中国策略简评：MSCI中国调整"
        cicc_msci_null["market_stance_slot"] = None

        cicc_w47_mon = _sample_report("cicc_1116", "2026-11-16", "2026-11-16")
        cicc_w47_mon["broker"] = "中金公司"
        cicc_w47_mon["series"] = "A股策略周报"
        cicc_w47_mon["market_stance_slot"]["stance_tier"] = "structural_bull"

        reports = [cicc_w46, cicc_msci_null, cicc_w47_mon]

        # On 11-16 (W47), must skip 11-12 null-stance brief and hit 11-08 stance-bearing flagship
        prev_1116 = previous_issue_for(
            "中金公司", "2026-11-16", reports, series="A股策略周报", series_role="flagship", week_mon="2026-11-16"
        )
        self.assertEqual(prev_1116["prev_report_id"], "cicc_1108")

        # On 11-20 (same week W47 as 11-16), must NOT pick 11-16 as "previous week"
        prev_1120 = previous_issue_for(
            "中金公司", "2026-11-20", reports, series="A股策略周报", series_role="flagship", week_mon="2026-11-16"
        )
        self.assertEqual(prev_1120["prev_report_id"], "cicc_1108")

    def test_marginal_shift_radar_blocks_polluted_note_and_false_pivot(self):
        """When marginal_shift_note was generated against a wrong prior (flow sub-report or mismatched anchor),
        Marginal Shift Radar must block the polluted note and refuse to invent a shift if tier is unchanged."""
        market = build_demo_market()

        # Case 1: CSC true tier change (defensive -> aggressive) with legacy polluted flow note
        csc_prev = _sample_report("csc_1122", "2026-11-22", "2026-11-23")
        csc_prev["broker"] = "中信建投证券"
        csc_prev["series"] = "策略周思考"
        csc_prev["title"] = "策略周思考：紧盯流动性，静待转机"
        csc_prev["report_meta"]["one_line_takeaway"] = "中期底部未明，防御精选红利。"
        csc_prev["market_stance_slot"]["stance_tier"] = "defensive_cautious"

        csc_flow = _sample_report("csc_1123_flow", "2026-11-23", "2026-11-23")
        csc_flow["broker"] = "中信建投证券"
        csc_flow["series"] = "流动性周观察"
        csc_flow["series_role"] = "flow"
        csc_flow["market_stance_slot"] = None

        csc_curr = _sample_report("csc_1129", "2026-11-29", "2026-11-30")
        csc_curr["broker"] = "中信建投证券"
        csc_curr["series"] = "策略周思考"
        csc_curr["title"] = "策略周思考：中期底部确立，迎接跨年行情"
        csc_curr["report_meta"]["one_line_takeaway"] = "确认中期底部，转向成长和小盘。"
        csc_curr["market_stance_slot"]["stance_tier"] = "aggressive_bull"
        csc_curr["market_stance_slot"]["self_declared_shift"] = "turn_more_positive"
        csc_curr["market_stance_slot"]["marginal_shift_note"] = "上期仅记录ETF流入与两融流出的分化，未给出大势或仓位判断。"

        # Case 2: Huatai unchanged tier (structural_bull -> structural_bull) with polluted explicit shift
        ht_prev = _sample_report("ht_1122", "2026-11-22", "2026-11-23")
        ht_prev["broker"] = "华泰证券"
        ht_prev["series"] = "策略国内周报"
        ht_prev["market_stance_slot"]["stance_tier"] = "structural_bull"

        ht_flow = _sample_report("ht_1124_flow", "2026-11-24", "2026-11-23")
        ht_flow["broker"] = "华泰证券"
        ht_flow["series"] = "策略资金透视"
        ht_flow["series_role"] = "flow"
        ht_flow["market_stance_slot"] = None

        ht_curr = _sample_report("ht_1129", "2026-11-29", "2026-11-30")
        ht_curr["broker"] = "华泰证券"
        ht_curr["series"] = "策略国内周报"
        ht_curr["market_stance_slot"]["stance_tier"] = "structural_bull"
        ht_curr["market_stance_slot"]["self_declared_shift"] = "turn_more_positive"
        ht_curr["market_stance_slot"]["marginal_shift_note"] = "上期主要观察宽基承接，本期判断短线反弹可期。"

        # Case 3: Aligned same-tier style pivot keeps its note with shift_kind="style_pivot"
        sws_prev = _sample_report("sws_1121", "2026-11-21", "2026-11-23")
        sws_prev["broker"] = "申万宏源证券"
        sws_prev["series"] = "策略一周回顾展望"
        sws_prev["market_stance_slot"]["stance_tier"] = "structural_bull"

        sws_curr = _sample_report("sws_1128", "2026-11-28", "2026-11-30")
        sws_curr["broker"] = "申万宏源证券"
        sws_curr["series"] = "策略一周回顾展望"
        sws_curr["compared_prev_report_id"] = "sws_1121"
        sws_curr["market_stance_slot"]["stance_tier"] = "structural_bull"
        sws_curr["market_stance_slot"]["self_declared_shift"] = "pivot_style_or_structure"
        sws_curr["market_stance_slot"]["marginal_shift_note"] = "维持结构偏多，主线由高拥挤算力切换至内需消费。"

        # Case 4: Same-tier turn_more_positive (e.g. W50 GF Securities: 结构偏多 -> 结构偏多) MUST be filtered out
        gf_prev = _sample_report("gf_1101", "2026-11-01", "2026-11-02")
        gf_prev["broker"] = "广发证券"
        gf_prev["series"] = "周末五分钟全知道"
        gf_prev["market_stance_slot"]["stance_tier"] = "structural_bull"

        gf_curr = _sample_report("gf_1206", "2026-12-06", "2026-11-30")
        gf_curr["broker"] = "广发证券"
        gf_curr["series"] = "周末五分钟全知道"
        gf_curr["compared_prev_report_id"] = "gf_1101"
        gf_curr["market_stance_slot"]["stance_tier"] = "structural_bull"
        gf_curr["market_stance_slot"]["self_declared_shift"] = "turn_more_positive"
        gf_curr["market_stance_slot"]["marginal_shift_note"] = "延续超跌修复判断，反弹概率略有上修但仍未确认趋势反转。"

        reports = [csc_prev, csc_flow, csc_curr, ht_prev, ht_flow, ht_curr, sws_prev, sws_curr, gf_prev, gf_curr]
        profiles = compute_broker_profiles(reports, ["2026-11-02", "2026-11-23", "2026-11-30"], market["hs300_history"])
        wk = aggregate_week_view("2026-11-30", "2026-11-23", reports, profiles, market)
        shifts_by_broker = {s["broker"]: s for s in wk["marginal_shifts"]}

        # CSC shift survives via tier change, uses clean factual summary citing 11-22 & 11-29 (NOT ETF flow!)
        self.assertIn("中信建投证券", shifts_by_broker)
        csc_shift = shifts_by_broker["中信建投证券"]
        self.assertEqual(csc_shift["from_label"], "防御谨慎")
        self.assertEqual(csc_shift["to_label"], "积极进攻")
        self.assertEqual(csc_shift["prev_report_date"], "2026-11-22")
        self.assertFalse(csc_shift["comparison_aligned"])
        self.assertNotIn("上期仅记录ETF流入", csc_shift["summary"])
        self.assertIn("2026-11-22", csc_shift["summary"])
        self.assertIn("中期底部未明", csc_shift["summary"])

        # Huatai unchanged tier + unaligned self_declared_shift is suppressed
        self.assertNotIn("华泰证券", shifts_by_broker)

        # GF same-tier turn_more_positive (结构偏多 -> 结构偏多) is filtered out as noise
        self.assertNotIn("广发证券", shifts_by_broker)

        # SWS aligned style_pivot keeps its LLM marginal_shift_note and clean style_pivot badge
        self.assertIn("申万宏源证券", shifts_by_broker)
        self.assertTrue(shifts_by_broker["申万宏源证券"]["comparison_aligned"])
        self.assertEqual(shifts_by_broker["申万宏源证券"]["shift_kind"], "style_pivot")
        self.assertEqual(shifts_by_broker["申万宏源证券"]["signal_badge"], "↺ 结构切换")
        self.assertEqual(shifts_by_broker["申万宏源证券"]["summary"], "维持结构偏多，主线由高拥挤算力切换至内需消费。")

        # When Stage 3 explicitly rules is_genuine_shift=False on a non-cross-tier style_pivot, it is vetoed
        import hashlib, json
        w30_ids = sorted(r["report_id"] for r in reports if r["week_mon"] == "2026-11-30")
        sig = hashlib.sha256(json.dumps(w30_ids).encode()).hexdigest()[:20]
        fake_cache = {
            sig: {
                "executive_clash_summary": "测试",
                "core_vs_all_divergence_note": "测试",
                "verified_shifts": [
                    {"broker": "申万宏源证券", "is_genuine_shift": False, "buy_side_interpretation": "换词不换意"},
                    {"broker": "中信建投证券", "is_genuine_shift": False, "buy_side_interpretation": "跨档转向仍受客观档位变化保护"},
                ],
                "emergent_narratives": [],
            }
        }
        wk_vetoed = aggregate_week_view("2026-11-30", "2026-11-23", reports, profiles, market, synthesis_cache=fake_cache)
        vetoed_brokers = {s["broker"] for s in wk_vetoed["marginal_shifts"]}
        self.assertNotIn("申万宏源证券", vetoed_brokers)
        self.assertIn("中信建投证券", vetoed_brokers)

    def test_real_archive_w49_shifts_have_no_cross_series_contamination(self):
        snap = build_full_snapshot(run_stage3=False)
        if "2026-11-30" not in snap["weeks"]:
            self.skipTest("2026-11-30 week not in recent_weeks window")
        shifts = {s["broker"]: s for s in snap["weeks"]["2026-11-30"]["marginal_shifts"]}

        self.assertIn("中信建投证券", shifts)
        csc = shifts["中信建投证券"]
        self.assertEqual(csc["from_label"], "防御谨慎")
        self.assertEqual(csc["to_label"], "积极进攻")
        self.assertEqual(csc["prev_report_date"], "2026-11-22")
        self.assertEqual(csc["prev_series"], "策略周思考")
        self.assertNotIn("上期仅记录ETF流入", csc["summary"])

        self.assertIn("国泰海通证券", shifts)
        gtht = shifts["国泰海通证券"]
        self.assertEqual(gtht["from_label"], "中性整固")
        self.assertEqual(gtht["to_label"], "结构偏多")
        self.assertEqual(gtht["prev_report_date"], "2026-11-08")
        self.assertNotIn("上期仅跟踪行业景气", gtht["summary"])

        self.assertIn("天风证券", shifts)
        tf = shifts["天风证券"]
        self.assertEqual(tf["from_label"], "防御谨慎")
        self.assertEqual(tf["to_label"], "结构偏多")
        self.assertEqual(tf["prev_report_date"], "2026-11-22")
        self.assertNotIn("未单独判断A股方向", tf["summary"])

        self.assertNotIn("华泰证券", shifts)

    def test_real_archive_w50_has_no_same_tier_directional_shifts(self):
        snap = build_full_snapshot(run_stage3=False)
        # Across every week, no same-tier card may carry directional up/down badges
        for w, wk in snap["weeks"].items():
            for s in wk["marginal_shifts"]:
                if s["from_label"] == s["to_label"]:
                    self.assertEqual(s["shift_kind"], "style_pivot", f"{w} {s['broker']} same-tier non-pivot")
                    self.assertEqual(s["signal_badge"], "↺ 结构切换", f"{w} {s['broker']} wrong badge")

        if "2026-12-07" in snap["weeks"]:
            w50 = {s["broker"]: s for s in snap["weeks"]["2026-12-07"]["marginal_shifts"]}
            self.assertNotIn("广发证券", w50)
            self.assertTrue({"华泰证券", "中信建投证券", "招商证券", "中信证券"}.issubset(set(w50.keys())))
            self.assertEqual(w50["中信证券"]["prev_report_date"], "2026-11-29")
            self.assertEqual(w50["中信证券"]["from_label"], "结构偏多")
            self.assertEqual(w50["中信证券"]["to_label"], "防御谨慎")

        if "2026-11-23" in snap["weeks"]:
            w48 = {s["broker"]: s for s in snap["weeks"]["2026-11-23"]["marginal_shifts"]}
            self.assertIn("2026-11-15", w48["中信建投证券"]["summary"])
            self.assertNotIn("延续正文回引的11月初", w48["中信建投证券"]["summary"])

        if "2026-10-19" in snap["weeks"]:
            w43 = {s["broker"]: s for s in snap["weeks"]["2026-10-19"]["marginal_shifts"]}
            self.assertIn("2026-10-15", w43["中金公司"]["summary"])
            self.assertNotIn("本期延续此前", w43["中金公司"]["summary"])

    def test_store_imports_as_direct_sibling_module(self):
        """Running `python scripts/report_io.py` puts scripts/ (not repo root) on sys.path;
        `import store` must succeed without `scripts` package on sys.path."""
        import os
        import subprocess
        import sys
        from pathlib import Path

        scripts_dir = str(Path(__file__).resolve().parents[1] / "scripts")
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        proc = subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                f"import sys; sys.path.insert(0, {scripts_dir!r}); import store; assert callable(store.previous_issue_for)",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"Direct sibling import failed: {proc.stderr}")

    def test_golden_stocks_week_mon_visibility_and_whole_portfolio_replacement(self):
        """Saturday monthly golden report (week_mon=W49) must not leak into W48, must evict dropped
        prior-month picks in W49, and must keep fresh vs retained status across the active month."""
        market = build_demo_market()

        def _stk(name: str, code: str, sw: str = "机械设备") -> dict:
            return {
                "stock_name": name,
                "stock_code": code,
                "sw_level1": sw,
                "portfolio_role": "core_bellwether",
                "recommend_logic": f"{name}推荐逻辑",
                "evidence_pids": ["P5-S1"],
                "evidence": [{"page": 5, "pid": "P5-S1", "heading": "金股组合", "text": name, "truncated": False}],
            }

        nov_golden = {
            **_sample_report("gj_nov_1030", "2026-10-30", "2026-10-26"),
            "broker": "国金证券",
            "is_core": False,
            "series": "月度策略及金股",
            "series_role": "golden",
            "title": "十一月策略及金股：不完美的底部",
            "golden_stocks_slot": [
                _stk("中国船舶", "600150.SH"),
                _stk("工业富联", "601138.SH", "电子"),
            ],
        }
        # Published Saturday 2026-11-28 -> week_mon is 2026-11-30 (W49)
        dec_golden = {
            **_sample_report("gj_dec_1128", "2026-11-28", "2026-11-30"),
            "broker": "国金证券",
            "is_core": False,
            "series": "月度策略及金股",
            "series_role": "golden",
            "title": "十二月策略及金股：最黑暗处最光明",
            "golden_stocks_slot": [
                _stk("中国船舶", "600150.SH"),
                _stk("中国平安", "601318.SH", "非银金融"),
            ],
        }
        w50_weekly = _sample_report("ht_w50_1207", "2026-12-07", "2026-12-07")

        reports = [nov_golden, dec_golden, w50_weekly]
        all_weeks = ["2026-10-26", "2026-11-23", "2026-11-30", "2026-12-07"]
        profiles = compute_broker_profiles(reports, all_weeks, market["hs300_history"])

        wk44 = aggregate_week_view("2026-10-26", None, reports, profiles, market)
        wk48 = aggregate_week_view("2026-11-23", "2026-10-26", reports, profiles, market)
        wk49 = aggregate_week_view("2026-11-30", "2026-11-23", reports, profiles, market)
        wk50 = aggregate_week_view("2026-12-07", "2026-11-30", reports, profiles, market)

        # W44 (release week of Nov golden stocks): fresh
        s44 = {s["stock_name"]: s for s in wk44["golden_stocks"]}
        self.assertEqual(set(s44.keys()), {"中国船舶", "工业富联"})
        self.assertEqual(s44["中国船舶"]["status"], "fresh")
        self.assertEqual(s44["中国船舶"]["issue_tag"], "11月金股·10-30")

        # W48: Saturday 2026-11-28 (W49) must NOT leak in; only 2026-10-30 is active as ongoing tracking
        s48 = {s["stock_name"]: s for s in wk48["golden_stocks"]}
        self.assertEqual(set(s48.keys()), {"中国船舶", "工业富联"})
        self.assertNotIn("中国平安", s48)
        for st in s48.values():
            self.assertEqual(st["report_date"], "2026-10-30")
            self.assertEqual(st["status"], "normal")
            self.assertEqual(st["broker_issues_all"], ["国金 (11月金股·10-30)"])

        # W49: 2026-11-28 replaces 2026-10-30 whole-portfolio; 工业富联 evicted, 中国平安 fresh, 中国船舶 normal
        s49 = {s["stock_name"]: s for s in wk49["golden_stocks"]}
        self.assertEqual(set(s49.keys()), {"中国船舶", "中国平安"})
        self.assertNotIn("工业富联", s49)
        self.assertEqual(s49["中国平安"]["status"], "fresh")
        self.assertEqual(s49["中国船舶"]["status"], "normal")
        self.assertEqual(s49["中国平安"]["issue_tag"], "12月金股·11-28")
        self.assertEqual(s49["中国平安"]["broker_issues_all"], ["国金 (12月金股·11-28)"])

        # W50 (mid-December): active Dec portfolio keeps prior-month diff (中国平安 fresh, 中国船舶 normal)
        s50 = {s["stock_name"]: s for s in wk50["golden_stocks"]}
        self.assertEqual(set(s50.keys()), {"中国船舶", "中国平安"})
        self.assertEqual(s50["中国平安"]["status"], "fresh")
        self.assertEqual(s50["中国船舶"]["status"], "normal")

        # Per-week IDs must never collide across weeks
        self.assertNotEqual(s48["中国船舶"]["id"], s49["中国船舶"]["id"])
        self.assertNotEqual(s49["中国船舶"]["id"], s50["中国船舶"]["id"])

    def test_real_archive_golden_stocks_no_w48_leakage_or_stale_mixing(self):
        snap = build_full_snapshot(run_stage3=False)
        seen_ids: set[str] = set()
        for week_mon, wk in snap["weeks"].items():
            for st in wk["golden_stocks"]:
                self.assertNotIn(st["id"], seen_ids, f"Duplicate golden stock lookup id across weeks: {st['id']}")
                seen_ids.add(st["id"])

        if "2026-11-23" in snap["weeks"]:
            gs_w48 = snap["weeks"]["2026-11-23"]["golden_stocks"]
            self.assertTrue(all(s["report_date"] <= "2026-11-27" for s in gs_w48))
            gj_dates_w48 = {s["report_date"] for s in gs_w48 if s["lead_broker"] == "国金证券"}
            self.assertEqual(gj_dates_w48, {"2026-10-30"})
            self.assertEqual(len([s for s in gs_w48 if s["lead_broker"] == "国金证券"]), 10)

        if "2026-11-30" in snap["weeks"]:
            gs_w49 = snap["weeks"]["2026-11-30"]["golden_stocks"]
            gj_w49 = [s for s in gs_w49 if s["lead_broker"] == "国金证券"]
            self.assertEqual({s["report_date"] for s in gj_w49}, {"2026-11-28"})
            self.assertEqual(len(gj_w49), 10)
            self.assertEqual(sum(1 for s in gj_w49 if s["status"] == "fresh"), 8)
            self.assertEqual(sum(1 for s in gj_w49 if s["status"] == "normal"), 2)


if __name__ == "__main__":
    unittest.main()

