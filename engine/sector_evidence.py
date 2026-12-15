"""Local, verbatim evidence selection. Never reassign an industry or a PID."""
import re
import unicodedata

# Only use within a mapping already proposed by the reader. Never fan out.
SUBJECTS = {
    "电力设备": ("电网设备", "光伏设备", "风电设备", "锂电池"),
    "电子": ("半导体", "集成电路", "PCB", "消费电子"),
    "机械设备": ("通用自动化", "机床", "工程机械"),
    "基础化工": ("化工",), "医药生物": ("创新药", "医疗器械", "连锁药房"),
    "交通运输": ("航运", "港口", "物流", "快递"),
    "非银金融": ("券商", "保险"), "家用电器": ("家电",),
    "有色金属": ("小金属", "贵金属"), "计算机": ("网络安全", "数据安全"),
    "国防军工": ("军工",), "公用事业": ("火电", "水电", "核电"),
}


def norm(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or "")).upper()


# Additional narrow subjects only with a matching allocation clause.
DETAILS = {
    "食品饮料": ("白酒", "乳制品", "乳品", "饮料乳品"),
    "家用电器": ("白电",), "有色金属": ("有色",),
    "医药生物": ("医疗服务", "医疗设备", "药品"),
    "机械设备": ("通用设备",), "纺织服饰": ("纺服",),
    "轻工制造": ("家具", "定制家居"), "建筑材料": ("建材",),
    "公用事业": ("水力发电",), "交通运输": ("交运",),
    "通信": ("6G", "通信设备"), "汽车": ("摩托车",),
    "传媒": ("出版",), "电子": ("电子硬件",),
}
CUES = {
    "ow": r"超配|增配|推荐|看好|优选|首选|关注|看多|重点布局|重点围绕|重点是|配置方向|配置建议|建议配置|择优配置",
    "caut": r"低配|减配|规避|回避|谨慎|警惕|不宜配置|不建议配置",
}
STOP = r"不再|不应|暂不|不宜|不建议|不推荐|不看好|无需|并非|避免|关注风险|风险提示|回顾|复盘|此前|上周|上月|曾经|若|假如|如果|一旦|涨幅|资金流|成交额|跑赢|涨跌幅|仍需关注|需跟踪|需关注|监测|观察|去年|上期|历史|前期推荐|维持低配"


def candidates(sw, line):
    context = norm(line.get("raw_theme_phrase")) + "|" + norm(line.get("catalyst_logic"))
    return [w for w in (sw, *SUBJECTS.get(sw, ()), *DETAILS.get(sw, ())) if w in context]


def spans(text, word):
    # Map normalized matches back to exact characters in the original PDF.
    return re.finditer(r"\s*".join(map(re.escape, word)), text, re.I)


def direction(text, word, side):
    """Require a nearby allocation cue, without crossing sentence or pivot."""
    for m in spans(text, word):
        left = re.split(r"[。;；!?！？|]|但|然而|而非", text[:m.start()])[-1]
        right = re.split(r"[。;；!?！？,]", text[m.end():m.end()+32])[0]
        if re.search(r"风险|承压|外部环境|变化情况|资金流|波动|走势|数据发布", right):
            continue
        if word == "电子" and right.startswith(("化学", "商务", "烟")):
            continue
        if word == "通信" and left.endswith("光"):
            continue
        if word == "化工" and left.endswith(("石油", "煤")):
            continue
        left = left.replace(",以及", "、").replace(",及", "、")
        if re.search(STOP, left) or re.match(r"(?:的)?(?:风险|拥挤|回调|下跌|减持|流出)", right):
            continue
        if re.search(CUES["caut" if side == "ow" else "ow"], left):
            continue
        hit = re.search(r"(?:" + CUES[side] + r")([^。,;；!?！？]{0,44})$", left)
        if hit and not re.search(r"数据|表现|变化|风险|跟踪|有望|可能|相较|受益于|带动|拉动|传导|需求端", hit[1]):
            return True
    return False


def supported(sw, line, side, quotes):
    for word in candidates(sw, line):
        if any(direction(q, word, side) for q in quotes):
            return word
    return None


def windows(text, line, side):
    """Keep original excerpt. Add bounded context only for missing matches."""
    text = text.strip()
    original = [e["text"] for e in line["evidence"]]
    seen = [norm(q) for q in original]
    found = []
    context = []
    for sw in line["sw_level1_list"]:
        if supported(sw, line, side, seen):
            continue
        fallback = None
        for word in candidates(sw, line):
            for match in spans(text, word):
                start = max(0, match.start() - 82)
                end = min(len(text), match.end() + 34)
                # Keep footers and contact details outside public quotes.
                noise = r"风险提示|下载日志|仅供内部|扫码获取|请务必阅读|免责声明|分析师声明|[A-Za-z0-9_.+-]+@|1[3-9]\d{9}"
                if re.search(noise, text[start:match.start()]):
                    continue
                marker = re.search(noise, text[match.end():end])
                if marker:
                    end = match.end() + marker.start()
                quote = text[start:end]
                if (fallback is None and word in norm(line.get("raw_theme_phrase"))
                        and not any(word in q for q in seen)):
                    fallback = (start, end)
                if not direction(norm(text[max(0, match.start()-160):end]), word, side):
                    continue
                if not direction(norm(quote), word, side) or any(norm(quote) in q for q in seen):
                    continue
                found.append((start, end))
                seen.append(norm(quote))
                break
            if supported(sw, line, side, seen):
                break
        if fallback and not supported(sw, line, side, seen):
            context.append(fallback)
    # A literal mention without a direction is only for human verification.
    merged = []
    for start, end in sorted(found):
        if merged and start <= merged[-1][1] and end - merged[-1][0] <= 260:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    result = [dict(text=text[a:b], offset=a, truncated=b < len(text), supplemental=True)
              for a, b in merged]
    for a, b in sorted(context):
        if not any(e["offset"] <= a and e["offset"] + len(e["text"]) >= b for e in result):
            if result and result[-1].get("context_only") and a <= result[-1]["offset"] + len(result[-1]["text"]) and b - result[-1]["offset"] <= 260:
                result[-1].update(text=text[result[-1]["offset"]:b], truncated=b < len(text))
            else:
                result.append(dict(text=text[a:b], offset=a, truncated=b < len(text),
                                   supplemental=True, context_only=True))
    return result
