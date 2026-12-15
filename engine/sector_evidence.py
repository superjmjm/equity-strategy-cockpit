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
    "家用电器": ("白电",), "有色金属": ("有色", "工业金属", "稀土"),
    "医药生物": ("医疗服务", "医疗设备", "药品", "AI制药", "CXO"),
    "机械设备": ("通用设备", "智能农机"), "纺织服饰": ("纺服", "纺织制造", "纺织服装"),
    "轻工制造": ("家具", "定制家居"), "建筑材料": ("建材",),
    "公用事业": ("水力发电",), "交通运输": ("交运", "油运", "铁路公路"),
    "通信": ("6G", "通信设备", "光通信", "运营商", "高速互联"), "汽车": ("摩托车",),
    "传媒": ("出版",), "电子": ("电子硬件", "国产芯片", "晶圆制造"),
    "电力设备": ("储能系统", "逆变器", "户用光储", "锂电设备", "变压器"),
    "银行": ("股份行", "城商行", "国有大行"),
    "计算机": ("服务器",), "国防军工": ("航海装备",),
    "石油石化": ("石油", "油化工", "炼化"),
    "基础化工": ("化纤", "氨纶", "制冷剂", "合成树脂"),
    "农林牧渔": ("种业", "生物育种", "养殖业"),
}
CUES = {
    "ow": r"超配|增配|推荐|看好|优选|首选|重点(?:方向)?不变|底仓配置|重点配置|优先配置|建议布局|择优布局|关注|看多|重点布局|重点围绕|重点是|配置方向|配置建议|建议配置|择优配置",
    "caut": r"低配|减配|规避|回避|谨慎|警惕|不宜配置|不建议配置",
}
STOP = r"不关注|不宜关注|未推荐|不再|不应|暂不|不宜|不建议|不推荐|不看好|无需|并非|避免|关注风险|风险提示|回顾|复盘|此前|上周|上月|曾经|若|假如|如果|一旦|涨幅|资金流|成交额|跑赢|涨跌幅|仍需关注|需跟踪|需关注|监测|观察|去年|上期|历史|前期推荐|维持低配"


def candidates(sw, line):
    context = norm(line.get("raw_theme_phrase")) + "|" + norm(line.get("catalyst_logic"))
    return [w for w in (sw, *SUBJECTS.get(sw, ()), *DETAILS.get(sw, ())) if w in context]


def spans(text, word):
    # Map normalized matches back to exact characters in the original PDF.
    return re.finditer(r"\s*".join(map(re.escape, word)), text, re.I)


# Classification is local to one occurrence, never a whole PDF or a whole PID.
CONDITION = re.compile(
    r"如果|假如|一旦|若|前提下|有待确认|仅限|更适合|适用于|针对.{0,12}资金|"
    r"绝对收益资金|无刚性负债|没有刚性负债|模型(?:重点)?关注|模型筛选|"
    r"调整后,?仍?可关注|反弹中,|反弹时|反弹窗口|中期关注|待.{1,16}后再"
)
OBSERVE = re.compile(r"盈利.{0,8}(?:提速|加速|改善|潜力)|环比加速|景气逻辑|盈利增长潜力|"
                     r"业绩预告|涨幅|资金流|回顾|复盘|净流入|景气验证|等待.{0,6}验证")
BREAK = r"[。;；!?！？|]|但是|然而|而非|转而|但"


def intent(text, word, side):
    """Classify a named subject in a normalized, verbatim quotation."""
    verdicts = set()
    for m in spans(text, word):
        prefix = text[:m.start()]
        sentence = re.split(r"[。!?！？|]", prefix)[-1]
        left = re.split(BREAK, sentence)[-1]
        tail = re.split(BREAK, text[m.end():])[0]
        right = tail.split(",")[0][:32]
        if word == "电子" and right.startswith(("化学", "商务", "烟")):
            continue
        if word == "化工" and left.endswith(("石油", "煤", "油", "石")):
            continue
        if word == "石油" and right.startswith(("价格", "需求", "库存")):
            continue
        if word == "通信" and left.endswith("光"):
            continue
        # Keep conditions on a numbered recommendation in scope on item 2.
        heading = re.search(r"(?:^|[。!?！？|])([^。!?！？|]{0,110}(?:推荐|配置建议):第一[^。]{1,115})。第[二三四]", prefix[-275:])
        if (CONDITION.search(left) or (heading and CONDITION.search(heading[1]))
                or re.search(r"(?:等待|压力测试期|调整|企稳)(?:过)?后[,再]", tail[:32])
                or re.match(r"(?:仅限|适用于|需等待)", right)):
            verdicts.add("conditional")
            continue
        if side == "caut" and re.match(r"(?:板块)?估值或形成(?:一定)?压力", right) and not re.search(STOP, left):
            return "direct"
        if re.search(r"风险|承压|外部环境|变化情况|资金流|波动|走势|数据发布", right) or re.match(
                r"(?:的)?(?:拥挤|回调|下跌|减持|流出)", right):
            verdicts.add("observation")
            continue
        if (heading and re.search(STOP, heading[1])) or re.search(STOP, left) or re.search(CUES["caut" if side == "ow" else "ow"], left):
            verdicts.add("observation")
            continue
        # Allow an ordinal introduction or a list join, never a free clause.
        lead = re.sub(r",(?=以及|及|并关注)", "、", left)
        lead = re.sub(r"\)(?:,)(?=[^,()]{1,10}\()", ")、", lead)
        lead = re.sub(r"第[一二三四五六七八九十]+,", "", lead)
        cues = list(re.finditer(CUES[side], lead))
        gap = lead[cues[-1].end():] if cues else None
        if (gap is not None and len(gap) <= 60 and "," not in gap
                and not re.search(r"第[一二三四五六七八九十]季度|同比上升", gap)
                and not re.search(r"数据|表现|变化|风险|跟踪|有望|可能|相较|带动|拉动|传导|需求端|受益于$", gap)
                and not re.search(r"关注度|关注点|关注的焦点|关注.{0,8}风险", lead)):
            return "direct"
        if side == "ow":
            if re.match(r"(?:红利)?(?:仍|继续)?(?:应)?作为底仓", right):
                return "direct"
            if re.search(r"(?:推荐|看好|建议配置):1[、.)][^。;]{1,68};2[、.)][^。;,]{0,44}$", sentence):
                return "direct"
            if re.search(r"关注[两二三四]条主线。1[、.)][^。,;]{0,38}$", prefix):
                return "direct"
            if re.search(r"建议.{0,35}$", left) and re.match(r"[^,]{0,24}择优布局", tail):
                return "direct"
            # A numbered recommendation may span sentences; require consecutive
            # list items and the same explicit allocation heading.
            if heading and re.search(r"。第[二三四],?[^,。]{0,35}$", prefix):
                return "direct"
            if (re.search(r"(?:防御配置保持|底仓配置):[^。]{0,80}$", sentence)
                    and not re.search(STOP, sentence)):
                return "direct"
        if OBSERVE.search(left[-60:] + tail[:55]) or re.search(
                r"最终筛选|入选名单|其中覆盖|产量同比|同比增幅", left[-75:] + right):
            verdicts.add("observation")
    return next((v for v in ("conditional", "observation") if v in verdicts), None)


def direction(text, word, side):
    return intent(text, word, side) == "direct"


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
        restricted = None
        for word in candidates(sw, line):
            for match in spans(text, word):
                start = max(0, match.start() - 136)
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
                state = intent(norm(text[max(0, match.start()-160):end]), word, side)
                if state == "conditional" and not any(norm(quote) in q for q in seen):
                    restricted = (start, end)
                if state != "direct":
                    continue
                if not direction(norm(quote), word, side) or any(norm(quote) in q for q in seen):
                    continue
                found.append((start, end))
                seen.append(norm(quote))
                break
            if supported(sw, line, side, seen):
                break
        if not supported(sw, line, side, seen):
            if restricted:
                context.append(restricted)
            elif fallback:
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
