"""严格核对证据和责任归属。任何持久化引文都是目标版本的真实切片。"""
import re
import unicodedata
from datetime import date, timedelta
from difflib import SequenceMatcher

from app.core.errors import AppError
from app.schemas.llm import Extraction
from .transcript import PREFIX, is_header, sentence_spans

OFFER = re.compile(r"我(?:这边)?(?:可以(?:先|一起)?|先|来(?:做|负责)?|负责)")
PROPOSAL = re.compile(r"提议|建议|提案|不妨|是否|要不要|或许|我(?:这边)?可以|\bpropos(?:e|ed|es|ing)\b|suggest|what if", re.I)
DEFER = re.compile(r"今天(?:先)?不定|暂(?:时)?不定|没(?:有)?定|尚未(?:决定|确定)|不确定|还未定|待定|先记着|下次再(?:说|讨论)|不拍板|搁置|未决定|not (?:yet )?(?:decided|approved)|no decision|defer", re.I)
DECISION = re.compile(r"决定|确定|达成一致|同意|确认|通过|拍板|敲定|定为|就按|一致采用|agreed|approved|decided|confirmed", re.I)
NEGATION = re.compile(r"不(?:采用|同意|批准|允许|执行|考虑|负责|举办|开放|参加|做|要|能|收|用)|否决|取消|不再|不得|未(?:通过|批准|同意)|\b(?:not|rejected|cancelled)\b", re.I)
DATE_EXPR = re.compile(r"\d{4}[-年/]\d{1,2}[-月/]\d{1,2}日?|\d{1,2}月\d{1,2}[日号]|(?:下下|下|本|这)?(?:周|星期|礼拜)[一二三四五六日天]|今天|明后天|明天|后天|尽快|近期|下周再看|稍后|时间待定|日期待定|day after tomorrow|tomorrow|today|(?:next |this )?(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)|asap|soon", re.I)
CLOCK = r"(?:(凌晨|早上|上午|中午|下午|傍晚|晚上)?([0-9零〇一二两三四五六七八九十]{1,3})[点时](半|[0-9零〇一二三四五六七八九十]{1,3}分)?|([0-9]{1,2}):([0-9]{2}))"
# 供分句器嵌入的表达式只匹配整段日期，不暴露钟点解析用的捕获组。
DUE_PHRASE = re.compile(r"(?:" + DATE_EXPR.pattern + r")(?:\s*" + re.sub(r"\((?!\?)", "(?:", CLOCK) + r")?(?:之?前)?", re.I)
VAGUE = re.compile(r"尽快|近期|再看|待定|稍后|明后天|asap|soon|tbd", re.I)
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def deferred(text, accepted=False):
    # 分工或时间未定不等于整个事项尚未决定。
    text = re.sub(r"(?:负责人|责任人|人选|时间|期限|日期|截止时间)\s*[：:为是]?\s*(?:目前|现在|暂|暂时|还|仍)?\s*(?:待定|未定|待确认|尚未确定|不确定|还没定)", "", text)
    agreement = re.search(r"(?<!不)(?<!未)同意|达成一致|就按|敲定|已(?:经)?(?:确定|决定|通过)|(?:可以|好)[，,。 ]*你(?:来|负责)|\b(?:agreed|approved)\b", text, re.I)
    return bool(DEFER.search(text) or (PROPOSAL.search(text) and not (accepted or agreement)))


def loses_negation(claim, context):
    if not NEGATION.search(context):
        return bool(NEGATION.search(claim))
    if re.search(r"不|否|取消|未|\b(?:not|rejected|cancelled)\b", claim, re.I):
        return False
    # 一条引文可以同时包含肯定和否定两句，保留独立有依据的肯定部分。
    return not any(claim.strip("。！？.! ") in clause for clause in re.split(r"[，,。！？；;\n]", context)
                   if not NEGATION.search(clause))


def _calendar_day(value, meeting_date):
    if meeting_date and re.fullmatch(r"\d{1,2}月\d{1,2}[日号]", value):
        value = f"{meeting_date.year}年" + value.replace("号", "日")
    full = re.fullmatch(r"(\d{4})[-年/](\d{1,2})[-月/](\d{1,2})日?", value)
    if full:
        try:
            return date(*map(int, full.groups()))
        except ValueError:
            return None
    if meeting_date is None:
        return None
    relative = {"今天": 0, "today": 0, "明天": 1, "tomorrow": 1, "后天": 2, "day after tomorrow": 2}
    if value in relative:
        return meeting_date + timedelta(days=relative[value])
    zh = re.fullmatch(r"(下下|下|本|这)?(?:周|星期|礼拜)([一二三四五六日天])", value)
    en = re.fullmatch(r"(next |this )?(" + "|".join(DAYS) + ")", value)
    if not (zh or en):
        return None
    week = 2 if value.startswith("下下") else int(value.startswith(("下", "next")))
    weekday = "一二三四五六日".index(zh[2].replace("天", "日")) if zh else DAYS.index(en[2])
    return meeting_date + timedelta(days=7 * week + weekday - meeting_date.weekday())


def chinese_number(value):
    digits = "零一二三四五六七八九"
    value = value.replace("两", "二").replace("〇", "零")
    if value.isascii() and value.isdigit():
        return int(value)
    if "十" in value:
        tens, _, units = value.partition("十")
        if tens in ("", *digits) and units in ("", *digits):
            return 10 * (digits.index(tens) if tens else 1) + (digits.index(units) if units else 0)
    if value and all(c in digits for c in value):
        return int("".join(str(digits.index(c)) for c in value))
    return None


def deadline_values(raw, meeting_date):
    """返回日期和唯一展示文本；不能完整解析时保留用户或模型的原话。"""
    if not raw or VAGUE.search(raw):
        return None, raw
    value = raw.strip().lower().removesuffix("前").removesuffix("之").strip()
    clock = re.search(CLOCK + "$", value)
    day = _calendar_day(value[:clock.start()].strip() if clock else value, meeting_date)
    if not day or not clock:
        return day, day.isoformat() if day else raw
    parsed = clock_value(clock)
    return (day, f"{day.isoformat()} {parsed}") if parsed else (None, raw)


def clock_value(clock):
    """将匹配到的中文或数字钟点转换为 24 小时时刻。"""
    period, hour_text, minute_text, hour24, minute24 = clock.groups()
    hour = chinese_number(hour24 or hour_text)
    minute = 30 if minute_text == "半" else chinese_number(minute24 or (minute_text or "0").rstrip("分"))
    if hour is None or minute is None or hour > 23 or minute > 59 or (period and hour > 12):
        return None
    if period in ("下午", "傍晚", "晚上") and hour < 12 or period == "中午" and 1 <= hour <= 5:
        hour += 12
    if period == "凌晨" and hour == 12:
        hour = 0
    return f"{hour:02d}:{minute:02d}"


def resolve_date(raw, meeting_date: date | None):
    return deadline_values(raw, meeting_date)[0]


def folded(text):
    # 保留规范化字符到原始码点的位置，大小写折叠可能把一个字符展开为多个。
    chars, offsets = [], []
    for i, char in enumerate(text):
        for c in unicodedata.normalize("NFKC", char).casefold():
            if not (c.isspace() or unicodedata.category(c).startswith("P")):
                chars.append(c)
                offsets.append(i)
    return "".join(chars), offsets


def _positions(text, needle):
    start = text.find(needle)
    while start >= 0:
        yield start
        start = text.find(needle, start + 1)


class Grounder:
    def __init__(self, doc_id, text, segments):
        self.doc_id, self.text = doc_id, text
        self.segments = {s.segment_index: s for s in segments}
        self.normal = {}

    def context(self, ref):
        """核对引文所在的完整句，保留被截掉的否定词，不串入同人另一个议题。"""
        segment = self.segments[ref["segment_index"]]
        start, end = ref["char_start"] - segment.char_start, ref["char_end"] - segment.char_start
        sentences = list(sentence_spans(segment.text))
        context = []
        for i, (a, b) in enumerate(sentences):
            if a < end and b > start:
                context.append(segment.text[a:b])
                if i+1 < len(sentences) and b >= end:
                    x, y = sentences[i+1]
                    qualifier = segment.text[x:y]
                    if re.match(r"^(?:这[项个件事]+|不过|但)?(?:今天(?:先)?不定|暂不定|先记着|下次再讨论|待定)[。！；\s]*$", qualifier):
                        context.append(qualifier)
        return " ".join(context)

    def reference(self, s, start, end, level):
        a, b = s.char_start + start, s.char_start + end
        quote = self.text[a:b]
        if start < 0 or end > len(s.text) or start >= end or s.text[start:end] != quote:
            return None
        return dict(document_id=self.doc_id, segment_index=s.segment_index, char_start=a, char_end=b,
                    quote=quote, match_level=level)

    def match(self, hint):
        region = list(self.segments.values()) if hint.segment_index is None else [self.segments.get(hint.segment_index)]
        region = [s for s in region if s is not None]
        query = hint.quote
        normalized, _ = folded(query)
        for level in ("exact", "normalized", "fuzzy"):
            hits = []
            for s in region:
                if level == "exact":
                    for p in _positions(s.text, query):
                        hits.append((s, p, p + len(query)))
                        if len(hits) > 1:
                            return None
                elif level == "normalized" and normalized:
                    if s.segment_index not in self.normal:
                        self.normal[s.segment_index] = folded(s.text)
                    body, offsets = self.normal[s.segment_index]
                    for p in _positions(body, normalized):
                        hits.append((s, offsets[p], offsets[p + len(normalized) - 1] + 1))
                        if len(hits) > 1:
                            return None
                elif level == "fuzzy" and len(normalized) >= 5:
                    for start, end in sentence_spans(s.text):
                        prefix = PREFIX.match(s.text[start:end])
                        start += prefix.end() if prefix else 0
                        body, offsets = folded(s.text[start:end])
                        # 用最长连续匹配估计局部窗口，在窗口内评估相似度。
                        # 命中后继续查同句余下部分，同一引文有两个位置时不猜。
                        cursor = 0
                        while len(body) - cursor >= len(normalized) * .72:
                            anchor = SequenceMatcher(None, normalized, body[cursor:], autojunk=False).find_longest_match()
                            if anchor.size < 2:
                                break
                            estimate = cursor + anchor.b - anchor.a
                            slack = max(1, len(normalized) // 6)
                            lo = max(cursor, estimate - slack)
                            hi = min(len(body), estimate + len(normalized) + slack)
                            blocks = SequenceMatcher(None, normalized, body[lo:hi], autojunk=False).get_matching_blocks()[:-1]
                            first, last = blocks[0], blocks[-1]
                            left = max(lo, lo + first.b - first.a)
                            right = min(hi, lo + last.b + len(normalized) - last.a)
                            if SequenceMatcher(None, normalized, body[left:right], autojunk=False).ratio() >= .86:
                                finish = start + offsets[right-1] + 1
                                if finish < end and query[-1] == s.text[finish]:
                                    finish += 1
                                hits.append((s, start + offsets[left], finish))
                                if len(hits) > 1:
                                    return None
                                cursor = right
                            else:
                                cursor += anchor.b + anchor.size
            if hits:
                return self.reference(*hits[0], level)
        return None

    def validate_manual(self, refs):
        checked = []
        for ref in refs:
            s = self.segments.get(ref.segment_index)
            if (ref.document_id != self.doc_id or s is None
                    or not s.char_start <= ref.char_start < ref.char_end <= s.char_end
                    or self.text[ref.char_start:ref.char_end] != ref.quote):
                raise AppError(422, 42212, "引用与该版原文或分句不一致，请重新选择")
            checked.append(ref.model_dump())
        return checked


FRAMING = re.compile(r"^(?:是否|要不要|能否|关于|需不需要|建议|需要|大家|会议|我们)")


QUANTITIES = r"[零〇一二两三四五六七八九十百千万]+(?=[人种元份场点名台张天项月日年])"


def comparable(text, meeting_date=None):
    """统一数量和星期写法；会议年份只能作为日期的年份补全。"""
    def normalize_quantity(match):
        number = chinese_number(match[0])
        return str(number) if number is not None else match[0]

    text = re.sub(QUANTITIES, normalize_quantity, text).replace("这周", "本周")
    if meeting_date:
        text = re.sub(fr"(?<!\d){meeting_date.year}年", "", text)
    return text


def numbers_supported(claim, context):
    pattern = r"\d+(?:\.\d+)?|" + QUANTITIES
    month_day = r"(\d{1,2})月(\d{1,2})[日号]"
    return (set(re.findall(pattern, claim)) <= set(re.findall(pattern, context))
            and set(re.findall(month_day, claim)) <= set(re.findall(month_day, context)))


def supported(claim, quotes, meeting_date=None):
    """条目核对保留内容相关性、数字和否定三项保护。"""
    context = " ".join(quotes)
    if conflicts_with_year(claim, context, meeting_date):
        return False
    claim = comparable(claim, meeting_date)
    context = comparable(context, meeting_date)
    a, _ = folded(claim)
    b, _ = folded(context)
    if not a or not b:
        return False
    if not numbers_supported(claim, context):
        return False
    if loses_negation(claim, context):
        return False
    core = FRAMING.sub("", a) or a
    if a in b or core in b:
        return True
    pairs = {core[i:i+2] for i in range(len(core)-1)}
    if pairs and sum(p in b for p in pairs) / len(pairs) >= 0.65:
        return True
    # 中文精简改写（如“加个茶歇”→“是否加茶歇”、“把活动放到周六”→“活动定在周六”）允许按核心字覆盖率核对，
    # 仍要求无编造数字、无否定翻转，且核心字覆盖率足够高并至少命中 1 个连续词对。
    content_chars = [ch for ch in core if ch not in "的了呢吗吧呀啊和与及并在将把给被对个项份条"]
    if len(content_chars) >= 2:
        char_ratio = sum(ch in b for ch in content_chars) / len(content_chars)
        pair_hits = sum(p in b for p in pairs)
        if char_ratio >= 0.75 and (pair_hits >= 1 or len(content_chars) <= 3):
            return True
    return False


def conflicts_with_year(claim, context, meeting_date):
    if not meeting_date or f"{meeting_date.year}年" not in claim:
        return False
    explicit = re.findall(r"(?<!\d)(\d{4})年", context)
    return bool(explicit and str(meeting_date.year) not in explicit)


def summary_flips_negation(claim, context):
    """允许对含否定句的讨论作概括，仍拦截把明确否决的对象写成已采纳。"""
    if not loses_negation(claim, context):
        return False
    if NEGATION.search(claim):
        return True
    for clause in re.split(r"[，,。！？；;\n]", context):
        neg = NEGATION.search(clause)
        if neg:
            target = clause[neg.end():].strip()
            affirmative = re.sub(r"不(?:再|得)?|未|否决|取消", "", PREFIX.sub("", clause, count=1))
            if (target and supported(target, [claim])) or (affirmative and supported(claim, [affirmative])):
                return True
    return False


def task_clauses(content, quotes):
    """同一引文包含多项分工时，只用支持当前任务的子句核对人名和日期。"""
    selected = []
    for quote in quotes:
        quote = PREFIX.sub("", quote, count=1)
        clauses = re.split(r"[，,；;]|\band\b", quote, flags=re.I)
        relevant = [clause for clause in clauses if supported(content, [clause])]
        if relevant:
            selected.extend(relevant)
            # 单独附在任务后的日期/负责人说明属于该任务，同句的另一条任务则独立。
            for clause in relevant:
                index = clauses.index(clause)
                if index and clause.lstrip().startswith("你") and re.fullmatch(r"[\w·-]{1,12}", clauses[index-1].strip()):
                    selected.append(clauses[index-1] + "，" + clause)
                index += 1
                if index < len(clauses) and re.fullmatch(
                    r"\s*(?:(?:具体)?(?:负责人|责任人|人选)[是为：:]?[^，。；;]{1,8}|(?:具体|截止)?(?:时间|日期|期限)\s*[：:为是]?\s*(?:目前|现在|暂|暂时|还|仍)?\s*(?:待定|未定|待确认|再看|暂定|未确定)|(?:(?:具体|截止)?(?:时间|日期|期限)[：:为是]?)?\s*" + DUE_PHRASE.pattern + r")[。.!]?\s*",
                    clauses[index],
                    re.I,
                ):
                    selected.append(clauses[index])
    return selected or quotes


def owner_supported(name, quotes, speaker=None):
    if not name:
        return False
    n = re.escape(name)
    for quote in quotes:
        prefix = PREFIX.match(quote)
        body = quote[prefix.end():] if prefix else quote
        if re.search(fr"{n}\s*[,，]\s*你|{n}(?:这边|先)(?:来|出|做|负责|联系|准备|整理|跟进|确认|提交)", body):
            return True
        if re.search(fr"(?:由|交给|指派给|负责人[为是：:\s]*){n}|{n}\s*(?:来|将|会|在|于|须|需|负责|跟进|提交|整理|完成|准备|协调|对接|更新|撰写|制作|(?:will|owns?|to|must|is assigned)\b)|(?:assigned to|owner\s*[:=])\s*{n}\b", body, re.I):
            return True
        if re.search(fr"{n}\s*{DUE_PHRASE.pattern}\s*(?:负责|完成|提交|交付|整理)", body, re.I):
            return True
        if name == (prefix["speaker"] if prefix else speaker) and re.search(
            fr"我\s*(?:(?:{DUE_PHRASE.pattern})\s*)?(?:来|负责|会|将|去|跟进|提交|整理|完成|准备|协调|对接|更新|撰写|制作|核对|明天|下周|本周)|\bI(?: will|'ll| own)\b",
            body,
            re.I,
        ):
            return True
    return False


def accepts_offer(reply, offer):
    body = PREFIX.sub("", reply, count=1).strip()
    if deferred(body) or NEGATION.search(body):
        return False
    directive = re.match(r"(?:(?:可以|好的?|行|同意|那就)[，,、 ]*)?(?:那)?你(?!觉得|认为|能否|是否)"
                         r"|(?:行|好|可以)[，, ]+(?=把|.{1,12}做出来)|^把(?=.{1,12}做出来)", body)
    if not directive or re.search(r"[？?]|吗[。！]?$", body):
        return False
    task = body[directive.end():]
    if task_topic(task):
        return same_task(task, offer)
    verb = re.search(r"联系|确认|整理|跟进|提交", task)
    return not verb or verb[0] in offer


def task_topic(text):
    # 去掉分工套话后比较对象，避免仅凭“负责 / 联系 / 做出来”串到另一项任务。
    text = DUE_PHRASE.sub("", PREFIX.sub("", text, count=1))
    text = OFFER.sub("", text).replace("表单", "报名表")
    text = re.sub(r"负责|联系|确认|整理|跟进|做出来|做一下|一下|一起|这边|先出|先做|提交|一版|出来|之前|你|我|来|把|先|做|吧", "", text)
    return folded(text)[0]


def same_task(left, right):
    a, b = task_topic(left), task_topic(right)
    return bool(a and b and (a in b or b in a or any(a[i:i+2] in b for i in range(len(a)-1))))


def assigned_by_evidence(name, content, task_quotes, refs, grounder):
    """返回负责人是否有据及对应的拍板子句，并补入真实自荐原句的坐标。"""
    if not name:
        return False, None
    for reply in refs:
        index = reply["segment_index"]
        if grounder.segments[index].speaker in (None, name):
            continue
        for i in range(index - 1, max(-1, index - 7), -1):
            segment = grounder.segments.get(i)
            if not segment or not segment.speaker:
                continue
            for a, b in reversed(list(sentence_spans(segment.text))):
                offer = segment.text[a:b]
                if not OFFER.search(offer) or deferred(offer, accepted=True) or not same_task(content, offer):
                    continue
                # 同一句后半可能又指派给其他人，截止时间只能从当前分工取。
                directive = re.split(r"[，,；;](?=\s*[\u3400-\u9fff]{2,4}(?:负责|这边负责))",
                                     reply["quote"], maxsplit=1)[0]
                if not accepts_offer(directive, offer):
                    continue
                # 最近的同题自荐人若是别人，不能把“你”解释成模型给的人名。
                if segment.speaker != name:
                    break
                if not any(r["segment_index"] == i and OFFER.search(r["quote"])
                           and same_task(content, r["quote"]) for r in refs):
                    refs.append(grounder.reference(segment, a, b, "exact"))
                    refs.sort(key=lambda r: r["char_start"])
                return True, directive
            else:
                continue
            break
    for ref in refs:
        segment = grounder.segments[ref["segment_index"]]
        scoped = [q for q in task_quotes if q in ref["quote"] or q.replace("，", ",") in ref["quote"]]
        if owner_supported(name, scoped, segment.speaker):
            return True, None
    return False, None


SUMMARY_LABEL = re.compile(r"^(?P<label>(?:本次会议)?主要讨论(?:内容)?|核心结论(?:概况)?|主要待办(?:/行动项)?(?:概况)?|行动项概况|其他重要信息)[：:]\s*")
META_LINE = re.compile(r"^(?:本次|本场)?会议(?:的)?(?:主题|时间|日期|名称|标题)\s*(?:[：:]|为|是)")


def build_summary(claims, items, grounder, meeting_date, metadata):
    conclusions = [i for i in items if i["confirmation_source"] != "unconfirmed" and i["item_type"] == "conclusion"]
    actions = [i for i in items if i["confirmation_source"] != "unconfirmed" and i["item_type"] == "action_item"]
    pending = len(items) - len(conclusions) - len(actions)
    counts = {"discussion": {len(conclusions), len(actions), pending}, "conclusion": {len(conclusions)},
              "action": {len(actions)}, "other": {pending}}
    sections = {key: {} for key in counts}
    for claim in claims:
        refs = [grounder.match(q) for q in claim.evidence]
        if not refs or not all(refs):
            continue
        context = " ".join(grounder.context(r) for r in refs)
        quotes = comparable(" ".join(r["quote"] for r in refs), meeting_date)
        for line in claim.content.splitlines():
            # 模型偶尔把主题、时间和真正概括连写在同一行，保留元数据之后的概括。
            line = line.lstrip(" \t-*•")
            while META_LINE.match(line):
                parts = re.split(r"[。；;，,]", line, maxsplit=1)
                line = parts[1].lstrip() if len(parts) == 2 else ""
            label = SUMMARY_LABEL.match(line)
            section = "discussion"
            if label:
                heading = label["label"]
                section = ("conclusion" if "结论" in heading else "action" if "待办" in heading or "行动" in heading
                           else "other" if "其他" in heading else "discussion")
                line = line[label.end():].strip()
            if not line or META_LINE.match(line):
                continue
            fact = comparable(line, meeting_date)
            # 统计数只在“项”数中豁免，不能借统计数编造金额、人数或日期。
            fact = re.sub(r"(\d+)\s*项", lambda m: "项" if int(m[1]) in counts[section] else m[0], fact)
            if (not numbers_supported(fact, quotes) or conflicts_with_year(line, context, meeting_date)
                    or summary_flips_negation(line, context)
                    or (DECISION.search(line) and deferred(context) and not deferred(line))):
                continue
            if (section == "conclusion" and not conclusions) or (section == "action" and not actions):
                continue
            sections[section].setdefault(line, refs)

    def from_items(key, group):
        if not sections[key]:
            for item in group[:2]:
                sections[key].setdefault(item["content"], item["source_refs"])

    from_items("conclusion", conclusions)
    from_items("action", actions)
    if not sections["other"]:
        for item in items:
            if item["item_type"] == "question" and item["source_refs"]:
                context = " ".join(dict.fromkeys(grounder.context(r) for r in item["source_refs"]))
                if deferred(context) or item["evidence_status"] == "verified":
                    sections["other"][PREFIX.sub("", context, count=1)] = item["source_refs"]
                    break
    from_items("discussion", conclusions + actions)
    if not sections["discussion"]:
        first = next((s for s in grounder.segments.values() if not is_header(s.text)), None)
        if first:
            a, b = next(sentence_spans(first.text))
            prefix = PREFIX.match(first.text[a:b])
            if prefix and a + prefix.end() < b:
                a += prefix.end()
            b = min(b, a + 180)
            sections["discussion"][first.text[a:b]] = [grounder.reference(first, a, b, "exact")]
    lines, refs = [], []
    if metadata:
        lines.extend([f"会议主题：{metadata['title']}", f"会议时间：{metadata['meeting_date']} {metadata['meeting_hour']}"])
    for key, heading, empty in (
        ("discussion", "本次会议主要讨论", "原文仅提供会议基本信息。"),
        ("conclusion", f"核心结论（共 {len(conclusions)} 项）", "暂无已确认结论。"),
        ("action", f"行动待办（共 {len(actions)} 项，另有 {pending} 项待确认）", "暂无已确认行动项。"),
        ("other", "其他重要信息", ""),
    ):
        entries = sections[key]
        if entries or empty:
            lines.append(heading + "：" + ("；".join(s.rstrip("；。") for s in entries) + "。" if entries else empty))
            for sources in entries.values():
                refs.extend(r for r in sources if r not in refs)
    return "\n".join(lines), refs


def verify(result: Extraction, grounder, meeting_date, metadata=None):
    items = []
    for c in result.items:
        found = [grounder.match(q) for q in c.evidence]
        refs = [r for r in found if r]
        quotes = [r["quote"] for r in refs]
        kind, content = c.item_type, c.content
        owner, owner_state = c.owner, c.owner_status
        owner_ok, directive = False, None
        if kind == "action_item" and owner and owner_state == "explicit":
            owner_ok, directive = assigned_by_evidence(owner, content, task_clauses(content, quotes), refs, grounder)
            quotes = [r["quote"] for r in refs]
        context = " ".join(dict.fromkeys(grounder.context(r) for r in refs))
        grounded = bool(refs) and all(found) and supported(content, quotes, meeting_date) and not loses_negation(content, context)
        tentative = deferred(context, accepted=bool(directive))
        raw, due_state, due, display = c.due_date_raw, c.due_date_status, None, None
        if tentative and kind == "conclusion":
            # 改为问题并使用原话，防止把“已决定”的模型措辞带进待确认区。
            # 保留“今天不定”等同句限定词，不能只截提案名当作最终内容。
            kind, content = "question", context or c.content
        if kind != "action_item":
            owner, owner_state, raw, due_state = None, "unmentioned", None, "unmentioned"
        else:
            task_quotes = task_clauses(content, quotes)
            if directive:
                task_quotes.append(directive)
            if owner_state == "explicit" and (tentative or not owner_ok):
                if owner:
                    grounded = False
                owner_state = "tbd"
            elif owner and owner_state != "explicit":
                grounded = False
            if owner_state != "explicit":
                owner = None
            if due_state == "unmentioned":
                raw = None
            elif raw and not any(comparable(raw, meeting_date).casefold() in comparable(q, meeting_date).casefold()
                                 for q in task_quotes):
                grounded, raw, due_state = False, None, "tbd"
            elif due_state == "explicit":
                due, display = deadline_values(raw, meeting_date)
                if not due:
                    due_state = "tbd"
            if raw and not display:
                display = raw
        grounded = grounded and not tentative
        confidence = min(c.confidence, 75) if not grounded else min(c.confidence, 84) if c.low_confidence else c.confidence
        confirmed = grounded and kind != "question" and confidence >= 85
        hint = None
        if confidence < 85 or not grounded or any(r["match_level"] == "fuzzy" for r in refs) or (
                kind == "action_item" and "explicit" != owner_state) or (kind == "action_item" and due_state != "explicit"):
            hint = "建议优先检查"
        items.append(dict(item_type=kind, content=content, source_refs=refs, owner=owner, owner_status=owner_state,
                          due_date=due, due_date_raw=raw, due_date_status=due_state, due_time_display=display,
                          confidence=confidence, confirmation_source="ai_confirmed" if confirmed else "unconfirmed",
                          evidence_status="verified" if grounded else "needs_review", review_hint=hint))
    summary, refs = build_summary(result.summary, items, grounder, meeting_date, metadata)
    return summary, refs, items
