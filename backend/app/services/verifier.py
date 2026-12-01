"""核对模型给出的引文、执行人和期限，所有证据区间均取自绑定原文。"""
import re

from .datetime_parser import (DUE_PHRASE, checked_deadline, comparable, conflicts_with_year,
                              deadline_values, has_deadline, numbers_supported, resolve_date)
from .grounder import Grounder, folded, merge_refs, merge_summary_refs
from .summary_builder import action_subject, build_summary
from .transcript import (CLAUSE, DEFER, FIELD_PENDING, PREFIX, deferred, is_header, loses_negation,
                         pending_question, previous_turn, sentence_spans, shares_text, split_owners)


def supported(claim, quotes, meeting_date=None):
    context = " ".join(quotes)
    return (bool(context) and not conflicts_with_year(claim, context, meeting_date)
            and numbers_supported(comparable(claim, meeting_date), comparable(context, meeting_date))
            and not loses_negation(claim, context))


def _excluded(name, text):
    person = re.escape(name)
    return (any(m[1] in ("负责人", "责任人", "人选") for m in FIELD_PENDING.finditer(text))
            or re.search(rf"(?:不是|并非|不由|不让|不要[^，,。；;]*?(?:让|叫上|与))\s*{person}|{person}\s*不(?:负责|参与)", text)
            or any(word in text and not text.partition(word)[2].lstrip().startswith(name)
                   for word in ("改由", "改让", "改派给")))


def _named_actor(name, text):
    # 逐次检查原文中的同名位置；既是收件人又在别处被点名时保留后者。
    token = re.escape(name)
    if name.isascii():
        token = rf"(?<![a-zA-Z'-]){token}(?![a-zA-Z'-])"
    for hit in re.finditer(token, text):
        before = text[:hit.start()].rstrip().lower()
        # 并列收件人共享同一个介词，例如“抄送周明、刘敏”。
        receiver = re.search(r"(?:发给|交给|通知|联系|抄送|告知|询问|问|\bto)\s*(?:[\w·-]{1,8}\s*(?:[、和与及跟/]|and\b)\s*)*$", before)
        if not receiver and not (before.endswith(" with") and "share " in before):
            return True
    return False


def _response(text):
    body = PREFIX.sub("", text).strip(" 。！!.")
    head, _, tail = body.replace(",", "，").partition("，")
    if "？" in body or "?" in body:
        return False
    return ("你" in body or head in ("好", "好的", "行", "同意", "可以", "没问题", "太好了", "辛苦了")
            and (not tail or not tail.startswith("我")))


def _first_person(text):
    return "我" in text or "i" in text.lower().replace("'", " ").split()


def _veto(task, text):
    for line in (text[a:b] for a, b in sentence_spans(text)):
        body = PREFIX.sub("", line).strip(" 。！")
        if deferred(body):
            topics = [DEFER.sub("", part).strip() for part in CLAUSE.split(body)]
            named = [t for t in topics if t not in ("", "可以", "好", "但", "不过", "现在", "这项任务", "这件事")]
            if not named or any(shares_text(task, t) for t in named):
                return True
        if "改由其他人负责" in body:
            return True
        if body.endswith(("取消", "否决", "不用做了")) and ("任务" in body or shares_text(task, body)):
            return True
        if body.startswith(("不要叫上", "不要让", "不要与")):
            continue
        if loses_negation(task, body) and any(w in body for w in ("不要", "不用做")):
            return True
    return False


def _turn_evidence(name, task, ref, grounder, cited, people):
    """只在三段内补充有据的承接原句，引用的正文、说话人和码点一起核对。"""
    seg = grounder.segments[ref["segment_index"]]
    context = grounder.context(ref)
    if is_header(seg.text) or _excluded(name, context):
        return False, []
    lines = list(grounder.sentences(ref))
    bodies = [PREFIX.sub("", line).strip() for _, _, line in lines]
    own = seg.speaker == name and any(_first_person(body) or
                                      body.startswith(("收到", "明白")) and shares_text(task, body) for body in bodies)
    body = " ".join(PREFIX.sub("", line) for _, _, line in lines)
    if name in body and any(name in seg.text[a:b] and _excluded(name, seg.text[a:b]) for a, b in sentence_spans(seg.text)):
        return False, []
    if name not in body:
        # 同段称呼可以在引文之外。只在正文有姓名时采用，不把说话人标签当作证据。
        body = " ".join(PREFIX.sub("", seg.text[a:b]) for a, b in sentence_spans(seg.text))
    clauses = [p for p in CLAUSE.split(body) if "负责" in p or "由" in p]
    if len(clauses) > 1:
        related = [p for p in clauses if shares_text(task, p.partition("由")[0] or p)]
        if related:
            body = " ".join(related)
    named = _named_actor(name, body) and not _excluded(name, body)

    # 只扩展已经引用的本人发言；后续明确的改派或否决优先。
    if own:
        tentative = any(w in context for w in ("我可以", "我这边可以"))
        for reply, a, b, line in grounder.turn_sentences(range(seg.segment_index+1, seg.segment_index+4)):
            if reply.speaker == name:
                break
            if _excluded(name, reply.text) or _veto(task, reply.text):
                if tentative or _response(line) or shares_text(task, reply.text):
                    return False, []
                break
            if _response(line):
                tail = PREFIX.sub("", line).replace(",", "，").partition("，")[2].strip(" 。！")
                if tentative and tail and "你" not in tail and "由" in tail:
                    return False, []
                if tentative and tail and "你" not in tail and "负责" in tail and name not in tail:
                    return False, []
                if tentative and "你负责" in tail and not (shares_text(task, tail) or shares_text(context, tail)):
                    return False, []
                return True, [grounder.reference(reply, a, b, "exact")]
        return not tentative or any(r["segment_index"] > seg.segment_index and _response(r["quote"]) for r in cited), []

    previous = previous_turn(grounder.segments, seg.segment_index)
    addressed = any(_response(line) for _, _, line in lines)
    if not addressed and lines[0][0] and DUE_PHRASE.match(PREFIX.sub("", lines[0][2])):
        addressed = any(_response(seg.text[a:b]) for a, b in list(sentence_spans(seg.text[:lines[0][0]]))[-1:])
    if addressed and any(p != name and (p + "你" in context or p + "，你" in context or p + ",你" in context)
                         for p in people):
        addressed = False
    if addressed:
        for i in range(seg.segment_index-1, max(-1, seg.segment_index-4), -1):
            other = grounder.segments.get(i)
            if not other or other.speaker != name:
                continue
            if _excluded(name, seg.text) or _veto(task, seg.text):
                # 前轮衔接不成立时，引用句中明确点名的执行人仍有独立依据。
                return named, []
            spans = list(sentence_spans(other.text))
            first_person = [(a, b) for a, b in spans if _first_person(PREFIX.sub("", other.text[a:b]))]
            related = [(a, b) for a, b in first_person if shares_text(task, other.text[a:b])]
            brief = [(a, b) for a, b in first_person if PREFIX.sub("", other.text[a:b]).strip(" 。！") in ("我来", "我负责", "交给我")]
            if previous is not other and not (related or brief):
                continue
            a, b = (related or brief or first_person or spans)[-1]
            if ("你负责" in context and "我可以" in other.text[a:b] and not shares_text(task, context)
                    and not shares_text(other.text[a:b], context.partition("你")[2])):
                continue
            if _veto(task, other.text[a:b]):
                return False, []
            return True, [grounder.reference(other, a, b, "exact")]
    return named, []

def _task_scope(task, quote):
    """一段引文含多个任务时，为原词命中的任务保留同行的期限。"""
    chosen = []
    for a, b in sentence_spans(quote):
        line = PREFIX.sub("", quote[a:b]).strip(" 。；;")
        parts = [p.strip() for p in line.replace(",", "，").split("，")]
        for i, part in enumerate(parts):
            if not task or task not in part:
                continue
            chosen.append(part)
            fronted = DUE_PHRASE.fullmatch(parts[0]) or i >= 2 and parts[i-2] in ("接下来", "然后", "另外")
            if i and fronted and DUE_PHRASE.fullmatch(parts[i-1]):
                chosen.append(parts[i-1])
            if i+1 < len(parts):
                after = parts[i+1]
                if FIELD_PENDING.search(after) or DUE_PHRASE.fullmatch(after) and not DUE_PHRASE.fullmatch(parts[0]):
                    chosen.append(after)
    return chosen or [quote]


def action_evidence(c, refs, grounder, meeting_date, people):
    names = split_owners(c.owner)
    task = c.content.strip(" 。")
    for name in names:
        if task.startswith(name):
            task = task.removeprefix(name).removeprefix("负责").strip(" ，,。") or task
    contexts = [grounder.context(r) for r in refs]
    veto = any(_veto(task, text) for text in contexts)
    owners, extra = [], []
    for name in names:
        if veto or any(_excluded(name, text) for text in contexts):
            continue
        for ref in refs:
            ok, sources = _turn_evidence(name, task, ref, grounder, refs, people)
            if ok:
                owners.append(name)
                extra.extend(sources)
                break
    for ref in extra:
        if not grounder.overlaps(refs, ref):
            refs.append(ref)
    refs.sort(key=lambda r: r["char_start"])
    quotes = [r["quote"] for r in refs]
    deadlines = [part for quote in quotes for part in _task_scope(task, quote)]
    due_ok, deadline = checked_deadline(c.due_date_raw, c.due_date_status, deadlines, meeting_date)
    grounded = (not veto and owners == names and due_ok and supported(c.content, quotes, meeting_date)
                and not loses_negation(c.content, " ".join(contexts)))
    owner = "、".join(owners) or None
    status = "explicit" if owner else "tbd" if names or c.owner_status == "explicit" else c.owner_status
    return grounded, dict(owner=owner, owner_status=status, **deadline)


def _merge_pending_questions(items, grounder):
    """先比对未经扩展的引文，再比较议题本身；同段中的不同议题分别保留。"""
    kept, questions = [], []
    for item in items:
        refs = item["source_refs"]
        if item["item_type"] != "question" or item["confirmation_source"] != "unconfirmed" or not refs:
            kept.append(item)
            continue
        core = folded(comparable(DEFER.sub("", item["content"])))[0]
        for marker in ("暂不确定", "待确认", "未定", "是否"):
            core = core.replace(marker, "")
        if not core:
            kept.append(item)
            continue
        pairs = set(zip(core, core[1:]))
        segments = {r["segment_index"] for r in refs}
        for first, first_core, first_pairs, first_segments in questions:
            if segments != first_segments and not any(grounder.overlaps(first["source_refs"], r) for r in refs):
                continue
            if core != first_core:
                # 连续二字词的 Dice 相似度，避免“待确认”等共有尾词主导判断。
                if not pairs or 2 * len(pairs & first_pairs) < .75 * (len(pairs) + len(first_pairs)):
                    continue
                if not (numbers_supported(core, first_core) and numbers_supported(first_core, core)):
                    continue
            first["source_refs"].extend(refs)
            first["review_hint"] = first["review_hint"] or item["review_hint"]
            first_segments.update(segments)
            break
        else:
            questions.append((item, core, pairs, segments))
            kept.append(item)
    return kept


def verify_items(candidates, grounder, meeting_date, metadata=None):
    people = {s.speaker for s in grounder.segments.values() if s.speaker} | set((metadata or {}).get("participants", []))
    items = []
    for c in candidates:
        refs = [r for q in c.evidence if (r := grounder.match(q))]
        complete = bool(refs) and len(refs) == len(c.evidence)
        kind, content = c.item_type, c.content
        if kind == "action_item":
            grounded, fields = action_evidence(c, refs, grounder, meeting_date, people)
        else:
            fields = dict(owner=None, owner_status="unmentioned", due_date=None, due_date_raw=None,
                          due_date_status="unmentioned", due_time_display=None)
            # 只在支撑该陈述的整句内检查暂缓及否定，保留同一段内独立的已拍板结论。
            sentences = [line for r in refs for _, _, line in grounder.sentences(r)]
            relevant = [line for line in sentences if shares_text(content, line)] or sentences
            context = " ".join(relevant)
            tentative = any(deferred(line) for line in relevant)
            grounded = supported(content, [r["quote"] for r in refs], meeting_date) and not loses_negation(content, context) and not tentative
            if kind == "question" or kind == "conclusion" and tentative and DEFER.search(context):
                kind, content = "question", pending_question(content)
        grounded = grounded and complete
        confidence = min(c.confidence, 75 if not grounded else 84 if c.low_confidence else 100)
        hint = confidence < 85 or any(r["match_level"] == "fuzzy" for r in refs) or (
            kind == "action_item" and (fields["owner_status"] != "explicit" or fields["due_date_status"] != "explicit"))
        items.append(dict(item_type=kind, content=content, source_refs=refs, **fields, confidence=confidence,
                          confirmation_source="ai_confirmed" if kind != "question" and confidence >= 85 else "unconfirmed",
                          evidence_status="verified" if grounded else "needs_review", review_hint="建议优先检查" if hint else None))
    # 一条多处引文的候选可能连接此前分开的两张卡片，合并后再检查交集。
    while len(merged := _merge_pending_questions(items, grounder)) < len(items):
        items = merged
    return items


def verify(result, grounder, meeting_date, metadata=None):
    items = verify_items(result.items, grounder, meeting_date, metadata)
    summary, refs = build_summary(result.summary, items, grounder, meeting_date, metadata)
    for item in items:
        item["source_refs"] = merge_refs(item["source_refs"], grounder)
    return summary, refs, items
