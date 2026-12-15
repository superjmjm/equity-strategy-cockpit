import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.attribution import classify, collect, attribute
from scripts.build_snapshot import report_priority
from scripts.restore_sector_evidence import restore, supplement
from engine.sector_evidence import windows


def sample(phrase="稳定红利", logic="银行分红稳健", sw="银行"):
    return dict(sw_level1_list=[sw], raw_theme_phrase=phrase, catalyst_logic=logic,
                evidence_pids=["P4-S7"], vote_eligible=True,
                evidence=[dict(pid="P4-S7", page=4, text="甲" * 260, truncated=True)])


def report(line):
    return dict(report_id="sample", title="测试", broker="华泰证券", report_date="2026-12-13",
                sector_allocation_slot=dict(overweight_lines=[line], cautious_lines=[]))


def index(sentence):
    return dict(report_id="sample", paragraphs=[dict(pid="P4-S7", page=4, text="甲" * 350 + "。" + sentence)])


class RecoveryTest(unittest.TestCase):
    def test_restore_exact_and_idempotent(self):
        r = report(sample())
        idx = index("红利仍作底仓，重点关注银 行、火电。")
        changes = supplement(r, idx)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "add.json"
            path.write_text(json.dumps({"sample": changes}))
            old = copy.deepcopy(r)
            old["sector_allocation_slot"]["overweight_lines"][0]["raw_theme_phrase"] = "新版"
            self.assertFalse(collect(restore([old], path), report_priority)[0])
            restore([r], path)
            restore([r], path)
            line = r["sector_allocation_slot"]["overweight_lines"][0]
            self.assertEqual(len(line["evidence"]), 2)
            ev = line["evidence"][1]
            self.assertTrue(idx["paragraphs"][0]["text"].startswith(ev["text"], ev["offset"]))
            self.assertEqual(classify("银行", line, "ow"), "direct")

    def test_fail_closed(self):
        r = report(sample())
        idx = index("建议关注银行。")
        with self.assertRaises(ValueError):
            supplement(r, dict(idx, report_id="different"))
        for field, value in [("pid", "P4-S5"), ("page", 5), ("text", "建议关注银行")]:
            bad = copy.deepcopy(idx)
            bad["paragraphs"][0][field] = value
            self.assertFalse(supplement(r, bad))
        r["sector_allocation_slot"]["overweight_lines"][0]["vote_eligible"] = False
        self.assertFalse(supplement(r, idx))

    def test_no_inferred_votes(self):
        for sentence in ("上周推荐银行", "若利率回落建议关注银行", "不建议关注银行",
                         "后续仍需关注银行外部环境变化情况", "建议关注银行风险",
                         "看好保险。银行涨幅较高", "推荐保险带动银行"):
            line = sample()
            line["evidence"][0]["text"] = sentence
            self.assertNotEqual(classify("银行", line, "ow"), "direct", sentence)
        line = sample("算力、存力、电力", "供电需求提升", "电力设备")
        line["evidence"][0]["text"] = "关注算力、存力、电力及电网设备"
        self.assertEqual(classify("电力设备", line, "ow"), "related")

    def test_context_only_is_never_support(self):
        line = sample("网络安全", "科技方向", "计算机")
        text = "甲" * 360 + "。上周复盘，网络安全表现突出。"
        context = windows(text, line, "ow")
        self.assertTrue(context[0]["context_only"])
        line["evidence"].extend(dict(e, page=4, pid="P4-S7") for e in context)
        self.assertEqual(classify("计算机", line, "ow"), "pending")

    def test_warning_veto(self):
        r = report(sample())
        slot = r["sector_allocation_slot"]
        slot["overweight_lines"][0]["evidence"][0]["text"] = "建议关注银行"
        slot["cautious_lines"] = [sample("金融板块", "交易拥挤")]
        ow, caut, rows, _ = collect([r], report_priority)
        self.assertFalse(ow or caut)
        self.assertEqual(rows[0]["status"], "mixed")

    def test_other_theme_survives_same_industry(self):
        first = sample("AI应用", "主题", "计算机")
        first["evidence"][0]["text"] = "关注AI应用"
        second = sample("网络安全", "网络安全", "计算机")
        second["evidence"][0]["text"] = "关注网络安全"
        r = report(first)
        r["sector_allocation_slot"]["overweight_lines"].append(second)
        ow, _, rows, sources = collect([r], report_priority)
        self.assertEqual(len(ow["计算机"]), 1)
        syn = dict(emergent_narratives=[dict(cluster_title="AI应用", sw_sectors=["计算机"],
                                             supporting_brokers=["华泰证券"])])
        self.assertEqual(attribute(syn, rows, sources)["narrative_leads"][0]["supporting_brokers"],
                         ["华泰证券"])
