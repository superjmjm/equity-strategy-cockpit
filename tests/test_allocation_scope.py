"""Allocation intent, parallel subjects and non-voting scope."""
import unittest

from engine.sector_evidence import intent, norm
from scripts.attribution import attribute, collect, stage3_input
from scripts.build_snapshot import report_priority


def line(subject, industries, text, logic=""):
    return dict(raw_theme_phrase=subject, sw_level1_list=industries, catalyst_logic=logic,
                vote_eligible=True, evidence_pids=["P2-S2"],
                evidence=[dict(pid="P2-S2", page=2, text=text)])


def evaluate(*lines, warnings=()):
    report = dict(report_id="example", title="策略", broker="华泰证券",
                  report_date="2026-12-13", sector_allocation_slot=dict(
                      overweight_lines=list(lines), cautious_lines=list(warnings)))
    return collect([report], report_priority)


class ScopeTests(unittest.TestCase):
    def test_parallel_chain(self):
        industries = ["石油石化", "煤炭", "交通运输"]
        for q in ("推荐：第一，以石油、油运、煤炭为代表的能源链。",
                  "我们推荐：第一，消费。第二，煤炭、石油和油运。"):
            ow, _, rows, _ = evaluate(line("能源", industries, q, "石油、油运、煤炭"))
            self.assertEqual(set(ow), set(industries))
            self.assertEqual({x["matched_subject"] for x in rows}, {"石油", "油运", "煤炭"})

    def test_direction_boundary(self):
        for q in ("若需求好转，我们推荐：第一，白电。第二，煤炭。",
                  "上周我们推荐：第一，白电。第二，煤炭。",
                  "建议配置白酒；煤炭成交额放大。", "推荐银行，但煤炭有风险。",
                  "看好石油带动煤炭", "只关注煤炭风险", "推荐银行。煤炭价格上涨。"):
            self.assertNotEqual(intent(norm(q), "煤炭", "ow"), "direct", q)

    def test_narrow_subjects(self):
        ow, _, _, _ = evaluate(line("股份行、化纤、航海装备", ["银行", "基础化工", "国防军工"],
                                    "建议配置股份行、化纤、航海装备。"))
        self.assertEqual(len(ow), 3)
        self.assertFalse(evaluate(line("油化工", ["基础化工"], "推荐油化工"))[0])

    def test_restricted_never_reenters_synthesis(self):
        for q in ["若利率回落，推荐银行", "本月择线模型关注银行", "仅限绝对收益资金，关注银行"]:
            ow, _, rows, sources = evaluate(line("银行", ["银行"], q))
            self.assertEqual(rows[0]["status"], "conditional")
            self.assertFalse(ow or stage3_input(sources))
            item = dict(cluster_title="银行", sw_sectors=["银行"], supporting_brokers=["华泰证券"])
            out = attribute(dict(emergent_narratives=[item]), rows, sources)
            self.assertEqual(out["narrative_leads"][0]["supporting_brokers"], [])

    def test_observation_not_vote(self):
        for q in ["银行盈利环比加速", "上周银行涨幅第一", "银行资金流入"]:
            ow, _, rows, _ = evaluate(line("银行", ["银行"], q))
            self.assertFalse(ow)
            self.assertEqual(rows[0]["status"], "observation")

    def test_warning_scope(self):
        pos = line("科技", ["电子"], "推荐PCB", "PCB")
        broad = line("高估值品种", ["电子"], "控制高估值品种")
        specific = line("PCB", ["电子"], "规避PCB")
        self.assertTrue(evaluate(pos, warnings=[broad])[0])
        self.assertEqual(evaluate(pos, warnings=[specific])[2][0]["status"], "mixed")

    def test_no_new_mapping(self):
        ow, _, _, _ = evaluate(line("煤炭、石油", ["煤炭"], "推荐石油、煤炭"))
        self.assertEqual(set(ow), {"煤炭"})
