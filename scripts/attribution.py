"""Ground industry votes and weekly model nominations in the archived lines."""
from collections import defaultdict
import re
from engine.sector_evidence import SUBJECTS, norm, supported

from scripts.report_scope import covered_broker, is_core_broker

def excerpts(line):
    return [norm(e["text"]) for e in line.get("evidence", [])
            if not e.get("context_only") and e.get("pid") and e["pid"] in (line.get("evidence_pids") or [])
            and e.get("page") and norm(e.get("text"))]


def classify(sw, line, side, *, expand=True):
    phrase = norm(line.get("raw_theme_phrase"))
    quotes = excerpts(line)
    if not phrase or not quotes:
        return "pending"
    words = [w for w in (sw, *SUBJECTS.get(sw, ())) if w in phrase]
    # A contradicted direction requires review, even if the label is literal.
    opposing = ("不(?:再)?(?:推荐|看好|超配)|规避|低配|减配" if side == "ow"
                else "不(?:再)?(?:规避|低配|减配)|超配|增配")
    if any(re.search(rf"(?:{opposing})(?:配置)?{re.escape(w)}", q)
           for w in words for q in quotes):
        return "pending"
    if expand and supported(sw, line, side, quotes):
        return "direct"
    base = excerpts(dict(line, evidence=[e for e in line["evidence"] if not e.get("supplemental")]))
    if any(w in q for w in words for q in base):
        return "direct"
    # A literal directional statement can clarify a single narrow label.
    verb = "超配|增配|推荐|看好" if side == "ow" else "低配|减配|规避|谨慎"
    if line.get("sw_level1_list") == [sw] and any(
            re.search(rf"(?:^|[，。；：、])(?:{verb}){re.escape(sw)}", q) for q in base):
        return "direct"
    return "pending" if words else "related"


def collect(reports, priority):
    grouped = defaultdict(list)
    sources = {}
    for r in reports:
        b = covered_broker(r["broker"]) or r["broker"]
        for side, key in (("ow", "overweight_lines"), ("caut", "cautious_lines")):
            for i, line in enumerate((r.get("sector_allocation_slot") or {}).get(key, [])):
                if line.get("vote_eligible") is not True:
                    continue
                sid = f'{r["report_id"]}-{side}-{i}'
                sources[sid] = dict(broker=b, is_core=is_core_broker(b), side=side,
                                    industries=line.get("sw_level1_list", []), phrase=line.get("raw_theme_phrase", ""), report_title=r["title"],
                                    report_date=r["report_date"], drive_file_id=r.get("drive_file_id"),
                                    evidence=[e for e in line.get("evidence", [])
                                              if e.get("pid") and e.get("page") and norm(e.get("text"))
                                              and e["pid"] in (line.get("evidence_pids") or [])],
                                    summary=line.get("catalyst_logic", ""))
                for sw in dict.fromkeys(line.get("sw_level1_list") or []):
                    grouped[sw, b].append((classify(sw, line, side), side, sid, r, line))

    votes = {"ow": defaultdict(dict), "caut": defaultdict(dict)}
    rows = []
    for (sw, b), items in sorted(grouped.items()):
        direct = [x for x in items if x[0] == "direct"]
        # An opposing line in the same highest-priority report may be a
        # qualified view. Never let a truncated excerpt flip it to one side.
        if direct:
            top = max(priority(x[3])[:-1] for x in direct)
            selected = [x for x in direct if priority(x[3])[:-1] == top]
            reports_in_play = {x[3]["report_id"] for x in selected}
            same = [x for x in items if x[3]["report_id"] in reports_in_play
                    and (x[0] != "related" or (sw in norm(x[4].get("catalyst_logic"))
                         and any(sw in q for q in excerpts(x[4]))))]
            # A newly recovered vote cannot silently resolve conflicting sides.
            if not any(classify(sw, x[4], x[1], expand=False) == "direct" for x in selected):
                same = [x for x in items if x[3]["report_id"] in reports_in_play]
            if len({x[1] for x in same}) > 1:
                status, selected = "mixed", same
            else:
                _, status, _, r, line = max(selected, key=lambda x: priority(x[3]))
                votes[status][sw][b] = (r, line)
        else:
            selected = items
            status = ("mixed" if len({x[1] for x in items}) > 1 else
                      "pending" if any(x[0] == "pending" for x in items) else "related")
        basis = None
        if status in ("ow", "caut"):
            basis = supported(sw, line, status, excerpts(line))
        rows.append(dict(sw=sw, matched_subject=basis, broker=b, is_core=is_core_broker(b), status=status,
                         ids=[x[2] for x in selected]))
    return votes["ow"], votes["caut"], rows, sources


def stage3_input(sources):
    grouped = defaultdict(list)
    for s in sources.values():
        if s["side"] == "ow" and s["phrase"] and s["evidence"]:
            grouped[s["broker"]].append(s["phrase"])
    return [dict(broker=b, overweights=sorted(set(v))) for b, v in sorted(grouped.items())]


def attribute(synthesis, rows, sources):
    """A cache hit and a new completion go through the same admission test."""
    accepted, leads = [], []
    # Topic support is independent of broad industry votes (e.g. AI应用).
    linked = defaultdict(dict)
    for row in rows:
        for sid in row["ids"]:
            linked[sid][row["sw"]] = row["status"]
    # Another theme from the same report may have won the industry slot.
    # Check its own source and keep the mixed-direction veto.
    mixed = {(r["broker"], r["sw"]) for r in rows if r["status"] == "mixed"}
    for sid, src in sources.items():
        for sw in src["industries"]:
            linked[sid].setdefault(sw, "mixed" if (src["broker"], sw) in mixed else "related")
    for item in synthesis.get("emergent_narratives") or []:
        subject = re.split("[：:]", item["cluster_title"], 1)[0].strip()
        terms = (norm(subject),)
        if re.fullmatch(r"(?:算力用电与)?(?:电网(?:与电力)?设备|电力设备)", subject):
            subject, terms = "电网及电力设备", ("电网设备", "电力设备")
        if subject in ("网络和数据安全", "网络与数据安全"):
            terms = ("网络和数据安全", "网络与数据安全")
        names = {covered_broker(n) or n for n in item["supporting_brokers"]}
        members = []
        for b in sorted(names):
            matches = {}
            for sid, src in sources.items():
                if src["broker"] != b or src["side"] != "ow":
                    continue
                states = {linked[sid][sw] for sw in item["sw_sectors"] if sw in linked[sid]}
                if not states:
                    continue
                hits = [t for t in terms if len(t) >= 2 and t in norm(src["phrase"])]
                grounded = any(t in norm(e.get("text")) for t in hits for e in src["evidence"] if not e.get("context_only"))
                if "mixed" in states and "ow" not in states:
                    status = "mixed"
                elif grounded and ("ow" in states or states == {"related"}):
                    status = "direct"
                else:
                    status = "pending" if hits else "related"
                matches.setdefault(status, []).append(sid)
            for status in ("direct", "pending", "mixed", "related"):
                if status in matches:
                    members.append(dict(broker=b, is_core=is_core_broker(b), status=status,
                                        ids=list(dict.fromkeys(matches[status]))))
                    break
        direct = [m["broker"] for m in members if m["status"] == "direct"]
        if members:
            (accepted if len(direct) >= 2 else leads).append(
                dict(item, subject=subject, supporting_brokers=direct, members=members))
    return dict(synthesis, emergent_narratives=accepted, narrative_leads=leads)
