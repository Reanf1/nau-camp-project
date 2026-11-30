"""确定性核对模型候选。公开导入兼容历史调用方，事实与显示区间分别计算。"""
import re

from .datetime_parser import (CLOCK, DATE_EXPR, DUE_PHRASE, VAGUE, checked_deadline, chinese_number,
                              clock_value, comparable, conflicts_with_year, deadline_values, has_deadline,
                              numbers_supported, resolve_date)
from .grounder import Grounder, folded, merge_refs, merge_summary_refs
from .summary_builder import action_subject, build_summary, render_summary
from .transcript import (DECISION, DEFER, DENIAL, DENIED_ROLE, NAME, NAMED_ASSIGNMENT, OFFER, PREFIX, ROLE_PENDING,
                         assignment_clauses, deferred, directive_sentences, excluded_actor, joint_assignments, joint_task,
                         loses_negation, owner_supported, pending_question, shares_text, split_owners)

ASSENT = re.compile(r"^(?:没问题|可以|好的?|行|同意|那就)[，,、 。！!]*")
SEPARATOR = re.compile(r"[，,；;]|\band\b", re.I)


def supported(claim, quotes, meeting_date=None):
    context = " ".join(quotes)
    return (bool(context) and not conflicts_with_year(claim, context, meeting_date)
            and numbers_supported(comparable(claim, meeting_date), comparable(context, meeting_date))
            and not loses_negation(claim, context))


def same_task(task, text):
    """只用于在多个指派间选取查证对象，模型的自然语言概括无需逐字复述。"""
    left, right = (DUE_PHRASE.sub("", PREFIX.sub("", t)).strip(" ，,。；;") for t in (task, text))
    return shares_text(left, right)


def task_clauses(task, quotes):
    selected = []
    for q in quotes:
        clauses = [s.strip() for s in assignment_clauses(PREFIX.sub("", q), SEPARATOR)]
        fronted = {i for i, s in enumerate(clauses) if DUE_PHRASE.fullmatch(s) and (
            DUE_PHRASE.fullmatch(clauses[0]) or i and clauses[i-1] in ("接下来", "然后", "另外", "下一项"))}
        for i, clause in enumerate(clauses):
            if not same_task(task, clause) and not (DUE_PHRASE.match(clause) and task_delivery(task, clause)):
                continue
            if i-1 in fronted:
                selected.append(clauses[i-1])
            if i and clause.startswith("你") and re.fullmatch(NAME, clauses[i-1]):
                selected.append(clauses[i-1] + "，" + clause)
            selected.append(clause)
            if i+1 < len(clauses) and i+1 not in fronted:
                after = clauses[i+1].rstrip("。.! ")
                if DUE_PHRASE.fullmatch(after) or re.match(r"(?:具体|截止)?(?:时间|日期|期限|负责人|责任人|人选)", after):
                    selected.append(after)
    return selected or quotes


def blocks_action(task, sentence):
    body = PREFIX.sub("", sentence).strip(" 。")
    # 禁止另一动作或对局部条件的限制，不能撤销已确认的任务。
    if re.match(r"(?:至于|关于)", body) and not same_task(task, body.split("，")[0]):
        return False
    for part in re.split("[，,]", body):
        delayed = deferred(part, accepted=True)
        if not delayed and not DENIAL.search(part):
            continue
        if re.fullmatch(r"(?:不过|但是|但|那)?(?:这(?:项任务|件事|个任务))?(?:先|已被)?(?:" + DEFER.pattern + r"|否决|取消|不用做|不做)[了。！ ]*", part):
            return True
        if DENIAL.search(part) and loses_negation(task, part) or delayed and same_task(task, part):
            return True
    return False


def offered_task(sentence):
    main, *rest = re.split(r"[，,]?\s*(?:但是|不过|只是|但)", sentence, maxsplit=1)
    if OFFER.search(main) and not deferred(main, accepted=True) and not any(blocks_action(main, t) for t in rest):
        return main


def _approval(sentence, offer, name, task):
    body = PREFIX.sub("", sentence).strip()
    if blocks_action(task, body) or re.search(r"[？?]|吗[。！]?$", body):
        return False
    head = ASSENT.match(body)
    tail = body[head.end():] if head else body
    named = NAMED_ASSIGNMENT.search(tail)
    if named and (named["name"] or named["assignee"]) not in (name, "你"):
        return False
    address = re.match(rf"(?:那)?(?:{re.escape(name or '')}[，, ]*)?你|把", tail)
    if address:
        main = re.split("[，,]", tail[address.end():])[0]
        if same_task(main, offer) or same_task(main, task):
            return True
        # 把字句可能省略或缩写前文对象，至少核对一个对象用字。
        obj = re.search(r"把(.+?)(?:做出来|做完|弄好)", tail)
        return bool(obj and any(ch in offer for ch in DUE_PHRASE.sub("", obj[1])))
    return bool(head and (not tail or tail.startswith(("但", "不过")) and same_task(tail, offer)))


def accepts_offer(reply, offer, speaker=None):
    prefix = PREFIX.match(offer)
    return any(_approval(s, offer, speaker or (prefix["speaker"] if prefix else None), "")
               for s in directive_sentences(reply))


def task_delivery(task, sentence):
    when = DUE_PHRASE.match(sentence)
    if not when:
        return False
    tail = re.split("[，,。；;]", sentence[when.end():], maxsplit=1)[0]
    obj = re.fullmatch(r"把(.+?)(?:做出来|做完)", tail)
    return bool(re.match(r"发(?:到|给)?群里|(?:给结果|提交|交付|完成|做出来)$", tail)
                or same_task(task, tail) or obj and any(ch in task for ch in obj[1]))


def action_sentences(task, quotes, directive, other_people=()):
    selected = []
    for q in quotes:
        lines = list(directive_sentences(q))
        picked = []
        for i, line in enumerate(lines):
            if any(owner_supported(n, [line]) for n in other_people if n in line):
                continue
            if (same_task(task, line) or directive and (directive in line or i and directive in lines[i-1])
                    or task_delivery(task, line) or blocks_action(task, line)):
                if i and line.startswith(("到时", "届时")) and DUE_PHRASE.match(PREFIX.sub("", lines[i-1])):
                    line = lines[i-1] + line
                picked.append(line)
        selected.extend(picked or lines)
    return selected


def assigned_by_evidence(name, task, scoped, refs, grounder):
    """任一端有引文即可补全跨轮原话。仅将最近的同题自荐与另一人的定向答复配对。"""
    citations = {r["segment_index"] for r in refs}
    for j in sorted({k for i in citations for k in range(i, i+4)}):
        reply = grounder.segments.get(j)
        if not reply or not reply.speaker or reply.speaker == name:
            continue
        previous = grounder.turn_sentences(range(j - 1, max(j - 7, -1), -1), reverse=True)
        offer = next(((seg, a, main) for seg, a, _, line in previous
                      if (main := offered_task(line)) and same_task(task, main)), None)
        if not offer:
            continue
        source, a, main = offer
        i = source.segment_index
        if source.speaker != name or not (j in citations or i in citations and j - i <= 3):
            continue
        offer_ref = grounder.reference(source, a, a + len(main), "exact")
        cited_offer = grounder.overlaps(refs, offer_ref)
        for turn, _, _, line in grounder.turn_sentences(range(i + 1, j + 1)):
            if turn.speaker == name or not (cited_offer or turn.segment_index in citations):
                continue
            actor = NAMED_ASSIGNMENT.search(line)
            reassigned = actor and (actor["name"] or actor["assignee"]) not in (name, "你")
            if blocks_action(task, line) or ROLE_PENDING.search(line) or reassigned and same_task(task, line):
                return False, None
        for _, x, y, sentence in grounder.turn_sentences([j]):
            answer = grounder.reference(reply, x, y, "exact")
            if not (grounder.overlaps(refs, answer) or cited_offer and j - i <= 3):
                continue
            for line in directive_sentences(sentence):
                if _approval(line, main, name, task):
                    refs.extend(r for r in (offer_ref, answer) if not grounder.overlaps(refs, r))
                    refs.sort(key=lambda r: r["char_start"])
                    return True, line
    for ref in refs:
        relevant = [q for q in scoped if q in ref["quote"]]
        if excluded_actor(name, grounder.context(ref)):
            continue
        if owner_supported(name, relevant, grounder.segments[ref["segment_index"]].speaker):
            return True, None
    return False, None


def action_evidence(c, refs, grounder, people, meeting_date):
    task, partners = joint_task(c.content)
    stated = split_owners(c.owner)
    names = list(stated)
    if m := NAMED_ASSIGNMENT.search(task):
        name = (m["name"] or m["assignee"]).removesuffix("这边")
        if name not in ("负责人", "大家", "人员", "谁来") and not name.startswith(("你", "我")):
            names.append(name)
            task = (task[:m.start()] + task[m.end():]).strip(" ，,。") or task
    names.extend(partners)
    for n in names:
        task = task.removeprefix(n).lstrip(" ，,") or task
    main = re.split("[，,；;。]", task, maxsplit=1)[0] or task
    quotes = [r["quote"] for r in refs]
    scoped = task_clauses(task, action_sentences(task, quotes, None))
    for q in quotes:
        for clause in assignment_clauses(PREFIX.sub("", q), SEPARATOR):
            work, joint = joint_task(clause)
            if joint and not same_task(re.sub(r"制作|负责|整理|核对|提交|准备", "", work),
                                       re.sub(r"制作|负责|整理|核对|提交|准备", "", task)):
                scoped = [q for q in scoped if clause not in q]
            elif joint:
                scoped.append(clause)
                names.extend(joint)
    excluded = {n for r in refs for m in DENIED_ROLE.finditer(grounder.context(r)) for n in split_owners(m["names"])}
    owners, directive = [], None
    for n in dict.fromkeys(names):
        if n not in excluded:
            ok, approval = assigned_by_evidence(n, main, scoped, refs, grounder)
            if ok:
                owners.append(n)
                directive = directive or approval

    for r in list(refs):
        seg = grounder.segments[r["segment_index"]]
        for a, b, line in grounder.sentences(r, following=1):
            if (seg.char_start + a >= r["char_end"] and directive and c.due_date_raw
                    and task_delivery(main, line) and has_deadline(c.due_date_raw, line, meeting_date)):
                refs.append(grounder.reference(seg, a, b, "exact"))
    quotes = action_sentences(task, [r["quote"] for r in refs], directive, people-set(owners))
    contexts = [s for r in refs for _, _, s in grounder.sentences(r, following=1)]
    veto = any(blocks_action(main, DENIED_ROLE.sub("", s)) for s in contexts)
    tentative = veto or not directive and deferred(" ".join(action_sentences(task, [grounder.context(r) for r in refs], None)))
    grounded = supported(task, quotes, meeting_date)
    if tentative:
        owners = []
    elif not grounded or (set(owners) - set(stated) and not any(same_task(task, q) for q in quotes)):
        owners = [n for n in owners if n in stated]
        grounded = False
    owner = "、".join(owners) or None
    if owner and len(owner) > 255:
        owner, grounded = None, False
    status = "explicit" if owner else "tbd" if names or c.owner_status == "explicit" else c.owner_status
    deadlines = task_clauses(task, quotes)
    if directive:
        deadlines += [directive] + [q for q in quotes if task_delivery(main, q)]
    due_ok, deadline = checked_deadline(c.due_date_raw, c.due_date_status, deadlines, meeting_date)
    grounded = grounded and not tentative and set(names) <= set(owners) and due_ok
    return grounded, dict(owner=owner, owner_status=status, **deadline)


def verify(result, grounder, meeting_date, metadata=None):
    items = []
    people = {s.speaker for s in grounder.segments.values() if s.speaker}
    people.update(n for c in result.items for n in split_owners(c.owner))
    people.update((metadata or {}).get("participants", []))
    for c in result.items:
        refs = [r for q in c.evidence if (r := grounder.match(q))]
        complete = bool(refs) and len(refs) == len(c.evidence)
        kind, content = c.item_type, c.content
        if kind == "action_item":
            grounded, fields = action_evidence(c, refs, grounder, people, meeting_date)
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
    summary, refs = build_summary(result.summary, items, grounder, meeting_date, metadata, people)
    for item in items:
        item["source_refs"] = merge_refs(item["source_refs"], grounder)
    return summary, refs, items
