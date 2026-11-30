"""渲染有出处的结构化摘要。旧模型的栏目标题只在输入边界处理。"""
import re
from difflib import SequenceMatcher
from itertools import islice

from app.schemas.llm import Claim, SummarySections
from .datetime_parser import DATE_EXPR, comparable, conflicts_with_year, numbers_supported
from .grounder import folded, merge_summary_refs
from .transcript import DENIAL, PREFIX, deferred, is_header, loses_negation, sentence_spans, shares_text, split_owners

FIELDS = {"discussion": "discussion", "conclusions": "conclusion", "actions": "action", "other": "other"}
LABELS = {"本次会议主要讨论内容": "discussion", "本次会议主要讨论": "discussion", "主要讨论": "discussion",
          "核心结论概况": "conclusion", "核心结论": "conclusion", "主要待办概况": "action",
          "主要待办/行动项概况": "action", "行动待办": "action", "行动项概况": "action", "其他重要信息": "other"}
OPENING = re.compile(r"过一下|同步|汇报|进展|安排|核对|讨论|商量|议程|回顾|围绕|主要|今天|复盘|盘点|review|agenda", re.I)
GREETING = re.compile(r"(?:各位好|大家好|好的?|收到|明白|谢谢大家|(?:本次会议|今天|我们|先|主要|一起|同步|过一下|讨论|一下|最新|相关|事项|的|情况|安排|进展|了)+)$")
LIMIT = re.compile(r"风险|限制|前提|未定|暂不|不定|未决|待确认|待定|尚未|没确定|不得|不要|仅供|只能|保密|未确定")
ACTION = re.compile(r"^(?:负责|联系|确认|修改|准备|制作|整理|测试?|提交|跟进|安排|核对|对接|发送|发|落实|出|做|编写|汇总|检查|更新|完成|明天|今天|下周|本周|周.)")


def legacy_entries(claim):
    """兼容 v3.4 的标题和分号分句；v3.5 不需要解析自然语言标题。"""
    for line in claim.content.splitlines():
        line = line.strip(" \t-*•")
        if re.match(r"(?:本次|本场)?会议(?:主题|时间|日期|名称|标题)[为是：:]", line):
            line = re.split(r"[。；;，,]", line, maxsplit=1)[-1] if re.search(r"[。；;，,]", line) else ""
        head, sep, body = line.replace(":", "：", 1).partition("：")
        key = LABELS.get(head, "discussion")
        text = body if sep and head in LABELS else line
        for a, b in sentence_spans(text):
            yield key, text[a:b].strip(" 。；;")


def as_sections(summary):
    if isinstance(summary, SummarySections):
        return summary
    output = SummarySections()
    fields = {v: k for k, v in FIELDS.items()}
    for claim in summary:
        for key, text in legacy_entries(claim):
            if text:
                getattr(output, fields[key]).append(Claim(content=text, evidence=claim.evidence))
    return output


def same_summary(left, right, owners):
    a, b = (folded(comparable(s))[0] for s in (left, right))
    if a == b:
        return True
    x, y = ({n for n in owners if n in t} for t in (a, b))
    if x and y and x != y or re.findall(r"\d+", a) != re.findall(r"\d+", b) or bool(DENIAL.search(a)) != bool(DENIAL.search(b)):
        return False
    dates = [set(DATE_EXPR.findall(t)) for t in (a, b)]
    if all(dates) and dates[0] != dates[1]:
        return False
    return SequenceMatcher(None, a, b).ratio() >= .86 or (a in b or b in a) and min(len(a), len(b)) >= .65 * max(len(a), len(b))


def action_subject(text, item, people=()):
    """旧摘要或条目兜底时，优先采用已核实的完整任务陈述。"""
    names = split_owners(item["owner"])
    if not names or item["owner_status"] != "explicit" or all(n in text for n in names):
        return text
    if any(n in text for n in set(people) - set(names)):
        return text
    original = item.get("content", text)
    body = re.sub(r"^(?:我(?:这边)?|由我|那你|你)", "", original)
    if all(n in original for n in names):
        return original
    if ACTION.match(body):
        return item["owner"] + body
    return original.rstrip("。；;") + f"（负责人：{item['owner']}）"


def discussion_fallback(grounder, items, used, owners):
    first = None
    for segment in islice((s for s in grounder.segments.values() if not is_header(s.text)), 8):
        for a, b in sentence_spans(segment.text):
            text = PREFIX.sub("", segment.text[a:b]).strip(" 。；;")
            if not text or GREETING.fullmatch(text):
                continue
            entry = text, [grounder.reference(segment, a, b, "exact")]
            first = first or entry
            if OPENING.search(text) and not any(same_summary(text, other, owners) for other in used):
                return entry
    topics = {}
    for item in items:
        if item.get("evidence_status") == "needs_review" or not item["source_refs"]:
            continue
        topic = re.split(r"[，,。；;]|改为|调整为|定为|上限|待定", item["content"], maxsplit=1)[0].strip()
        if topic and len(topic) <= 48:
            topics.setdefault(topic, []).extend(item["source_refs"])
        if len(topics) == 3:
            break
    if topics:
        return "会议围绕" + "、".join(topics) + "展开", [r for refs in topics.values() for r in refs]
    return first


def render_summary(sections, conclusions, actions, pending, intro, grounder, people=(), *, fill_partial=False):
    owners = {n for i in actions for n in split_owners(i["owner"])}
    used = []
    for key, group in (("action", actions), ("conclusion", conclusions), ("other", []), ("discussion", [])):
        entries = {}

        def add(text, refs):
            text = text.strip().rstrip("。；;")
            if text and not any(same_summary(text, old, owners) for old in used):
                anchor = next((old for old in entries if same_summary(text, old, owners)), text)
                entries.setdefault(anchor, []).extend(refs)
        for text, refs in sections[key].items():
            if len(entries) < 4:
                add(text, refs)
        if not entries or fill_partial:
            # 模型的既有概括可能覆盖条目；同段中两条独立任务都可以作为兜底。
            represented = [item for refs in entries.values() for item in group if any(q in refs for q in item["source_refs"])]
            for item in group:
                if len(entries) >= 4:
                    break
                if item in represented:
                    continue
                add(action_subject(item["content"], item, people) if key == "action" else item["content"], item["source_refs"])
        if key == "discussion" and not entries:
            fallback = discussion_fallback(grounder, [*conclusions, *actions, *pending], used, owners)
            if fallback:
                add(*fallback)
        sections[key] = entries
        used.extend(entries)

    empty_discussion = "暂无可概括的实质议题。" if any(not is_header(s.text) for s in grounder.segments.values()) else "原文仅提供会议基本信息。"
    lines, refs = list(intro), []
    for key, label, empty in (
        ("discussion", "本次会议主要讨论", empty_discussion),
        ("conclusion", f"核心结论（共 {len(conclusions)} 项）", "暂无已确认结论。"),
        ("action", f"行动待办（共 {len(actions)} 项，另有 {len(pending)} 项待确认）", "暂无已确认行动项。"),
        ("other", "其他重要信息", ""),
    ):
        entries = sections[key]
        if entries or empty:
            lines.append(label + "：" + ("；".join(entries) + "。" if entries else empty))
            refs.extend({**ref, "anchor_texts": [text]} for text, sources in entries.items() for ref in sources)
    summary = "\n".join(lines)
    return summary, merge_summary_refs(refs, summary, grounder)


def _legacy_binding(text, items, people):
    """兼容旧数组中分错栏或省略主语的陈述，用已核实条目消歧。"""
    def score(item):
        names = split_owners(item["owner"])
        if any(text.startswith(n) for n in people - set(names)):
            return 0
        a, b = text.replace("负责", ""), item["content"].replace("负责", "")
        for n in names:
            a, b = a.replace(n, ""), b.replace(n, "")
        a, b = a.strip(" 。"), b.strip(" 。")
        if a in b or b in a:
            return 1
        return SequenceMatcher(None, a, b).ratio()
    ranked = sorted(((score(i), idx) for idx, i in enumerate(items)), reverse=True)
    if ranked and ranked[0][0] >= .44 and (len(ranked) == 1 or ranked[0][0] > ranked[1][0]):
        return items[ranked[0][1]]


def _legacy_statements(wording, items):
    """以已核实的完整条目为边界还原旧混排数组，不根据逗号猜测句意。"""
    phrases = {i["content"].strip(" 。；;") for i in items}
    spans = sorted((wording.index(p), wording.index(p) + len(p)) for p in phrases if p and p in wording)
    if len(spans) < 2:
        return [wording]
    pieces, start = [], 0
    for a, b in spans:
        if a >= start:
            pieces.extend((wording[start:a].strip(" ，,；;且"), wording[a:b]))
            start = b
    pieces.append(wording[start:].strip(" ，,；;且"))
    return [p for p in pieces if p]


def build_summary(claims, items, grounder, meeting_date, metadata=None, people=()):
    confirmed = [i for i in items if i["confirmation_source"] != "unconfirmed"]
    conclusions = [i for i in confirmed if i["item_type"] == "conclusion"]
    actions = [i for i in confirmed if i["item_type"] == "action_item"]
    pending = [i for i in items if i["confirmation_source"] == "unconfirmed"]
    sections = {k: {} for k in FIELDS.values()}
    legacy = isinstance(claims, list)
    people = set(people)
    structured = as_sections(claims)
    for field, key in FIELDS.items():
        for claim in getattr(structured, field):
            refs = [r for q in claim.evidence if (r := grounder.match(q))]
            if not refs:
                continue
            wording = claim.content.strip().rstrip("。；;")
            statements = _legacy_statements(wording, items) if legacy and key != "discussion" else [wording]
            for text in statements:
                # 多个已知执行人挤在同一段旧描写时，由其各自已核实的条目兜底。
                if len(statements) > 1 and sum(n + "负责" in text for n in people) > 1:
                    continue
                target, sources = key, refs
                quoted = " ".join(r["quote"] for r in refs)
                if not text or key == "discussion" and GREETING.fullmatch(text) and (
                        not legacy or items or len(grounder.segments) > 1):
                    continue
                if legacy and len(refs) < len(claim.evidence) and not all(shares_text(p, quoted) for p in re.split("[，,]", text)):
                    continue
                if legacy and key in ("conclusion", "action"):
                    decision = _legacy_binding(text, conclusions, set())
                    task = _legacy_binding(text, actions, people)
                    if decision and (not task or not any(text.startswith(n) for n in people)):
                        target, sources = "conclusion", decision["source_refs"]
                        if text != decision["content"] and decision["content"].rstrip("。").endswith(text):
                            text = decision["content"].rstrip("。")
                    elif task:
                        target, sources = "action", task["source_refs"]
                        text = action_subject(text, task, people).rstrip("。")
                    elif LIMIT.search(text):
                        target = "other"
                    elif key == "action":
                        continue
                if target == "conclusion" and not conclusions or target == "action" and not actions:
                    continue
                if legacy and target == "other":
                    if not LIMIT.search(text) or any(text in i["content"] for i in conclusions):
                        continue
                    sources = [r for r in refs if LIMIT.search(r["quote"]) and shares_text(text, r["quote"])]
                    if not sources:
                        continue
                quotes = comparable(" ".join(r["quote"] for r in sources), meeting_date)
                context = " ".join(grounder.context(r) for r in sources)
                counts = {"conclusion": len(conclusions), "action": len(actions), "other": len(pending)}
                fact = comparable(text, meeting_date)
                if legacy and target in counts:
                    fact = re.sub(rf"(?<!\d){counts[target]}\s*项", "项", fact)
                if target == "conclusion" and deferred(context, accepted=True):
                    continue
                if numbers_supported(fact, quotes) and not conflicts_with_year(text, context, meeting_date) and not loses_negation(text, context):
                    if legacy and target == "action":
                        for old in list(sections[target]):
                            if sections[target][old] == sources:
                                del sections[target][old]
                    sections[target].setdefault(text, []).extend(sources)
    if not sections["other"]:
        for item in pending:
            if item["item_type"] == "question" and item["source_refs"]:
                fact = item["content"]
                source = " ".join(r["quote"] for r in item["source_refs"])
                if (numbers_supported(comparable(fact, meeting_date), comparable(source, meeting_date))
                        and not conflicts_with_year(fact, source, meeting_date) and not loses_negation(fact, source)):
                    sections["other"].setdefault(fact, []).extend(item["source_refs"])
    intro = [] if not metadata else [f"会议主题：{metadata['title']}", f"会议时间：{metadata['meeting_date']} {metadata['meeting_hour']}"]
    return render_summary(sections, conclusions, actions, pending, intro, grounder, people, fill_partial=legacy)
