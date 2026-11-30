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
DEFER = re.compile(r"今天(?:先)?不定|暂(?:时)?不定|没(?:有)?定|尚未(?:决定|确定)|不确定|还未定|待定|先记着|下次再(?:说|讨论)|不拍板|搁置|暂缓|未决定|not (?:yet )?(?:decided|approved)|no decision|defer", re.I)
DECISION = re.compile(r"决定|确定|达成一致|同意|确认|通过|拍板|敲定|定为|就按|一致采用|agreed|approved|decided|confirmed", re.I)
NEGATION = re.compile(r"不(?:采用|同意|批准|允许|执行|考虑|负责|举办|开放|参加|做|要|收|用)|(?<!能)不能|(?<!愿)不愿意|(?<!方)不方便|(?<!有)没有(?:意向|时间|意愿)|不对外发布|禁止|否决|取消|不再|不得|未(?:通过|批准|同意)|\b(?:not|rejected|cancelled)\b", re.I)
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
    # “确认嘉宾是否到场”布置了核实任务，疑问针对核实对象。
    proposal_text = re.sub(r"((?:确认|核实|核对|了解|查明|询问)[^，,。；;？?]{0,16}?)是否", r"\1", text)
    return bool(DEFER.search(text) or (PROPOSAL.search(proposal_text) and not (accepted or agreement)))


def pending_question(text):
    """以候选概括表述未决事务，保留否定与“待场地确定后”等先决条件。"""
    text = " ".join(PREFIX.sub("", text[a:b], count=1) for a, b in sentence_spans(text)).strip()
    text = re.sub(r"^(?:对|嗯|好的?)[，,]\s*", "", text)
    text = re.sub(r"^(?:(?:我(?:们)?|[\u3400-\u9fff]{2,3})?(?:提议|建议)|我(?:这边)?可以(?:先|一起)?)\s*", "是否", text)
    text = re.sub(r"(?<![不未没待])(?<!没有)(?:(?:会议|大家|我们)?(?:已经?|一致|正式)?(?:决定|敲定|拍板|确定)"
                  r"|(?:会议|大家|我们|已经?|一致|正式)通过|通过(?=了|[。；，]|$))了?"
                  r"(?!性|后|前|时(?!间)|才|再)", "", text).strip(" ，,")
    if not text.strip("。！？;； "):
        return "相关事项待确认"
    if DEFER.search(text) or re.search(r"未定|待确认|是否|暂不定|再讨论|谁来|待.+后|再安排|[？?]", text):
        return text
    return text.rstrip("。；; ") + "（待确认）"


def loses_negation(claim, context):
    if not NEGATION.search(context):
        return bool(NEGATION.search(claim))
    if re.search(r"不|否|取消|未|\b(?:not|rejected|cancelled)\b", claim.replace("是否", ""), re.I):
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

    def context(self, ref, task=None):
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
                    if (re.match(r"^(?:这[项个件事]+|不过|但)?(?:今天(?:先)?不定|暂不定|先记着|下次再讨论|待定)[。！；\s]*$", qualifier)
                            or (task and blocks_action(task, qualifier))):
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

    def validate_manual(self, refs, anchor_target=None):
        checked = []
        for ref in refs:
            s = self.segments.get(ref.segment_index)
            if (ref.document_id != self.doc_id or s is None
                    or not s.char_start <= ref.char_start < ref.char_end <= s.char_end
                    or self.text[ref.char_start:ref.char_end] != ref.quote):
                raise AppError(422, 42212, "引用与该版原文或分句不一致，请重新选择")
            checked_ref = ref.model_dump()
            if anchor_target is not None and ref.anchor_texts is not None:
                checked_ref["anchor_texts"] = [t for t in ref.anchor_texts if t in anchor_target] or None
            checked.append(checked_ref)
        return checked


FRAMING = re.compile(r"^(?:是否|要不要|能否|关于|需不需要|建议|需要|大家|会议|我们)")


QUANTITIES = r"[零〇一二两三四五六七八九十百千万]+(?=[人位种元份场点名台张天项月日年]|个?选项)"


def comparable(text, meeting_date=None):
    """统一数量和星期写法；会议年份只能作为日期的年份补全。"""
    def normalize_quantity(match):
        number = chinese_number(match[0])
        return str(number) if number is not None else match[0]

    text = re.sub(QUANTITIES, normalize_quantity, text)
    text = re.sub(r"[这本]周(?=[一二三四五六日天])", "周", text)
    if meeting_date:
        text = re.sub(fr"(?<!\d){meeting_date.year}年", "", text)
    return text


def has_deadline(raw, quote, meeting_date):
    value = comparable(raw, meeting_date).casefold()
    context = comparable(quote, meeting_date).casefold()
    if DUE_PHRASE.fullmatch(value):
        # 按完整日期词核对，“下周五”不能给“周五”作证；模型可以只摘出日期。
        for match in DUE_PHRASE.finditer(context):
            phrase = match[0].removesuffix("前").removesuffix("之")
            if value == match[0] or value == phrase or (DATE_EXPR.fullmatch(value) and DATE_EXPR.match(phrase)[0] == value):
                return True
        return False
    return value in context


def numbers_supported(claim, context):
    pattern = r"\d+(?:\.\d+)?|" + QUANTITIES
    month_day = r"(\d{1,2})月(\d{1,2})[日号]"
    return (set(re.findall(pattern, claim)) <= set(re.findall(pattern, context))
            and set(re.findall(month_day, claim)) <= set(re.findall(month_day, context)))


def evidence_wording(text, meeting_date):
    # 仅归一这些询问形式，保留“不愿意”“不方便”等实际答复及数量。
    return (comparable(text, meeting_date).replace("制作", "做").replace("愿不愿意", "是否愿意")
            .replace("方不方便", "是否方便").replace("有没有", "是否有").replace("能不能", "能否"))


def supported(claim, quotes, meeting_date=None):
    """条目核对保留内容相关性、数字和否定三项保护。"""
    context = " ".join(quotes)
    if conflicts_with_year(claim, context, meeting_date):
        return False
    claim = evidence_wording(claim, meeting_date)
    context = evidence_wording(context, meeting_date)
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


TASK_SEPARATOR = re.compile(r"[，,；;]|\band\b", re.I)


def task_clauses(content, quotes):
    """同一引文包含多项分工时，只用支持当前任务的子句核对人名和日期。"""
    selected = []
    for quote in quotes:
        quote = PREFIX.sub("", quote, count=1)
        clauses = list(assignment_clauses(quote, TASK_SEPARATOR))
        # 时间开头的并列分工，以及“接下来，周五，核对名单”等话题切换，日期归后项。
        starts_with_date = DUE_PHRASE.fullmatch(clauses[0].strip())
        fronted = {i for i, part in enumerate(clauses) if DUE_PHRASE.fullmatch(part.strip()) and
                   (starts_with_date or (i and re.fullmatch(r"(?:接下来|然后|另外|下一项|再说|任务安排如下)", clauses[i-1].strip())))}
        for index, clause in enumerate(clauses):
            if not supported(content, [clause]):
                continue
            selected.append(clause)
            if index - 1 in fronted:
                selected.append(clauses[index-1])
            if index and clause.lstrip().startswith("你") and re.fullmatch(r"[\w·-]{1,12}", clauses[index-1].strip()):
                selected.append(clauses[index-1] + "，" + clause)
            following = index + 1
            if following >= len(clauses) or (following in fronted and following + 1 < len(clauses)):
                continue
            if re.fullmatch(
                r"\s*(?:(?:具体)?(?:负责人|责任人|人选)[是为：:]?[^，。；;]{1,8}|(?:具体|截止)?(?:时间|日期|期限)\s*[：:为是]?\s*(?:目前|现在|暂|暂时|还|仍)?\s*(?:待定|未定|待确认|再看|暂定|未确定)|(?:(?:具体|截止)?(?:时间|日期|期限)[：:为是]?)?\s*" + DUE_PHRASE.pattern + r")[。.!]?\s*",
                clauses[following], re.I,
            ):
                selected.append(clauses[following])
    return selected or quotes


def owner_supported(name, quotes, speaker=None):
    if not name:
        return False
    n = re.escape(name)
    if name.isascii():
        n = rf"(?<![A-Za-z'-]){n}(?![A-Za-z'-])"
    for quote in quotes:
        prefix = PREFIX.match(quote)
        body = quote[prefix.end():] if prefix else quote
        body = DENIED_ROLE.sub("", body)
        # 收件人或被询问者即使紧邻动词，也不能因此变成执行人。
        body = re.sub(rf"({RECIPIENT}\s*(?:{JOINT_PERSON}\s*{OWNER_SEPARATOR}\s*)*){n}",
                      r"\1（联系对象）", body)
        if any(name in names for _, names in joint_assignments(body)):
            return True
        if re.search(fr"{n}\s*[,，]?\s*你(?!觉得|认为|能否|是否)|{n}(?:这边|先)(?:来|出|做|负责|联系|准备|整理|跟进|确认|提交)", body):
            return True
        if re.search(fr"(?:由|交给|指派给|负责人[为是：:\s]*){n}|{n}\s*(?:来|将|会|在|于|须|需|负责|跟进|提交|整理|完成|准备|协调|对接|更新|撰写|制作|确认|联系|核对|发布|(?:will|owns?|to|must|is assigned)\b)|(?:assigned to|owner\s*[:=])\s*{n}\b", body, re.I):
            return True
        if re.search(fr"{n}\s*{DUE_PHRASE.pattern}\s*(?:负责|完成|提交|交付|整理|确认|联系|核对|发布)", body, re.I):
            return True
        if name == (prefix["speaker"] if prefix else speaker) and re.match(r"我(?:会|将)?(?:和|与|跟|同)", body) and any(joint_assignments(body)):
            return True
        if name == (prefix["speaker"] if prefix else speaker) and re.search(
            fr"我\s*(?:(?:{DUE_PHRASE.pattern})\s*)?(?:来|负责|会|将|去|跟进|提交|整理|完成|准备|协调|对接|更新|撰写|制作|核对|明天|下周|本周)|\bI(?: will|'ll| own)\b",
            body,
            re.I,
        ):
            return True
    return False


def directive_sentences(reply):
    for a, b in sentence_spans(reply):
        # 期限仍随拍板句保留；另一个指派、提醒或否决另行核对其任务对象。
        sentence = reply[a:b]
        start = 0
        for part in re.finditer(r"[，,]\s*([^，,]+)", sentence):
            clause = part[1]
            if (re.match(r"记住|注意|提醒|(?!你|我)[\u3400-\u9fff]{2,4}(?:负责|这边负责)", clause)
                    or deferred(clause, accepted=True) or NEGATION.search(clause)):
                yield sentence[start:part.start()]
                start = part.start(1)
        yield sentence[start:]


def accepts_offer(reply, offer, speaker=None):
    return any(_accepts_sentence(sentence, offer, speaker) for sentence in directive_sentences(reply))


def _accepts_sentence(sentence, offer, speaker=None):
    body = PREFIX.sub("", sentence, count=1).strip()
    if deferred(body) or NEGATION.search(body):
        return False
    # 指名拍板只能承接该发言人的自荐，防止把另一人的“你”配给当前候选人。
    if not speaker and (prefix := PREFIX.match(offer)):
        speaker = prefix["speaker"]
    address = rf"(?:{re.escape(speaker)}\s*[,，]?\s*)?" if speaker else ""
    directive = re.match(rf"(?:(?:没问题|可以|好的?|行|同意|那就)[，,、 ]*)?(?:那)?{address}你(?!觉得|认为|能否|是否)"
                         r"|(?:行|好|可以)[，, ]+(?=把|.{1,12}做出来)|^把(?=.{1,12}做出来)", body)
    if not directive or re.search(r"[？?]|吗[。！]?$", body):
        return False
    task = re.split(r"[，,]", body[directive.end():], maxsplit=1)[0]
    # “先出个初稿”可承接刚提出的海报等制稿任务；有明确对象时仍按对象匹配。
    if re.fullmatch(r"(?:先)?出(?:个|一[个版份])?初稿[吧。！]?", task):
        return bool(re.search(r"初稿|海报|文案|方案|草稿", offer))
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


def blocks_action(task, sentence):
    """区分撤销当前任务和另一动作的警告，如制作海报与禁止发布海报。"""
    body = PREFIX.sub("", sentence, count=1)
    topic = re.match(r"(?:至于|关于)([^，,]+)[，,]", body)
    if topic and not same_task(task, topic[1]):
        return False
    for clause in re.split(r"[，,]", body):
        if not (deferred(clause, accepted=True) or NEGATION.search(clause) and not NEGATION.search(task)):
            continue
        if re.fullmatch(r"(?:不过|但是|但|那)?(?:这(?:项任务|件事|个任务|个|项))?(?:先|暂时|已被|已经|被)?"
                        r"(?:" + DEFER.pattern + r"|否决|取消|不要做|不用做|不做)[了。！； ]*", clause.strip(), re.I):
            return True
        affirmative = re.sub(r"不要|不用|不得|不能|不再|不|未|禁止|否决|取消", "", DEFER.sub("", clause))
        target = affirmative.strip(" ，。；！")
        if supported(task, [affirmative]) or (target and supported(target, [task])):
            return True
    return False


def offered_task(sentence):
    """只取自荐主句；转折后撤销本任务仍有效，其他前置条件独立核对。"""
    main, *tail = re.split(r"[，,]?\s*(?:但是|不过|只是|但)", sentence, maxsplit=1)
    if OFFER.search(main) and not deferred(main, accepted=True) and not any(blocks_action(main, t) for t in tail):
        return main
    return None


def task_delivery(task, sentence):
    """只采纳本任务或省略对象的交付期限，不借用另一项任务的日期。"""
    body = PREFIX.sub("", sentence, count=1)
    when = DUE_PHRASE.match(body)
    if not when:
        return False
    delivery = re.split(r"[，,。；;]", body[when.end():].strip(), maxsplit=1)[0]
    return bool(re.fullmatch(r"(?:发(?:到|给)?群里|给结果|交付|提交|完成|做出来)", delivery)
                or (re.search(r"交付|提交|完成|做出来|发群里", delivery) and same_task(task, delivery)))


def cite_adjacent_delivery(refs, grounder, task, owner, directive, deadline):
    """模型只引首句时，补入紧接该拍板或自荐、且确实写明所报期限的交付原句。"""
    if not deadline or any(deadline in r["quote"] for r in refs):
        return
    for ref in refs:
        segment = grounder.segments[ref["segment_index"]]
        spans = list(sentence_spans(segment.text))
        for (a, b), (x, y) in zip(spans, spans[1:]):
            sentence = segment.text[a:b]
            if segment.char_start + b <= ref["char_start"] or segment.char_start + a >= ref["char_end"]:
                continue
            offer = offered_task(sentence) if segment.speaker == owner else None
            if not (directive in sentence or (offer and same_task(task, offer))):
                continue
            delivery = segment.text[x:y]
            if deadline in delivery and task_delivery(task, delivery):
                refs.append(grounder.reference(segment, x, y, "exact"))
                refs.sort(key=lambda r: r["char_start"])
                return


def action_sentences(task, quotes, directive, other_people=()):
    """跨句引文只取当前任务、其拍板和相关否决；单句仍保留原有完整上下文。"""
    selected = []
    for quote in quotes:
        sentences = []
        for sentence in directive_sentences(quote):
            # “到时……”承接前句单独给出的时间和地点，只在同一条引文内承接。
            if sentences and re.match(r"^(?:到时|届时)", sentence):
                previous = PREFIX.sub("", sentences[-1], count=1).strip()
                if re.fullmatch(DUE_PHRASE.pattern + r"(?:[，,]\s*(?:还是|仍在|在)?(?:这里|那里|原地[点址]?))?[。.! ]*", previous, re.I):
                    sentences[-1] += sentence
                    continue
            sentences.append(sentence)
        relevant = []
        for index, sentence in enumerate(sentences):
            # 同一引文内紧接拍板的任务要求可以共同支撑概括，另起的分工和警告仍独立核对。
            follows = directive and index and directive in sentences[index - 1]
            if follows and any(owner_supported(n, [sentence]) for n in other_people if n in sentence):
                continue
            previous_offer = index and offered_task(sentences[index - 1])
            delivery = (directive and (follows or (previous_offer and same_task(task, previous_offer)))
                        and task_delivery(task, sentence))
            supplement = (follows and same_task(task, sentence) and not deferred(sentence, accepted=True)
                          and not NEGATION.search(sentence) and not NAMED_ASSIGNMENT.search(sentence))
            limit = NEGATION.search(sentence) and any(
                NEGATION.search(part) and same_task(part, sentence) for part in re.split(r"[，,；;]", task))
            if ((directive and directive in sentence) or delivery or supplement or limit or supported(task, [sentence])
                    or (OFFER.search(sentence) and same_task(task, sentence)) or blocks_action(task, sentence)):
                relevant.append(sentence)
        selected.extend(relevant or sentences)
    return selected


# 只从明确写出指派关系的正文取候选人；最终负责人仍须有原文证据。
NAME = r"(?:[\u3400-\u9fff]{2,4}?|[A-Z][\w-]*(?: [A-Z][a-z]+)?)"
NAMED_ASSIGNMENT = re.compile(
    rf"(?:由|交给|指派给)\s*(?P<assignee>{NAME})\s*(?:来负责|负责|"
    r"(?=来|先|出|做|在|于|联系|确认|整理|完成|跟进|制作|准备|提交|设计|绘制|撰写|协调|对接|更新|安排|核对|[。，；]|$))"
    rf"|(?:^|(?<=[，,：:；;。\s]))(?P<name>{NAME})\s*(?:来负责|负责)")


OWNER_SEPARATOR = r"(?:[、,，/]|和|与|及|跟|\band\b)"
JOINT_PERSON = r"(?:(?:(?![和与及跟])[\u3400-\u9fff]){2,4}?|[A-Z][A-Za-z'-]*(?: [A-Z][a-z'-]+)?)"
JOINT_VERB = r"负责|跟进|测试?|核对|完成|准备|整理|处理|对接|确认|提交|制作|维护|检查|校验|编写|更新"
JOINT_MODE = r"(?:一起|共同|一块|协同|配合|合作|分别)"
RECIPIENT = r"(?:通知|告知|询问|征询|发给|抄送|转告|联系)"
ASSIGN_TO = r"(?:由|请|交给|指派给|让)"
JOINT_LIST = re.compile(
    rf"(?:^|(?<=[，,。；;：:\s])|(?={ASSIGN_TO}))(?:(?:先|再|改)?{ASSIGN_TO})?\s*"
    rf"(?P<names>{JOINT_PERSON}(?:\s*{OWNER_SEPARATOR}\s*{JOINT_PERSON})+)\s*"
    rf"(?:(?:{JOINT_MODE}|来)?(?={JOINT_VERB})|(?i:will|to|own|must)\b)")
JOINT_PARTNER = re.compile(
    rf"(?:并)?(?:和|与|跟|同|拉上|叫上|联合)\s*(?P<names>{JOINT_PERSON}(?:、{JOINT_PERSON})*)\s*"
    rf"(?:{JOINT_MODE}|(?={JOINT_VERB}))")
DENIED_ROLE = re.compile(
    rf"(?:不要|不必|不用|无需|不能|不得|不再|别|不(?=由))(?:再)?(?:叫上|拉上|安排|请|让|与|和|跟|由)\s*"
    rf"(?P<names>{JOINT_PERSON}(?:\s*{OWNER_SEPARATOR}\s*{JOINT_PERSON})*)"
    rf"(?=(?:来|{JOINT_MODE})?(?:{JOINT_VERB}|[，,。；;！]|$))[^，,。；;！但]*")
EN_NAME = r"[A-Z][A-Za-z'-]*(?: [A-Z][a-z'-]+)?"
EN_PARTNER = re.compile(rf"\b(?i:with)\s+(?P<names>{EN_NAME}(?:\s+(?i:and)\s+{EN_NAME})*)\b")


def split_owners(text):
    """公开字段仍为字符串，核对时按首次出现的顺序逐人处理。"""
    return list(dict.fromkeys(n.strip() for n in re.split(OWNER_SEPARATOR, text or "", flags=re.I) if n.strip()))


def joint_assignments(text):
    """只取协作句式中的执行人，普通并列宾语、收件人和否定指派不参与认领。"""
    matches = sorted((m for pattern in (JOINT_LIST, JOINT_PARTNER, EN_PARTNER) for m in pattern.finditer(text)),
                     key=lambda m: (m.start(), -m.end()))
    end = 0
    for m in matches:
        if m.start() < end:
            continue
        lead = re.split(r"[，,。；;.!?]", text[:m.start()])[-1]
        if re.search(r"不要|不用|不再|不必|无需|不能|不得|\b(?:not|never)\b", lead, re.I):
            continue
        if m.re is JOINT_PARTNER and re.search(RECIPIENT + JOINT_PERSON + r"$", lead):
            continue
        if m.re is EN_PARTNER and re.search(r"\b(?:shar(?:e|ing)|send|provide|inform|notify)\b", lead, re.I):
            continue
        names = split_owners(m["names"])
        if any(n.startswith(("你", "我", "由", "请")) or re.match(rf"(?:{JOINT_VERB}|{RECIPIENT})", n)
               or n in ("大家", "嘉宾", "客户", "团队", "现场", "设备", "负责人") for n in names):
            continue
        end = m.end()
        yield m, names


def assignment_clauses(text, separator):
    """分隔独立任务时保留联名主语中的顿号、逗号和 and。"""
    spans = [m.span("names") for m, _ in joint_assignments(text)]
    start = 0
    for match in separator.finditer(text):
        if not any(a <= match.start() < b for a, b in spans):
            yield text[start:match.start()]
            start = match.end()
    yield text[start:]


def joint_task(text):
    """提取共同执行人，去除协作称谓后用剩余的动作和对象核对内容。"""
    parts, people, end = [], [], 0
    for match, names in joint_assignments(text):
        parts.append(text[end:match.start()])
        people.extend(names)
        end = match.end()
    return "".join(parts) + text[end:], list(dict.fromkeys(people))


def assignment_evidence(task, main_task, quotes, meeting_date):
    """在现有任务范围内保留协作原句，并排除同一引文中另一组人的独立分工。"""
    scoped = list(task_clauses(task, quotes))
    if main_task != task:
        scoped.extend(q for q in task_clauses(main_task, quotes) if supported(main_task, [q], meeting_date))
    coworkers, unrelated = [], set()
    for quote in quotes:
        for clause in assignment_clauses(PREFIX.sub("", quote, count=1), TASK_SEPARATOR):
            work, names = joint_task(clause)
            if not names:
                continue
            if supported(work, [task], meeting_date) or supported(task, [work], meeting_date):
                scoped.append(clause)
                coworkers.extend(names)
            else:
                unrelated.add(clause)
    if unrelated:
        filtered = []
        for quote in scoped:
            if any(part in quote for part in unrelated):
                filtered.extend(part for part in assignment_clauses(quote, TASK_SEPARATOR)
                                if PREFIX.sub("", part, count=1) not in unrelated)
            else:
                filtered.append(quote)
        scoped = filtered
    return list(dict.fromkeys(scoped)), list(dict.fromkeys(coworkers))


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
                main = offered_task(offer)
                if not main or not same_task(content, main):
                    continue
                directive = next((line for line in directive_sentences(reply["quote"])
                                  if _accepts_sentence(line, offer, segment.speaker)), None)
                if directive is None:
                    continue
                # 最近的同题自荐人若是别人，不能把“你”解释成模型给的人名。
                if segment.speaker != name:
                    break
                if not any(r["segment_index"] == i and OFFER.search(r["quote"])
                           and same_task(content, r["quote"]) for r in refs):
                    refs.append(grounder.reference(segment, a, a + len(main), "exact"))
                    refs.sort(key=lambda r: r["char_start"])
                return True, directive
            else:
                continue
            break
    # 模型有时只引自荐和稍后的细节。从确实引用的自荐向后找拍板，遇到否决或竞争认领即停止。
    for ref in refs:
        index = ref["segment_index"]
        if grounder.segments[index].speaker != name:
            continue
        offers = (offered_task(ref["quote"][a:b]) for a, b in sentence_spans(ref["quote"]))
        offer = next((o for o in offers if o and same_task(content, o)), None)
        if not offer:
            continue
        allow_assent = True
        for j in range(index + 1, index + 4):
            reply = grounder.segments.get(j)
            if reply is None:
                break
            if not reply.speaker or reply.speaker == name:
                allow_assent = False
                continue
            lines = list(sentence_spans(reply.text))
            if any(blocks_action(content, reply.text[x:y]) for x, y in lines):
                return False, None
            for x, y in lines:
                sentence = reply.text[x:y]
                directives = list(directive_sentences(sentence))
                directive = next((d for d in directives if _accepts_sentence(d, offer, name)), None)
                if not directive and allow_assent:
                    # 短答须看整句，不能把“可以，王悦负责报名表”截为对赵宁的“可以”。
                    body = PREFIX.sub("", sentence, count=1).rstrip("。！.")
                    assent = re.fullmatch(r"(?:可以|好的?|行|没问题|同意)(?:[，,]\s*(.+))?", body)
                    if assent:
                        detail = assent[1]
                        assigned = NAMED_ASSIGNMENT.search(detail) if detail else None
                        if assigned and (assigned["name"] or assigned["assignee"]) != name:
                            return False, None
                        if not detail or (same_task(detail, offer) and not re.search(r"你|我|[？?]", detail)):
                            directive = directives[0]
                if directive:
                    start, end = reply.char_start + x, reply.char_start + y
                    if not any(r["segment_index"] == j and r["char_start"] <= start and end <= r["char_end"] for r in refs):
                        refs.append(grounder.reference(reply, x, y, "exact"))
                        refs.sort(key=lambda r: r["char_start"])
                    return True, directive
                # 换话题或重新指派后，后面的单独“可以”不能再归给前一项自荐。
                if PROPOSAL.search(sentence) or NAMED_ASSIGNMENT.search(sentence) or re.search(r"[？?]|你(?:先|来|负责)", sentence):
                    allow_assent = False
            if OFFER.search(reply.text):
                break
    for ref in refs:
        segment = grounder.segments[ref["segment_index"]]
        scoped = [q for q in task_quotes if q in ref["quote"] or q.replace("，", ",") in ref["quote"]]
        if owner_supported(name, scoped, segment.speaker):
            return True, None
    return False, None


SUMMARY_LABEL = re.compile(r"^(?P<label>(?:本次会议)?主要讨论(?:内容)?|核心结论(?:概况)?|主要待办(?:/行动项)?(?:概况)?|行动待办(?:概况)?|行动项概况|其他重要信息)[：:]\s*")
META_LINE = re.compile(r"^(?:本次|本场)?会议(?:的)?(?:主题|时间|日期|名称|标题)\s*(?:[：:]|为|是)")


IMPORTANT = re.compile(r"未决|待(?:定|议|确认|讨论)|尚未|还没|未定|没确定|有分歧|风险|限制|受限|前提|条件|"
                       r"只能|仅限|上限|不得|禁止|不要|不能|必须|取决于|如果|若|除非|之前|难以|不足|可能|[？?]", re.I)


def merge_refs(refs, grounder=None, *, summary=None):
    """在同一组出处内合并区间；只有绑定原文可用时才能补齐区间间隙。"""
    merged = {}
    for ref in refs:
        values = ref.get("anchor_texts")
        values = values if isinstance(values, list) else []
        anchors = [a.strip() for a in values if isinstance(a, str) and a.strip() and (summary is None or a.strip() in summary)]
        if summary is not None and ref.get("anchor_texts") and not anchors:
            continue
        location = (ref["document_id"], ref["segment_index"])
        can_merge = grounder is not None and ref["document_id"] == grounder.doc_id
        if not can_merge:
            location += (ref["char_start"], ref["char_end"])
        entry = merged.setdefault(location, {**ref, "anchor_texts": None})
        # 合并区间后保留较弱的匹配等级，避免掩盖局部模糊匹配。
        levels = ("exact", "manual", "normalized", "fuzzy")
        entry["match_level"] = max(entry["match_level"], ref["match_level"], key=levels.index)
        if can_merge:
            entry["char_start"] = min(entry["char_start"], ref["char_start"])
            entry["char_end"] = max(entry["char_end"], ref["char_end"])
            entry["quote"] = grounder.text[entry["char_start"]:entry["char_end"]]
        if anchors:
            entry["anchor_texts"] = list(dict.fromkeys((entry["anchor_texts"] or []) + anchors))
    return list(merged.values())


def merge_summary_refs(refs, summary, grounder=None):
    return merge_refs(refs, grounder, summary=summary)


def same_summary(left, right, owners):
    a, b = (folded(comparable(s))[0] for s in (left, right))
    left_names, right_names = ({n for n in owners if n in text} for text in (left, right))
    if left_names and right_names and left_names != right_names:
        return False
    if a == b:
        return True
    dates_a, dates_b = (set(DATE_EXPR.findall(t.replace("本周", "周"))) for t in (a, b))
    if dates_a and dates_b and dates_a != dates_b:
        return False
    if bool(NEGATION.search(a)) != bool(NEGATION.search(b)) or re.findall(r"\d+", a) != re.findall(r"\d+", b):
        return False
    shorter, longer = sorted((len(a), len(b)))
    return (shorter >= 4 and (a in b or b in a) and shorter >= .65 * longer
            or SequenceMatcher(None, a, b).ratio() >= .87)


ACTION_START = re.compile(r"^(?:负责|联系|确认|修改|准备|制作|整理|测试?|提交|跟进|安排|核对|对接|发送|发|落实|出|做|"
                          r"编写|汇总|检查|记录|收集|更新|完成|交付|设计|审核|统计|\b(?:will|must|prepare|test|submit)\b)", re.I)


def action_subject(text, item, people=()):
    names = split_owners(item["owner"])
    if not names or item["owner_status"] != "explicit" or all(n in text for n in names):
        return text
    other_people = set(people) - set(names)
    if any(text.startswith(p) for p in other_people):
        return text
    for wording in (text, item["content"]):
        if all(n in wording for n in names):
            return wording
        body = re.sub(r"^(?:由我|我(?:这边)?(?:可以)?|(?:那)?你)", "", wording).strip()
        if not any(n in body for n in people) and (ACTION_START.match(body) or DATE_EXPR.match(body)):
            return item["owner"] + (" " if body.isascii() else "") + body
    # 名词性概括保留其语序；已核实正文也无动词开头时单列负责人。
    return item["content"].rstrip("。；;") + f"（负责人：{item['owner']}）"


def summary_clauses(line, section, people, verified_statements):
    """逗号默认连接同一陈述，仅在另一独立分工、未决议题或条件限制开始时另行归栏。"""
    for a, b in sentence_spans(line):
        sentence = line[a:b].strip(" 。；;")
        if section == "discussion" or sentence in verified_statements:
            if sentence:
                yield sentence
            continue
        start = 0
        joint_names = [m.span("names") for m, _ in joint_assignments(sentence)]
        for boundary in re.finditer(r"[，,]|并且|且", sentence):
            if any(a <= boundary.start() < b for a, b in joint_names):
                continue
            tail = sentence[boundary.end():].lstrip()
            head = re.split(r"[，,且]", tail, maxsplit=1)[0]
            new_task = NAMED_ASSIGNMENT.match(head) or any(head.startswith(n) and owner_supported(n, [head]) for n in people)
            new_question = re.match(r"^(?:至于|关于)?[^，,。；;]{2,20}?(?:暂不定|待定|下次再讨论)$", head)
            condition = re.search(r".+(?:未定|没确定|未确定|确认)(?:之?前).*(?:不得|禁止|不要|不能)", head)
            if (new_task and not re.search(r"负责(?:过)?的", head)) or new_question or condition:
                if sentence[start:boundary.start()].strip():
                    yield sentence[start:boundary.start()].strip()
                start = boundary.end()
        if sentence[start:].strip():
            yield sentence[start:].strip()


def summary_action(clause, actions, people, meeting_date):
    """先验证任务与人名。多项仍无法区分时，交由已核实条目补齐概括。"""
    mentioned = {p for p in people if p in clause}
    strong, related = [], []
    for index, item in enumerate(actions):
        names = split_owners(item["owner"])
        if mentioned and (mentioned.isdisjoint(names) or any(clause.startswith(p) for p in mentioned.difference(names))):
            continue
        # 同名负责人本身不是两项任务相同的依据。
        left, right = clause, item["content"]
        for name in names:
            left, right = left.replace(name, ""), right.replace(name, "")
        if supported(left, [right], meeting_date):
            strong.append(index)
        elif same_task(left, right):
            related.append(index)
    matches = strong or related
    return matches[0] if len(matches) == 1 else None


OPENING = re.compile(r"过一下|同步|汇报|进展|安排|核对|讨论|商量|议程|回顾|围绕|主要|今天|复盘|盘点|review|agenda", re.I)
VAGUE_OVERVIEW = re.compile(r"^(?:本次会议|会议|大家|今天|我们|先|主要|一起|讨论|同步|过一下|核对|了|一下|相关|有关|事项|工作|的|情况|进展|安排|内容|议题|[，,。 ])+$")


def discussion_fallback(grounder, items, used, owners):
    """优先采用有主题的开场；无议程句时从已核实条目的对象归纳议题。"""
    first = None
    examined = 0
    for segment in grounder.segments.values():
        if is_header(segment.text):
            continue
        for a, b in sentence_spans(segment.text):
            sentence = segment.text[a:b]
            if prefix := PREFIX.match(sentence):
                a += prefix.end()
            b = min(b, a + 180)
            text = grounder.text[segment.char_start+a:segment.char_start+b].strip(" 。；;")
            if not text or re.fullmatch(r"各位好|大家好|好的?|收到|明白|谢谢(?:大家)?", text):
                continue
            refs = [grounder.reference(segment, a, b, "exact")]
            first = first or (text, refs)
            if (OPENING.search(text) and not VAGUE_OVERVIEW.fullmatch(text)
                    and not any(same_summary(text, other, owners) for other in used)):
                return text, refs
            examined += 1
            if examined >= 8:
                break
        if examined >= 8:
            break
    topics = {}
    for item in items:
        if not item["source_refs"]:
            continue
        text = item["content"]
        if item.get("evidence_status") == "needs_review" and (
            item["item_type"] != "question" or not supported(text, [r["quote"] for r in item["source_refs"]])
        ):
            continue
        for name in split_owners(item["owner"]):
            text = text.removeprefix(name)
        text = re.sub(r"^(?:本次|会议|大家|已经|决定|由我|我|负责|不做|不再|优先|是否)+", "", text)
        text = DUE_PHRASE.sub("", text).strip(" ，,。；;")
        text = ACTION_START.sub("", text).strip()
        topic = re.split(r"[，,。；;]|改为|调整为|定为|采用|不得|仅供|仅限|暂不|尚未|是否|待定|封顶|上限", text, maxsplit=1)[0].strip()
        if 2 <= len(topic) <= 24:
            topics.setdefault(topic, []).extend(item["source_refs"])
        if len(topics) == 3:
            break
    if topics:
        return "会议围绕" + "、".join(topics) + "展开", [r for refs in topics.values() for r in refs]
    return first


def render_summary(sections, conclusions, actions, pending, intro, grounder, people=()):
    """优先保留具体的分工和结论，再去除其他栏目中重复出现的子句。"""
    used = []
    owners = {n for i in actions for n in split_owners(i["owner"])}
    people = set(people) | owners | {s.speaker for s in grounder.segments.values() if s.speaker}
    for key, group in (("action", actions), ("conclusion", conclusions), ("other", []), ("discussion", [])):
        entries = {}

        def collect(text, sources):
            text = text.strip().rstrip("。；;")
            if text and not any(same_summary(text, other, owners) for other in used):
                duplicate = next((s for s in entries if same_summary(s, text, owners)), text)
                entries.setdefault(duplicate, []).extend(sources)

        for text, sources in sections[key].items():
            if group and len(entries) == 4 and text not in entries:
                break
            collect(text, sources)
        # 补齐尚未涵盖的条目。仅当同一出处唯一对应某条时，才以出处识别自由改写。
        covered = set()
        for text, sources in entries.items():
            if key == "action":
                index = summary_action(text, group, people, None)
                if index is not None:
                    covered.add(index)
                    continue
            cited = [i for i, item in enumerate(group) if any(
                r["document_id"] == q["document_id"] and r["segment_index"] == q["segment_index"]
                and r["char_start"] < q["char_end"] and q["char_start"] < r["char_end"]
                for r in sources for q in item["source_refs"])]
            matches = [i for i in cited if supported(group[i]["content"], [text]) or same_summary(text, group[i]["content"], owners)]
            covered.update(matches or (cited if len(cited) == 1 else []))
        for i, item in enumerate(group):
            if len(entries) >= 4:
                break
            if i not in covered:
                text = action_subject(item["content"], item, people) if key == "action" else item["content"]
                collect(text, item["source_refs"])
        if key == "discussion" and not entries:
            fallback = discussion_fallback(grounder, [*conclusions, *actions, *pending], used, owners)
            if fallback:
                collect(*fallback)
        sections[key] = entries
        used.extend(entries)

    lines, refs = list(intro), []
    for key, heading, empty in (
        ("discussion", "本次会议主要讨论", "原文仅提供会议基本信息。"),
        ("conclusion", f"核心结论（共 {len(conclusions)} 项）", "详见结论列表。" if conclusions else "暂无已确认结论。"),
        ("action", f"行动待办（共 {len(actions)} 项，另有 {len(pending)} 项待确认）", "暂无已确认行动项。"),
        ("other", "其他重要信息", ""),
    ):
        entries = sections[key]
        if entries or empty:
            lines.append(heading + "：" + ("；".join(entries) + "。" if entries else empty))
            for anchor, sources in entries.items():
                refs.extend({**r, "anchor_texts": [anchor]} for r in sources)
    summary = "\n".join(lines)
    return summary, merge_summary_refs(refs, summary, grounder)


def build_summary(claims, items, grounder, meeting_date, metadata, people=()):
    conclusions = [i for i in items if i["confirmation_source"] != "unconfirmed" and i["item_type"] == "conclusion"]
    actions = [i for i in items if i["confirmation_source"] != "unconfirmed" and i["item_type"] == "action_item"]
    pending = [i for i in items if i["confirmation_source"] == "unconfirmed"]
    counts = {"discussion": {len(conclusions), len(actions), len(pending)}, "conclusion": {len(conclusions)},
              "action": {len(actions)}, "other": {len(pending)}}
    sections = {key: {} for key in counts}
    action_entries = {}
    verified_statements = {i["content"].strip(" 。；;") for i in (*conclusions, *actions)}
    people = set(people) | {n for i in actions for n in split_owners(i["owner"])}
    people.update(s.speaker for s in grounder.segments.values() if s.speaker)
    people.update((metadata or {}).get("participants", []))
    for claim in claims:
        refs = [r for q in claim.evidence if (r := grounder.match(q))]
        if not refs:
            continue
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
            for clause in summary_clauses(line, section, people, verified_statements):
                if section == "discussion" and VAGUE_OVERVIEW.fullmatch(clause) and (conclusions or actions or pending):
                    continue
                # 引文缺失时，剩余证据须支撑全部分句，不能借残存的一段带过无据的内容。
                if len(refs) < len(claim.evidence) and not all(supported(part, [r["quote"] for r in refs], meeting_date)
                                                               for part in re.split(r"[，,]", clause) if part):
                    continue
                target = section
                parts = re.split(r"[，,]", clause) if section == "discussion" else [clause]
                sources = [r for r in refs if any(supported(part, [r["quote"]], meeting_date) for part in parts if part)]
                index = None
                if section in ("conclusion", "action"):
                    decision = next((i for i in conclusions if supported(clause, [i["content"]], meeting_date)), None)
                    named_task = NAMED_ASSIGNMENT.search(clause) or any(
                        owner_supported(n, [clause]) for n in people if n in clause)
                    index = summary_action(clause, actions, people, meeting_date)
                    fragment = re.match(r"^(?:暂(?:时)?不|不再|不得|禁止|只能|仅限|改为|调整为|封顶)", clause)
                    if decision and (section == "conclusion" or index is None):
                        if fragment:
                            clause = decision["content"].strip(" 。；;")
                        target, sources, index = "conclusion", decision["source_refs"], None
                    elif index is not None:
                        target, sources = "action", actions[index]["source_refs"]
                    elif deferred(clause, accepted=True) or (not named_task and IMPORTANT.search(clause)):
                        target = "other"
                    elif section == "action" or named_task or fragment:
                        continue
                if target == "conclusion" and not conclusions:
                    continue
                if target == "other":
                    # 已拍板的限制由结论栏统一呈现，保留另有依据的未决条件。
                    if any(clause.strip("。；") in i["content"] for i in conclusions):
                        continue
                    if not (deferred(clause) or IMPORTANT.search(clause)):
                        continue
                    # 未决或限制的概括必须能回到包含相应限定的原话。
                    qualified = [r for r in refs if deferred(r["quote"]) or IMPORTANT.search(r["quote"])]
                    sources = [r for r in sources if r in qualified] or [
                        r for r in qualified if same_task(clause, r["quote"])]
                    if not sources:
                        continue
                sources = sources or refs
                context = " ".join(grounder.context(r) for r in sources)
                quotes = comparable(" ".join(r["quote"] for r in sources), meeting_date)
                # 每条子句独立检查，防止一项暂缓或另一段数字影响整行。
                fact = re.sub(r"(\d+)\s*项", lambda m: "项" if int(m[1]) in counts[target] else m[0],
                              comparable(clause, meeting_date))
                if (not numbers_supported(fact, quotes) or conflicts_with_year(clause, context, meeting_date)
                        or summary_flips_negation(clause, context)
                        or (DECISION.search(clause) and deferred(context, accepted=target == "action") and not deferred(clause))):
                    continue
                if index is not None:
                    # 一项分工只占一个摘要子句，优先采用模型写在待办栏里的概括。
                    if index not in action_entries or section == "action":
                        action_entries[index] = (action_subject(clause, actions[index], people), sources)
                else:
                    sections[target].setdefault(clause, []).extend(sources)
    for clause, sources in action_entries.values():
        sections["action"].setdefault(clause, []).extend(sources)
    if not sections["other"]:
        for item in items:
            if item["item_type"] == "question" and item["source_refs"]:
                for r in item["source_refs"]:
                    context = grounder.context(r)
                    for a, b in sentence_spans(context):
                        sentence = PREFIX.sub("", context[a:b], count=1)
                        if deferred(sentence) or IMPORTANT.search(sentence):
                            sections["other"][sentence] = [r]
                            break
                    if sections["other"]:
                        break
                if sections["other"]:
                    break
    intro = [] if not metadata else [
        f"会议主题：{metadata['title']}", f"会议时间：{metadata['meeting_date']} {metadata['meeting_hour']}"]
    return render_summary(sections, conclusions, actions, pending, intro, grounder, people)


def verify(result: Extraction, grounder, meeting_date, metadata=None):
    items = []
    people = {s.speaker for s in grounder.segments.values() if s.speaker}
    people.update(n for c in result.items for n in split_owners(c.owner))
    people.update((metadata or {}).get("participants", []))
    people.update(n for n in result.participants if n in grounder.text)
    for c in result.items:
        found = [grounder.match(q) for q in c.evidence]
        refs = [r for r in found if r]
        quotes = [r["quote"] for r in refs]
        kind, content = c.item_type, c.content
        owner, owner_state = c.owner, c.owner_status
        directive = None
        task = content
        verified_owners = []
        if kind == "action_item":
            task, partners = joint_task(content)
            assignment = NAMED_ASSIGNMENT.search(task)
            written = []
            if assignment:
                name = (assignment["name"] or assignment["assignee"]).strip().removesuffix("这边")
                if name not in ("负责人", "大家", "人员", "谁来") and not name.startswith(("你", "我")):
                    written.append(name)
                    task = (task[:assignment.start()] + task[assignment.end():]).strip(" ，,。；;") or content
            stated = split_owners(owner)
            written.extend(partners)
            candidates = list(dict.fromkeys((stated if owner_state == "explicit" else []) + written))
            # 分工正文开头可直接写姓名；其余提及对象的人名仍是任务内容的一部分。
            for name in candidates:
                task = task.removeprefix(name).lstrip(" ，,") or task
            main_task = re.split(r"[，,；;。]", task, maxsplit=1)[0] or task
            quotes = action_sentences(task, quotes, None)
            scoped, coworkers = assignment_evidence(task, main_task, quotes, meeting_date)
            candidates.extend(n for n in coworkers if n not in candidates)
            # 狭窄引文可能从“别叫上某人”的人名处开始，须在原句中检查否定。
            excluded = {n for r in refs for m in DENIED_ROLE.finditer(grounder.context(r))
                        for n in split_owners(m["names"])}
            for name in candidates:
                if name in excluded:
                    continue
                ok, approval = assigned_by_evidence(name, main_task, scoped, refs, grounder)
                if ok:
                    verified_owners.append(name)
                    if approval:
                        directive = directive or approval
                        cite_adjacent_delivery(refs, grounder, main_task, name, approval, c.due_date_raw)
            if candidates:
                quotes = action_sentences(task, [r["quote"] for r in refs], directive, people - set(verified_owners))
        contexts = [grounder.context(r, task if kind == "action_item" else None) for r in refs]
        veto = False
        if kind == "action_item":
            contexts = action_sentences(task, contexts, directive, people - set(verified_owners))
            # 只排除协作者时不撤销其他人的分工；正文的否定词仍与完整原句核对。
            veto = any(blocks_action(main_task if directive else task,
                                     DENIED_ROLE.sub("", s) if verified_owners else s) for s in contexts)
        context = " ".join(dict.fromkeys(contexts))
        grounded = bool(refs) and all(found) and supported(task, quotes, meeting_date) and not loses_negation(task, context)
        tentative = veto or (not directive and deferred(context))
        raw, due_state, due, display = c.due_date_raw, c.due_date_status, None, None
        if tentative and kind == "conclusion":
            kind = "question"
        if kind == "question":
            content = pending_question(content)
        if kind != "action_item":
            owner, owner_state, raw, due_state = None, "unmentioned", None, "unmentioned"
        else:
            task_quotes = task_clauses(task, quotes)
            if directive:
                deliveries = [q for q in quotes if task_delivery(main_task, q)]
                task_quotes = task_quotes + [directive] + deliveries
            if tentative:
                verified_owners = []
            elif not grounded:
                # 仅从正文推断的人名还需要整项任务的内容支持。
                verified_owners = [n for n in verified_owners if owner_state == "explicit" and n in stated]
            if (set(candidates) | set(stated)) - set(verified_owners):
                grounded = False
            owner = "、".join(verified_owners) or None
            # 模型字段和数据库都限 255 个字符。补全后超限时交由人工核对，避免截断姓名。
            if owner and len(owner) > 255:
                owner, grounded = None, False
            if owner:
                owner_state = "explicit"
            elif candidates or owner_state == "explicit":
                owner_state = "tbd"
            if due_state == "unmentioned":
                raw = None
            elif raw and not any(has_deadline(raw, q, meeting_date) for q in task_quotes):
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
    summary, refs = build_summary(result.summary, items, grounder, meeting_date, metadata, people)
    # 出处用于展示的包围区间可能覆盖额外文字；条目与摘要均先用原始引文完成核对。
    for item in items:
        item["source_refs"] = merge_refs(item["source_refs"], grounder)
    return summary, refs, items
