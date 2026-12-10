"""渲染有出处的结构化摘要。旧模型的栏目标题只在输入边界处理。"""
import re
from collections import Counter
from difflib import SequenceMatcher
from itertools import zip_longest

from app.schemas.llm import Claim, Quote, SummarySections
from .datetime_parser import comparable, conflicts_with_year, numbers_supported
from .grounder import folded, merge_summary_refs
from .transcript import PREFIX, deferred, is_header, loses_negation, sentence_spans, shares_text, split_owners

FIELDS = {"discussion": "discussion", "conclusions": "conclusion", "actions": "action", "other": "other"}
LABELS = {"本次会议主要讨论内容": "discussion", "本次会议主要讨论": "discussion", "主要讨论": "discussion",
          "核心结论概况": "conclusion", "核心结论": "conclusion", "主要待办概况": "action",
          "主要待办/行动项概况": "action", "行动待办": "action", "行动项概况": "action", "其他重要信息": "other"}


def legacy_entries(claim):
    """兼容 v3.4 的标题和分号分句；v3.5 不需要解析自然语言标题。"""
    for line in claim.content.splitlines():
        line = line.strip(" \t-*•")
        if line.removeprefix("本次").removeprefix("本场").startswith(("会议主题", "会议时间", "会议日期", "会议标题")):
            continue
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


def same_summary(left, right):
    return folded(comparable(left))[0] == folded(comparable(right))[0]


def action_subject(text, item, people=()):
    """旧摘要或条目兜底时，优先采用已核实的完整任务陈述。"""
    names = split_owners(item["owner"])
    if not names or item["owner_status"] != "explicit" or all(n in text for n in names):
        return text
    if any(n in text for n in set(people) - set(names)):
        return text
    original = item.get("content", text)
    body = original.removeprefix("我这边").removeprefix("由我").removeprefix("那你").lstrip("我你")
    if all(n in original for n in names):
        return original
    return item["owner"] + body


def substantive_discussion(text, metadata):
    """去掉本场会名、日期、钟点和开场套语，检查概述是否还提到了具体议题。"""
    title = (metadata or {}).get("title", "")
    remainder = PREFIX.sub("", text) if not is_header(text) else text
    if title:
        remainder = remainder.replace(title, "")
    remainder = re.sub(r"\s+", "", remainder)
    remainder = re.sub(r"\d{4}[-年/.]\d{1,2}[-月/.]\d{1,2}日?|\d{1,2}月\d{1,2}日|"
                       r"\d{1,2}[:：]\d{2}|[零一二两三四五六七八九十\d]+[点时](?:半|[零一二三四五六七八九十\d]+分?)?", "", remainder)
    remainder = re.sub(r"本次|本场|今天|主要|讨论|主题|标题|内容|议题|会议|召开|举行|开始|进行|"
                       r"上午|下午|晚上|时间|日期|围绕|关于|名称|星期[一二三四五六日天]|周[一二三四五六日天]|各位好|大家好|是|于|在|了|的", "", remainder)
    return len(re.findall(r"[^\W\d_]", remainder)) >= 2


def topic_overview(groups, metadata):
    """使用现有卡片及对应引文，每类先取一项，避免某一类占满概述。"""
    topics = {}
    for row in zip_longest(*groups):
        for text, refs in filter(None, row):
            if substantive_discussion(text, metadata):
                topics.setdefault(text, []).extend(refs)
        if len(topics) >= 3:
            break
    if topics:
        entries = list(topics.items())[:3]
        return "会议涉及" + "；".join(text for text, _ in entries), [
            {**r, "anchor_texts": r.get("anchor_texts") or [text]} for text, refs in entries for r in refs
        ]


def discussion_fallback(grounder, groups, used, metadata, structured):
    topics = topic_overview([[(item["content"].rstrip("。"), item["source_refs"]) for item in group
                              if item["source_refs"] and item["evidence_status"] == "verified"]
                             for group in groups], metadata)
    if structured._reconciled or (structured.discussion and topics):
        return topics
    for segment in grounder.segments.values():
        if is_header(segment.text):
            continue
        for a, b in sentence_spans(segment.text):
            text = PREFIX.sub("", segment.text[a:b]).strip(" 。；;")
            if len(text) >= 5 and substantive_discussion(text, metadata) and not any(same_summary(text, other) for other in used):
                return text, [grounder.reference(segment, a, b, "exact")]
        if topics:
            break
    return topics


def render_summary(sections, conclusions, actions, pending, intro, grounder, people=(), *, metadata, structured, fill_partial=False):
    used = []
    for key, group in (("action", actions), ("conclusion", conclusions), ("other", []), ("discussion", [])):
        entries = {}

        def add(text, refs):
            text = text.strip().rstrip("。；;")
            if text and not any(same_summary(text, old) for old in used):
                anchor = next((old for old in entries if same_summary(text, old)), text)
                entries.setdefault(anchor, []).extend(refs)
        for text, refs in sections[key].items():
            if key == "discussion" and (not substantive_discussion(text, metadata)
                    or not any(substantive_discussion(r["quote"], metadata) for r in refs)):
                continue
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
            fallback = discussion_fallback(grounder, (conclusions, actions, pending), used, metadata, structured)
            if fallback:
                add(*fallback)
        sections[key] = entries
        used.extend(entries)

    empty_discussion = "暂无可概括的实质议题。" if any(not is_header(s.text) for s in grounder.segments.values()) else "原文仅提供会议基本信息。"
    return format_summary(sections, intro, len(conclusions), len(actions), len(pending), empty_discussion, grounder)


def format_summary(sections, intro, conclusions, actions, pending, empty_discussion, grounder):
    lines, refs = list(intro), []
    for key, label, empty in (
        ("discussion", "本次会议主要讨论", empty_discussion),
        ("conclusion", f"核心结论（共 {conclusions} 项）", "暂无已确认结论。"),
        ("action", f"行动待办（共 {actions} 项，另有 {pending} 项待确认）", "暂无已确认行动项。"),
        ("other", "其他重要信息", ""),
    ):
        entries = sections[key]
        if entries or empty:
            lines.append(label + "：" + ("；".join(entries) + "。" if entries else empty))
            refs.extend({**ref, "anchor_texts": ref.get("anchor_texts") or [text]}
                        for text, sources in entries.items() for ref in sources)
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


def build_summary(claims, items, grounder, meeting_date, metadata=None):
    confirmed = [i for i in items if i["confirmation_source"] != "unconfirmed"]
    conclusions = [i for i in confirmed if i["item_type"] == "conclusion"]
    preferred = {}
    actions = [i for i in confirmed if i["item_type"] == "action_item"]
    pending = [i for i in items if i["confirmation_source"] == "unconfirmed"]
    sections = {k: {} for k in FIELDS.values()}
    legacy = isinstance(claims, list)
    people = {s.speaker for s in grounder.segments.values() if s.speaker} | set((metadata or {}).get("participants", []))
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
                if not text:
                    continue
                if legacy and len(refs) < len(claim.evidence) and not all(shares_text(p, quoted) for p in text.replace(",", "，").split("，")):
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
                    elif any(shares_text(text, r["quote"]) for r in refs) and not task:
                        target = "other"
                    elif key == "action":
                        continue
                if target == "conclusion" and not conclusions or target == "action" and not actions:
                    continue
                if legacy and target == "other":
                    if any(text in i["content"] for i in conclusions):
                        continue
                    sources = [r for r in refs if shares_text(text, r["quote"]) and not loses_negation(text, r["quote"])]
                    if any(word in text for word in ("已确定", "已决定")):
                        sources = [r for r in sources if not deferred(grounder.context(r))]
                    if not sources:
                        continue
                quotes = comparable(" ".join(r["quote"] for r in sources), meeting_date)
                context = " ".join(grounder.context(r) for r in sources)
                counts = {"conclusion": len(conclusions), "action": len(actions), "other": len(pending)}
                fact = comparable(text, meeting_date)
                if legacy and target in counts:
                    fact = re.sub(rf"(?<!\d){counts[target]}\s*项", "项", fact)
                if target == "conclusion":
                    # 摘要建议只用于选卡，展示文字和出处均取自已确定结论；同段多卡时不能仅凭段号绑定。
                    matches = [i for i in items if all(grounder.overlaps(i["source_refs"], r) for r in sources)]
                    exact = [i for i in matches if same_summary(text, i["content"])]
                    matched = exact if structured._reconciled or exact else matches
                    if len(matched) == 1 and matched[0] in conclusions:
                        preferred.setdefault(matched[0]["content"], len(preferred))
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
    conclusions.sort(key=lambda i: preferred.get(i["content"], len(preferred)))
    intro = [] if not metadata else [f"会议主题：{metadata['title']}", f"会议时间：{metadata['meeting_date']} {metadata['meeting_hour']}"]
    return render_summary(sections, conclusions, actions, pending, intro, grounder, people, metadata=metadata,
                          structured=structured, fill_partial=legacy)


def saved_card_text(card, previous=()):
    """只剥离该卡已保存过的旧署名或期限，联系人等正文内容保留原样。"""
    text = card["content"].strip(" 。；;")
    if card["item_type"] != "action_item":
        return text
    owner = card["owner"] if card["owner_status"] == "explicit" else None
    for old_owner, old_due in previous:
        if old_owner and old_owner != owner:
            for separator in ("、", "和", "与", "及", "跟", " and "):
                lead = separator.join(split_owners(old_owner))
                if text.startswith((lead, "由" + lead)):
                    text = text.removeprefix("由" + lead).removeprefix(lead).lstrip("，, ")
                    text = text.removeprefix("你负责").removeprefix("负责")
                    break
            # 旧正文也可能把多人分别写在句中。只处理历史卡片明确登记过的执行人。
            for name in split_owners(old_owner):
                if name in split_owners(owner):
                    continue
                if text.startswith(name):
                    text = text.removeprefix(name).lstrip("，, ").removeprefix("负责")
                parts = text.split(name)
                text = parts[0]
                for part in parts[1:]:
                    recipient = text.rstrip().endswith(("发给", "交给", "联系", "通知", "抄送", "问"))
                    text = (text + name if recipient else text.rstrip(" 、和与及跟/由")) + part
        if old_due and old_due != card["due_date_raw"]:
            text = text.replace(old_due, "").strip("，, ")
    if owner and not all(n in text for n in split_owners(owner)):
        text = f"{owner}负责{text}"
    if card["due_time_display"] and (card["due_date_raw"] or card["due_time_display"]) not in text:
        text += f"（期限：{card['due_time_display']}）"
    return text or "任务待核实"


def build_saved_summary(sections, cards, grounder, day, metadata):
    """每项概括绑定当前卡片，人工修改过的事实优先。所有引文回查本次生效原文。"""
    groups = {key: {} for key in FIELDS.values()}
    counts = dict.fromkeys(groups, 0)
    located = {}
    for field, key in FIELDS.items():
        located[key] = []
        for claim in getattr(sections, field):
            wording = claim.content.rstrip("。；;")
            refs = [r for q in claim.evidence if (r := grounder.match(q))]
            quotes = " ".join(r["quote"] for r in refs)
            if (refs and numbers_supported(comparable(wording, day), comparable(quotes, day))
                    and not conflicts_with_year(wording, quotes, day) and not loses_negation(wording, quotes)):
                located[key].append((wording, refs))

    source_uses = Counter(r["quote"] for card in cards for r in card["source_refs"])
    names = {s.speaker for s in grounder.segments.values() if s.speaker} | set(metadata["participants"])
    names.update(n for card in cards for n in split_owners(card["owner"]))
    for card in cards:
        key = "other" if card["confirmation_source"] == "unconfirmed" else (
            "action" if card["item_type"] == "action_item" else "conclusion")
        counts[key] += 1
        refs = []
        for src in card["source_refs"]:
            hint = Quote(quote=src["quote"], segment_index=src["segment_index"] if src["document_id"] == grounder.doc_id else None)
            if src["document_id"] == grounder.doc_id:
                # 已保存坐标可以区分同一段内重复出现的相同原话。
                segment = grounder.segments.get(src["segment_index"])
                if segment and grounder.text[src["char_start"]:src["char_end"]] == src["quote"]:
                    ref = grounder.reference(segment, src["char_start"] - segment.char_start,
                                             src["char_end"] - segment.char_start, src["match_level"])
                else:
                    ref = None
            else:
                ref = grounder.match(hint)
            if ref:
                refs.append(ref)
        wording = card["summary_content"]
        for proposal, sources in located[key]:
            if proposal == wording:
                if not refs or all(grounder.overlaps(refs, r) for r in sources):
                    refs = sources
                break
            if (key == "conclusion" or card["is_manually_edited"] or any(source_uses[r["quote"]] > 1 for r in card["source_refs"])
                    or not all(grounder.overlaps(refs, r) for r in sources)
                    or any(n in proposal and n not in wording for n in names)
                    or not numbers_supported(comparable(proposal, day), comparable(wording, day))):
                continue
            if key == "action" and not all(n in proposal for n in split_owners(card["owner"])):
                continue
            wording, refs = proposal, sources
            break
        if card["assignment_changed"] or card["evidence_status"] == "manual":
            # 原引文可以支持任务正文。人工改派的人名或期限只有在原文确实出现时才能随之高亮。
            work = wording.partition("（期限：")[0]
            if card["owner"]:
                work = work.removeprefix(card["owner"]).removeprefix("负责").strip()
            refs = [{**r, "anchor_texts": [wording if wording in r["quote"] else work]} for r in refs
                    if wording in r["quote"] or work and work in r["quote"]]
        groups[key].setdefault(wording, []).extend(refs)

    # 讨论栏只给出议题，避免在这里重复、恢复旧的分工。
    card_facts = " ".join(c["summary_content"] for c in cards)
    current_refs = [ref for key in ("conclusion", "action", "other") for sources in groups[key].values() for ref in sources]
    for wording, refs in located["discussion"]:
        if (substantive_discussion(wording, metadata) and all(grounder.overlaps(current_refs, r) for r in refs)
                and shares_text(wording, card_facts) and not any(n in wording for n in names)
                and numbers_supported(comparable(wording, day), comparable(card_facts, day))):
            groups["discussion"].setdefault(wording, []).extend(refs)
    intro = [f"会议主题：{metadata['title']}", f"会议时间：{metadata['meeting_date']} {metadata['meeting_hour']}"]
    if not groups["discussion"]:
        fallback = topic_overview([list(groups[key].items()) for key in ("conclusion", "action", "other")], metadata)
        if fallback:
            text, refs = fallback
            groups["discussion"][text] = refs
    return format_summary(groups, intro, counts["conclusion"], counts["action"], counts["other"],
                          "暂无可概括的实质议题。", grounder)
