"""严格核对证据和责任归属。任何持久化引文都是目标版本的真实切片。"""
import re
import unicodedata
from datetime import date, timedelta
from difflib import SequenceMatcher

from app.core.errors import AppError
from app.schemas.llm import Extraction
from .transcript import PREFIX

PROPOSAL = re.compile(r"提议|建议|提案|不妨|考虑是否|或许|\bpropos(?:e|ed|es|ing)\b|suggest|what if", re.I)
DEFER = re.compile(r"今天不定|暂不定|没(?:有)?定|尚未(?:决定|确定)|不确定|还未定|待定|先记着|下次再说|不拍板|搁置|未决定|not (?:yet )?(?:decided|approved)|no decision|defer", re.I)
DECISION = re.compile(r"决定|确定|达成一致|同意|确认|通过|拍板|敲定|定为|就按|一致采用|agreed|approved|decided|confirmed", re.I)
NEGATION = re.compile(r"不(?:采用|同意|批准|允许|执行|考虑)|否决|取消|不再|不得|未(?:通过|批准|同意)|\b(?:not|rejected|cancelled)\b", re.I)
DATE_EXPR = re.compile(r"\d{4}[-年/]\d{1,2}[-月/]\d{1,2}日?|(?:下下|下|本|这)?(?:周|星期|礼拜)[一二三四五六日天]|今天|明天|后天|尽快|近期|下周再看|稍后|时间待定|日期待定|明后天|day after tomorrow|tomorrow|today|(?:next |this )?(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)|asap|soon", re.I)
DUE_PHRASE = re.compile("(?:" + DATE_EXPR.pattern + ")(?:之?前)?", re.I)
VAGUE = re.compile(r"尽快|近期|再看|待定|稍后|明后天|asap|soon|tbd", re.I)
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def deferred(text):
    # 分工或时间未定不等于整个事项尚未决定。
    text = re.sub(r"(?:负责人|责任人|人选|时间|期限|日期|截止时间)\s*[：:为是]?\s*(?:目前|现在|暂|暂时|还|仍)?\s*(?:待定|未定|待确认|尚未确定|不确定|还没定)", "", text)
    return bool(DEFER.search(text) or (PROPOSAL.search(text) and not DECISION.search(text)))


def loses_negation(claim, context):
    return bool(NEGATION.search(context) and not re.search(r"不|否|取消|未|\b(?:not|rejected|cancelled)\b", claim, re.I))


def resolve_date(raw, meeting_date: date | None):
    if not raw or VAGUE.search(raw):
        return None
    value = raw.strip().lower().removesuffix("前").removesuffix("之")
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
                    prefix = PREFIX.match(s.text)
                    start = prefix.end() if prefix else 0
                    body, _ = folded(s.text[start:])
                    matcher = SequenceMatcher(None, normalized, body)
                    if matcher.real_quick_ratio() >= 0.86 and matcher.quick_ratio() >= 0.86 and matcher.ratio() >= 0.86:
                        hits.append((s, start, len(s.text)))
                        if len(hits) > 1:
                            return None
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


def supported(claim, quotes):
    """保守过滤不相干的引文、捏造的数字及否定翻转。"""
    a, _ = folded(claim)
    b, _ = folded(" ".join(quotes))
    if not a or not b:
        return False
    if set(re.findall(r"\d+(?:\.\d+)?", claim)) - set(re.findall(r"\d+(?:\.\d+)?", " ".join(quotes))):
        return False
    if loses_negation(claim, " ".join(quotes)):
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


def task_clauses(content, quotes):
    """同一引文包含多项分工时，只用支持当前任务的子句核对人名和日期。"""
    selected = []
    for quote in quotes:
        clauses = re.split(r"[，,；;]|\band\b", quote, flags=re.I)
        relevant = [clause for clause in clauses if supported(content, [clause])]
        if relevant:
            selected.extend(relevant)
            # 单独附在任务后的日期/负责人说明属于该任务，同句的另一条任务则独立。
            for clause in relevant:
                index = clauses.index(clause) + 1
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


def verify(result: Extraction, grounder, meeting_date):
    summary, summary_refs, items = [], [], []
    for claim in result.summary:
        refs = [grounder.match(q) for q in claim.evidence]
        context = " ".join(grounder.segments[r["segment_index"]].text for r in refs if r)
        if (refs and all(refs) and supported(claim.content, [r["quote"] for r in refs])
                and not loses_negation(claim.content, context)
                and not (DECISION.search(claim.content) and deferred(context) and not deferred(claim.content))):
            summary.append(claim.content)
            summary_refs.extend(refs)
    if not summary:
        # 原摘要无法证实时，从首句生成逐字摘录，避免把未核实陈述发布为摘要。
        first = next(iter(grounder.segments.values()))
        summary.append(first.text)
        summary_refs.append(grounder.reference(first, 0, len(first.text), "exact"))

    for c in result.items:
        found = [grounder.match(q) for q in c.evidence]
        refs = [r for r in found if r]
        quotes = [r["quote"] for r in refs]
        context = " ".join(grounder.segments[r["segment_index"]].text for r in refs)
        grounded = bool(refs) and all(found) and supported(c.content, quotes) and not loses_negation(c.content, context)
        kind, content = c.item_type, c.content
        tentative = deferred(context)
        owner, owner_state = c.owner, c.owner_status
        raw, due_state, due = c.due_date_raw, c.due_date_status, None
        if tentative and kind == "conclusion":
            # 改为问题并使用原话，防止把“已决定”的模型措辞带进待确认区。
            topic = re.sub(r"^(?:会议|大家|我们)?(?:已经|已)?(?:决定|确定|同意|确认|通过|批准)\s*", "", content)
            grounded = bool(refs) and all(found) and supported(topic, quotes)
            # 保留“今天不定”等同句限定词，不能只截提案名当作最终内容。
            indices = dict.fromkeys(r["segment_index"] for r in refs)
            refs = []
            for idx in indices:
                segment = grounder.segments[idx]
                refs.append(grounder.reference(segment, 0, len(segment.text), "exact"))
            kind, content = "question", context or c.content
        elif kind == "conclusion" and not DECISION.search(context):
            grounded = False
        if kind != "action_item":
            owner, owner_state, raw, due_state = None, "unmentioned", None, "unmentioned"
        else:
            task_quotes = task_clauses(content, quotes)
            if tentative:
                grounded = False
            speaker = grounder.segments[refs[0]["segment_index"]].speaker if refs else None
            if owner_state == "explicit" and (tentative or not owner_supported(owner, task_quotes, speaker)):
                if owner:
                    grounded = False
                owner_state = "tbd"
            if owner_state != "explicit":
                owner = None
            if due_state == "unmentioned":
                raw = None
            elif raw and not any(raw.casefold() in q.casefold() for q in task_quotes):
                grounded, raw, due_state = False, None, "tbd"
            elif due_state == "explicit":
                due = resolve_date(raw, meeting_date)
                if not due:
                    due_state = "tbd"
        hint = None
        if c.low_confidence or any(r["match_level"] == "fuzzy" for r in refs) or (
                kind == "action_item" and "explicit" != owner_state) or (kind == "action_item" and due_state != "explicit"):
            hint = "建议优先检查"
        items.append(dict(item_type=kind, content=content, source_refs=refs, owner=owner, owner_status=owner_state,
                          due_date=due, due_date_raw=raw, due_date_status=due_state,
                          evidence_status="verified" if grounded else "needs_review", review_hint=hint))
    return " ".join(summary), summary_refs, items
