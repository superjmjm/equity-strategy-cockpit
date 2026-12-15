import copy
import unittest

from engine.reader import _hydrate_evidence
from scripts.attribution import attribute, collect, stage3_input
from scripts.build_snapshot import report_priority


def report(broker, phrase, text=None, sw="电力设备"):
    line = dict(raw_theme_phrase=phrase, sw_level1_list=[sw], vote_eligible=True,
                evidence_pids=["P1"], evidence=[dict(pid="P1", page=1, text=text or phrase)])
    return dict(broker=broker, report_id=broker, report_date="2026-12-13", title="测试",
                sector_allocation_slot=dict(overweight_lines=[line], cautious_lines=[]))


class AttributionTest(unittest.TestCase):
    def test_equipment_control_with_complete_quotes(self):
        fixtures = [report(b, phrase) for b, phrase in [
            ("华泰证券", "通用自动化、电力设备"), ("申万宏源证券", "电网设备和6G"),
            ("天风证券", "算力、存力、电力"), ("国金证券", "设备（机械设备、电新）"),
            ("中信证券", "高端工控海缆与核心元器件")]]
        names = [r["broker"] for r in fixtures] + ["华泰", "不存在"]
        cache = dict(emergent_narratives=[dict(cluster_title="电网与电力设备",
                     sw_sectors=["电力设备"], supporting_brokers=names)])
        before = copy.deepcopy(cache)
        ow, _, rows, sources = collect(fixtures + fixtures[:1], report_priority)
        self.assertEqual(set(ow["电力设备"]), set(names[:2]))
        cluster = attribute(cache, rows, sources)["emergent_narratives"][0]
        self.assertEqual(set(cluster["supporting_brokers"]), set(names[:2]))
        self.assertEqual(sum(m["status"] == "related" for m in cluster["members"]), 3)
        self.assertEqual(cache, before)

        fixtures[1] = report("申万宏源证券", "电网设备和6G", "截断的段首")
        _, _, rows, sources = collect(fixtures, report_priority)
        clean = attribute(cache, rows, sources)
        self.assertFalse(clean["emergent_narratives"])
        self.assertEqual(clean["narrative_leads"][0]["supporting_brokers"], ["华泰证券"])

    def test_mixed_missing_and_ineligible(self):
        r = report("中金公司", "银行", sw="银行")
        slot = r["sector_allocation_slot"]
        slot["cautious_lines"] = slot["overweight_lines"]
        ow, caut, rows, _ = collect([r], report_priority)
        self.assertFalse(ow or caut)
        self.assertEqual(rows[0]["status"], "mixed")
        slot["overweight_lines"][0]["vote_eligible"] = False
        _, _, rows, sources = collect([r], report_priority)
        self.assertFalse(rows or stage3_input(sources))
        r = report("华泰证券", "电网设备")
        r["sector_allocation_slot"]["overweight_lines"][0]["evidence_pids"] = ["wrong"]
        ow, _, rows, sources = collect([r], report_priority)
        self.assertFalse(ow or stage3_input(sources))
        self.assertEqual(rows[0]["status"], "pending")

    def test_theme_is_not_a_sector_vote(self):
        reps = [report(b, "AI应用", "重视AI 应用", "计算机") for b in ("中信证券", "华泰证券")]
        ow, _, rows, sources = collect(reps, report_priority)
        self.assertFalse(ow)
        cache = dict(emergent_narratives=[dict(cluster_title="AI应用：验证", sw_sectors=["计算机"],
                                              supporting_brokers=["中信证券", "华泰证券"])])
        self.assertEqual(len(attribute(cache, rows, sources)["emergent_narratives"]), 1)

    def test_opposite_quote_and_unrelated_warning(self):
        r = report("华泰证券", "电力设备", "不推荐电力设备")
        ow, _, rows, _ = collect([r], report_priority)
        self.assertFalse(ow)
        self.assertEqual(rows[0]["status"], "pending")
        r = report("华泰证券", "电力设备")
        r["sector_allocation_slot"]["cautious_lines"] = report(
            "华泰证券", "纯题材品种")["sector_allocation_slot"]["overweight_lines"]
        ow, _, _, _ = collect([r], report_priority)
        self.assertIn("华泰证券", ow["电力设备"])

    def test_excerpt_centering(self):
        text = "甲" * 320 + "电网 设备和6G" + "乙" * 180
        excerpt = _hydrate_evidence(["p"], {"p": dict(text=text, page=4)}, "电网设备和6G")[0]
        self.assertIn("电网 设备", excerpt["text"])
        self.assertIn(excerpt["text"], text)
        self.assertEqual(len(excerpt["text"]), 260)
