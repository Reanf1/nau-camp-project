"""确定性核对模型候选。公开导入兼容历史调用方，事实与显示区间分别计算。"""
import re

from .datetime_parser import (CLOCK, DATE_EXPR, DUE_PHRASE, VAGUE, checked_deadline, chinese_number,
                              clock_value, comparable, conflicts_with_year, deadline_values, has_deadline,
                              numbers_supported, resolve_date)
from .grounder import Grounder, folded, merge_refs, merge_summary_refs
from .summary_builder import action_subject, build_summary, render_summary
from .transcript import (DECISION, DEFER, DENIAL, DENIED_ROLE, NAME, NAMED_ASSIGNMENT, OFFER, PREFIX, ROLE_PENDING,
                         assignment_clauses, deferred, directive_sentences, excluded_actor, joint_assignments, joint_task,
                         loses_negation, owner_supported, pending_question, previous_turn, shares_text, split_owners)

ASSENT = re.compile(r"^(?:没问题|可以|太好了|辛苦(?:你)?了?|好的?|行|同意|那就)[，,、 。！!]*")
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


# 对方为自荐人提供资料或表示托付。这类短答仅承接紧邻的发言。
HANDOFF = re.compile(r"(?:我(?:这就|马上|稍后|等会儿?|现在|一会儿?|来|先|再|会|就)*(?:把.{1,12})?"
                     r"(?:发|传|转|交|给)(?:给)?你.{0,12}|(?:麻烦|辛苦|拜托|谢谢)你(?:了|啦)?)[。！!. ]*$")
DIRECT_CLAUSE = re.compile(
    r"^(?:(?:请|麻烦|劳烦)你|(?:那|然后|另外)?你(?:把|先|来|负责|需要|务必|记得|帮忙|帮我|"
    r"(?=.{1,5}(?:一下|一遍))|(?=" + DUE_PHRASE.pattern + r")))")
# 排除“张平，你先……”等句首直接点名他人，保留“那挺关键的，你把……”等口语承接。
VOCATIVE_NAME = re.compile(r"^(?:[\u3400-\u9fff]{2,3}|[A-Z][a-z]+(?: [A-Z][a-z]+)?)$")
LEAD_WORD = re.compile(r"^[好行嗯对那这]|的$|了$|吧$|啊$|呀$|呢$|哦$|哈$|可以|明白|收到|没问题|同意|辛苦|麻烦|谢谢|关键|重要|不错|这样|那样|太好")


def addresses_listener(sentence, other_people=()):
    body = PREFIX.sub("", sentence).strip()
    if re.search(r"[？?]|吗[。！]?$", body):
        return False
    if any(re.search(rf"{re.escape(p)}\s*[,，]?\s*你", body) for p in other_people):
        return False
    clauses = [part.strip() for part in re.split(r"[，,；;]", body) if part.strip()]
    for idx, clause in enumerate(clauses):
        if idx == 0 and (clause in other_people or (VOCATIVE_NAME.fullmatch(clause) and not LEAD_WORD.search(clause))):
            return False
        if DIRECT_CLAUSE.match(clause):
            return True
    return False


def _approval(sentence, offer, name, task, *, adjacent=True):
    body = PREFIX.sub("", sentence).strip()
    if blocks_action(task, body) or re.search(r"[？?]|吗[。！]?$", body):
        return False
    head = ASSENT.match(body)
    if head and not adjacent and head[0].startswith(("太好了", "辛苦")):
        return False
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
    if head and adjacent and HANDOFF.fullmatch(tail) and not (DENIAL.search(tail) or deferred(tail, accepted=True)):
        return True
    return bool(head and (not tail or tail.startswith(("但", "不过")) and same_task(tail, offer)))


def accepts_offer(reply, offer, speaker=None, *, adjacent=True):
    prefix = PREFIX.match(offer)
    return any(_approval(s, offer, speaker or (prefix["speaker"] if prefix else None), "", adjacent=adjacent)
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


def _blocks_assignment(name, task, line):
    body = PREFIX.sub("", line)
    # 显式改派可能省略“负责”，例如“改由张平检查”。不依赖行业动词确定受派人。
    change = re.search(r"(?:改由|改让|改请|(?:转|改)(?:派|交)给)\s*(.+)", body)
    if change and not change[1].startswith((name, "你")) and (same_task(task, body) or re.search(r"这(?:项|件|个)", body)):
        return True
    actor = NAMED_ASSIGNMENT.search(body)
    reassigned = actor and (actor["name"] or actor["assignee"]) not in (name, "你")
    return blocks_action(task, line) or ROLE_PENDING.search(line) or reassigned and same_task(task, line)


def _direct_assignment(name, task, ref, grounder, other_people=()):
    index = ref["segment_index"]
    previous = previous_turn(grounder.segments, index)
    if not previous or previous.speaker != name or not same_task(task, ref["quote"]):
        return None
    turn_lines = [(a, b, line) for _, a, b, line in grounder.turn_sentences([index])]
    # 需有实际引用的指派。整轮里对同一任务的暂缓或改派优先于前面的祈使句。
    if any(_blocks_assignment(name, task, line) for _, _, line in turn_lines):
        return None
    seg = grounder.segments[index]
    start, end = ref["char_start"] - seg.char_start, ref["char_end"] - seg.char_start
    hits = [i for i, (a, b, _) in enumerate(turn_lines) if a < end and b > start]
    for i in hits:
        line = turn_lines[i][2]
        body = PREFIX.sub("", line)
        if addresses_listener(line, other_people) and not excluded_actor(name, body):
            # 同一轮中的下一句交付期限可延续上一句的“你”；不能借用另一个人的任务。
            if same_task(task, body) or (i + 1 < len(turn_lines) and same_task(task, turn_lines[i+1][2])
                                         and task_delivery(task, turn_lines[i+1][2])):
                return line
        # 若模型只引用了紧随“你把……”之后的交付句，允许沿用同一发言中紧邻前一句的“你”。
        if (i > 0 and same_task(task, body) and task_delivery(task, body)
                and not excluded_actor(name, body) and not NAMED_ASSIGNMENT.search(body)):
            prev = turn_lines[i - 1][2]
            if addresses_listener(prev, other_people) and not excluded_actor(name, PREFIX.sub("", prev)):
                return prev
    return None


def assigned_by_evidence(name, task, scoped, refs, grounder, other_people=()):
    """核对有自荐的跨轮拍板，以及直接对上一位发言人的指派。"""
    citations = {r["segment_index"] for r in refs}
    for j in sorted({k for i in citations for k in range(i, i+4)}):
        reply = grounder.segments.get(j)
        if not reply or not reply.speaker or reply.speaker == name:
            continue
        previous = grounder.turn_sentences(range(j - 1, max(j - 7, -1), -1), reverse=True)
        offer = next(((seg, a, main) for seg, a, _, line in previous
                      if (main := offered_task(line)) and same_task(task, main)), None)
        if not offer:
            for ref in refs:
                if ref["segment_index"] == j and (line := _direct_assignment(name, task, ref, grounder, other_people)):
                    return True, line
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
            if _blocks_assignment(name, task, line):
                return False, None
        for _, x, y, sentence in grounder.turn_sentences([j]):
            answer = grounder.reference(reply, x, y, "exact")
            if not (grounder.overlaps(refs, answer) or cited_offer and j - i <= 3):
                continue
            for line in directive_sentences(sentence):
                if _approval(line, main, name, task, adjacent=previous_turn(grounder.segments, j) is source):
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
        # “把/将某物交给某人”中的接收人不是任务负责人，除非紧跟“负责”等执行动词。
        handover = (m[0].startswith("交给") and not re.search(r"负责|跟进|处理|核对|确认|整理|完成|提交", m[0])
                    and re.search(r"[把将][^，,。；;]{1,16}$", task[:m.start()]))
        name = (m["name"] or m["assignee"]).removesuffix("这边")
        if not handover and name not in ("负责人", "大家", "人员", "谁来") and not name.startswith(("你", "我")):
            names.append(name)
            task = (task[:m.start()] + task[m.end():]).strip(" ，,。") or task
    names.extend(partners)
    for n in names:
        task = task.removeprefix(n).lstrip(" ，,") or task
    main = re.split("[，,；;。]", task, maxsplit=1)[0] or task
    quotes = [r["quote"] for r in refs]
    scoped = task_clauses(task, action_sentences(task, quotes, None))
    for q in quotes:
        sentences = list(directive_sentences(q))
        for clause in assignment_clauses(PREFIX.sub("", q), SEPARATOR):
            work, joint = joint_task(clause)
            if not joint:
                continue
            work_core = re.sub(r"制作|负责|整理|核对|提交|准备", "", work).strip(" ，,。；;：:")
            task_core = re.sub(r"制作|负责|整理|核对|提交|准备", "", task).strip(" ，,。；;：:")
            if work_core and not same_task(work_core, task_core):
                scoped = [s for s in scoped if clause not in s]
            elif work_core or any(clause in s and same_task(task, s) for s in sentences):
                scoped.append(clause)
                names.extend(joint)
    excluded = {n for r in refs for m in DENIED_ROLE.finditer(grounder.context(r)) for n in split_owners(m["names"])}
    owners, directive = [], None
    for n in dict.fromkeys(names):
        if n not in excluded:
            ok, approval = assigned_by_evidence(n, main, scoped, refs, grounder, people - {n})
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
    # 一条多处引文的候选可能连接此前分开的两张卡片，合并后再检查交集。
    while len(merged := _merge_pending_questions(items, grounder)) < len(items):
        items = merged
    summary, refs = build_summary(result.summary, items, grounder, meeting_date, metadata, people)
    for item in items:
        item["source_refs"] = merge_refs(item["source_refs"], grounder)
    return summary, refs, items
