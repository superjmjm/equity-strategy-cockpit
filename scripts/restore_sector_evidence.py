"""Rebuild a small, version-bound supplement from local PDF backups only."""
from hashlib import sha256
import json
from pathlib import Path
from engine.sector_evidence import windows

PATH = Path(__file__).resolve().parents[1] / "data" / "sector_evidence.json"


def signature(line):
    return sha256(json.dumps(line, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def eligible(report):
    for key, side in (("overweight_lines", "ow"), ("cautious_lines", "caut")):
        for line in (report.get("sector_allocation_slot") or {}).get(key, []):
            if line.get("vote_eligible") is True:
                yield line, side


def supplement(report, index):
    if index["report_id"] != report["report_id"]:
        raise ValueError("PDF checksum mismatch")
    by_pid = {p["pid"]: p for p in index["paragraphs"]}
    result = {}
    for line, side in eligible(report):
        extra = []
        for ev in line.get("evidence", []):
            pid = ev["pid"]
            p = by_pid.get(pid)
            if not (ev.get("truncated") and p and pid in line["evidence_pids"]
                    and ev["page"] == p["page"] and ev["text"]
                    and ev["text"] in p["text"].strip()):
                continue
            for w in windows(p["text"], line, side):
                extra.append(dict(w, pid=pid, page=p["page"]))
        if extra:
            result[side + signature(line)] = extra
    return result


def restore(reports, path=PATH):
    if not path.exists():
        return reports
    data = json.loads(path.read_bytes())
    for report in reports:
        matches = data.get(report["report_id"])
        if not matches:
            continue
        for line, side in eligible(report):
            extra = matches.get(side + signature(line), [])
            valid = {(e["pid"], e["page"]) for e in line["evidence"] if e["pid"] in line["evidence_pids"]}
            line["evidence"].extend(e for e in extra if (e["pid"], e["page"]) in valid
                                    and 0 < len(e["text"]) <= 260 and e.get("supplemental"))
    return reports


if __name__ == "__main__":
    import sys
    from engine.source import index_pdf
    from scripts.store import load_all_reports, atomic_write_json

    directory = Path(sys.argv[1])
    data = json.loads(PATH.read_bytes()) if PATH.exists() else {}
    for report in load_all_reports():
        rid = report["report_id"]
        pdf = directory / (rid + ".pdf")
        if pdf.is_file():
            hits = supplement(report, index_pdf(pdf.read_bytes()))
            if hits:
                data[rid] = hits
            else:
                data.pop(rid, None)
    atomic_write_json(PATH, data)
