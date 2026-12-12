"""离线规则只从当前任务所在子句提取人名、日期和证据。"""
import re
from dataclasses import replace
from datetime import date

from app.schemas.api import MetadataExtractOut
from app.schemas.llm import Candidate, Claim, Extraction, Quote, SummarySections
from .datetime_parser import CLOCK, DUE_PHRASE, VAGUE, clock_value
from .transcript import (COLON_LABEL, PREFIX, deferred, is_header, is_person_label, metadata_participants, pending_question,
                         previous_turn, sentence_spans, shares_text, split_owners)

# 离线模式依照发言中的指派、决定和待定措辞产生候选。
NAME = r"(?:[\u3400-\u9fff]{2,4}?|[A-Z][\w-]*(?: [A-Z][a-z]+)?)"
OFFER = re.compile(r"我(?:这边)?(?:可以(?:先|一起)?|先|来|负责|本人|把)")
RESULT = re.compile(r"定下来[：:]|结论[：:定]|立项结论|(?<![未没不拟])(?:正式|已)取消|正式完成")
PROGRESS = re.compile(r"(?:进行|测试|验证|验收)中(?=[，,。；;！]|$)|完成度(?=[^，,。；;]*(?:[%％]|百分之|成))"
                      r"|已(?:经)?(?:(?:提前)?在[^，,。；;]*|全部|按期)?(?:完成(?!度|后)|提交)"
                      r"|全部[^，,。；;]*完成(?=[，,][^。；;]*已)")
DECISION = re.compile(r"决定|确定|达成一致|同意|确认|通过|拍板|敲定|定为|就按|agreed|approved|decided|confirmed", re.I)
JOINT = re.compile(r"(?:由|请|^)([\u3400-\u9fff]{2,3}(?:[、和与及跟][\u3400-\u9fff]{2,3})+?)(?=一起|共同|负责)"
                   r"|(?:和|与|拉上)([\u3400-\u9fff]{2,3}?)(?=一起|共同|核对)"
                   r"|([A-Z][a-z]+ and [A-Z][a-z]+)(?= will)")
ACTION = re.compile(r"负责|跟进|行动项|待办|^需要|请|提交|整理|完成(?!度)|准备|协调|对接|更新|制作|撰写|发布|安排|交付|收集|发给|交给|确认一下|先出|联系|\b(?:will|must|needs? to|assigned to|action item|please|to do|prepare|submit|deliver)\b", re.I)
BACKGROUND = re.compile(r"(?:原定|原计划)[^，,。；;]*|完成[^，,。；;]*后(?=[，,。；;]|$)")
NO_ACTION = re.compile(r"(?:没有|暂无|无)(?:新增|安排|布置|任何|新的)*(?:待办|行动项|任务)|(?:不需要|不用|无需|请假|不会安排|(?:^|[，,])别)|已(?:经)?(?:完成|提交|发布|整理)|(?:完成|提交|发布|整理|交付|联系)了|\b(?:no action|no tasks?|already|completed|do not need)\b", re.I)
DISCUSSION = re.compile(r"同步|讨论|回顾|复盘|过一下|核对一下|交流|谈到|分享|介绍|启动会|跟进会|收官会|discuss(?:ed|ion)|reviewed|shared", re.I)
ASSIGNED = re.compile(r"由.{1,12}负责|(?:^|[，,；;：:\s])请|需要|必须|后续要|我来|\b(?:will|must|assigned|please)\b", re.I)
OPEN_QUESTION = re.compile(r"要不要|是否|待商议|待讨论|[？?]|^(?:谁来|由谁)负责")
PENDING = re.compile(r"待确认|未确认|待定|先挂着|需要?讨论|尚未|还没|有分歧|卡点|确认[^，,。；;！？]*后才(?:能|可)"
                     r"|open question|unresolved|undecided", re.I)
NATURAL_DECISION = re.compile(r"(?:仅限|限于|优先|先按)|(?:只|仅)(?!是|有|要)[^了，,。；！？]*[一二两三四五六七八九十\d]")
VERB = r"(?:负责|跟进|提交|整理|完成|准备|协调|对接|更新|制作|撰写|交付|收集|发给|确认一下|联系|先出)"
CLAUSE_BREAK = re.compile(r"(?:[，,、]|同时|以及|\band\b)\s*(?!你|我)(?=(?:由|请)?(" + NAME + ")"
                          + r"\s*(?:(?:将|会|来|需|须|在)?\s*" + VERB + r"|(?:will|must|owns?|to)\b|(?:"
                          + DUE_PHRASE.pattern + r")\s*" + VERB + r"))")
OWNER_TBD = re.compile(r"(?:负责人|责任人|人选|由谁|谁来)(?:还没定|(?:目前)?[：:为是\s]*(?:尚未确定|待定|待确认|未定|另定))|owner (?:is )?tbd", re.I)


def _reports_progress(text):
    """进展须有具体对象，单说“目前整体完成度八成”不能作为项目事实。"""
    match = PROGRESS.search(text)
    if not match or OFFER.search(text, match.end()):
        return False
    return not re.fullmatch(r"(?:目前|当前|现在|整体|这项|任务|项目|工作|处于|正常|还在|的|[，,\s])*", text[:match.start()])


def _deadline(text):
    """明确改期优先于原定期限，再按日期紧邻的交付措辞判断，同级保留首个日期。"""
    def rank(match):
        before = text[max(0, match.start() - 12):match.start()].rstrip(" \t:：")
        after = text[match.end():match.end() + 8].lstrip()
        if before.endswith(("延至", "延后到", "延到", "改到", "改为", "调整至")):
            return 3
        if (match[0].endswith("前") or after.startswith(("之前", "前", "截止"))
                or re.search(r"截止(?:日期|时间)?(?:为|至)?$", before)):
            return 2
        return int(after.startswith(("完成", "提交")))

    return max(DUE_PHRASE.finditer(text), key=rank, default=None)


def task_clauses(body, people):
    # “计划 11 月 27 日前提交”之类的期限状语不能充当下一个任务的署名。
    start = 0
    for match in CLAUSE_BREAK.finditer(body):
        if DUE_PHRASE.match(match[1]):
            continue
        if match[1] in people or re.match(r"\s*(?:负责|will|must)", body[match.end(1):]):
            yield body[start:match.start()]
            start = match.end()
    yield body[start:]


def _restates(prior, clause, owner, raw, segment):
    """只合并紧邻的同一任务复述。共用期限或通用动作词不足以证明是同一任务。"""
    if (prior.item_type != "action_item" or prior.owner != owner or prior.due_date_raw != raw
            or prior.evidence[-1].segment_index != segment - 1 or not re.match(r"^(?:好|行|收到|没问题|可以)", clause)
            or re.search(r"[,，]还要|另外|同时|另行|再由", clause)):
        return False

    size = 2 if raw else 4

    def subject(text):
        text = re.sub(VERB, " ", DUE_PHRASE.sub(" ", text))
        return {text[i:i+size] for i in range(len(text) - size + 1) if text[i:i+size].isalnum()}

    return bool((subject(prior.content) & subject(clause)) - subject(owner))


def _partners(body, people):
    # “和某部门核对”也能匹配并列句式，只有点名参会人才能据此推断共同分工。
    if joint := JOINT.search(body):
        names = split_owners(next(p for p in joint.groups() if p))
        return [name for name in names if name in people]
    return []


def extract_owner(body, speaker, people, partners):
    lead, state = single_owner(body, speaker, people)
    if state == "tbd":
        return None, state
    if partners and re.search(r"我[和与]", body):
        lead = speaker
    if partners and JOINT.match(body):
        lead = partners[0]
    names = list(dict.fromkeys(n for n in [lead, *partners] if n in people))
    return ("、".join(names), "explicit") if names else (None, state)


def single_owner(body, speaker, people):
    if OWNER_TBD.search(body):
        return None, "tbd"
    if (OFFER.search(body) or re.search(r"我(?:这边|会|将|明天|今天|下周)|\bI(?: will|'ll| own)\b", body, re.I)) and speaker in people:
        return speaker, "explicit"
    for pattern in (
        r"(?:^|[，,]\s*)(" + NAME + r")\s*[,，]?\s*你",
        r"^(" + NAME + r")(?:这边|先)(?=负责|出|做|来|联系|准备|整理|跟进|确认|提交)",
        r"(?:由|交给|指派给|请|负责人[：:是为\s]+)\s*(" + NAME + r")(?=\s*(?:来|将|会|在|于|" + VERB + r"|[,，。；;]|$))",
        r"(?:^|[，,:：]\s*)(" + NAME + r")\s*(?:来|将|会|须|需)?\s*(?:" + DUE_PHRASE.pattern + r")?\s*" + VERB,
        r"\b([A-Z][\w-]*(?: [A-Z][a-z]+)?)\s+(?:will|must|owns?|to|is assigned)\b",
        r"(?i:assigned to|owner\s*[:=])\s*([A-Z][\w-]*)",
    ):
        for match in re.finditer(pattern, body):
            if match[1] in people:
                return match[1], "explicit"
    return None, "unmentioned"


def mock_metadata(text, segments):
    """只采纳会议标题、时间行、开场说明或参会人名单，避免把任务期限当成开会时间。"""
    title, day, hour = None, None, None
    for line in text.splitlines():
        prefix = COLON_LABEL.match(line)
        label = prefix["speaker"] if prefix else ""
        value = line[prefix.end():].strip() if prefix else line
        if re.fullmatch(r"(?:会议)?(?:主题|名称|标题)|第.+(?:场|次|轮).*会议", label):
            title = title or value.rstrip("。")
        if not title:
            topic = re.search(r"(?:本次会议(?:的)?主题[是为]|今天(?:我们)?(?:主要)?讨论)[：: ]?([^，。；！？]+)", value)
            if topic:
                title = topic[1]
        when = re.fullmatch(r"(?:会议|开会)?(?:时间|日期)", label)
        if not (when or re.match(r"(?:今天是|现在是|本次会议(?:于|时间)|\d{4}\s*[-年/])", value)
                or (not label and re.fullmatch(CLOCK, value))):
            continue
        calendar = re.search(r"(?<!\d)(\d{4})\s*[-年/]\s*(\d{1,2})\s*[-月/]\s*(\d{1,2})(?!\d)", value)
        if calendar and not day:
            try:
                day = date(*map(int, calendar.groups()))
            except ValueError:
                pass  # 日期无法确定时保留空值，交给用户补填。
        clock = re.search(CLOCK, value.replace("：", ":"))
        if clock and not hour and (parsed := clock_value(clock)):
            hour = parsed
    return MetadataExtractOut(title=title[:255] if title else None, meeting_date=day, meeting_hour=hour,
                              participants=metadata_participants(text, segments))


def mock_extract(segments, participants=None):
    overview, items = SummarySections(), []
    if participants is None:
        text = "".join(("\n" if i and s.char_start > segments[i-1].char_end else "") + s.text
                       for i, s in enumerate(segments))
        participants = metadata_participants(text, segments)
    people = set(participants)
    # 模拟抽取按句识别任务，所有引文仍使用数据库中整条发言的段号。
    turns = {s.segment_index: s for s in segments}
    sentences = []
    for s in segments:
        if is_header(s.text):
            continue
        spans = list(sentence_spans(s.text))
        for i, (a, b) in enumerate(spans):
            text = s.text[a:b]
            # 同轮“你把……”后紧接时间开头的交付要求，两句共用连续、可定位的出处。
            deadline = DUE_PHRASE.match(text)
            if (i and deadline and ACTION.search(text) and "你" in s.text[slice(*spans[i-1])]):
                sentences[-1] = replace(s, text=s.text[spans[i-1][0]:b])
            else:
                sentences.append(replace(s, text=text))
    replies = {}
    # 只将主动提议与紧邻的同意答复配对一次，明确指派及后续独立任务各自保留期限。
    for j, offer in enumerate(sentences[:-1]):
        reply = sentences[j + 1]
        body = PREFIX.sub("", reply.text)
        if (offer.speaker in people and reply.speaker != offer.speaker and reply.speaker
                and re.search(r"我(?:这边)?可以", offer.text)
                and re.match(r"^(?:好|好的|行|可以|同意|没问题|你来|你负责)", body)
                and not deferred(body) and not OPEN_QUESTION.search(body)
                and not JOINT.search(body) and not CLAUSE_BREAK.search(body) and not re.search(r"我" + DUE_PHRASE.pattern, body)
                and (not ACTION.search(body) or shares_text(offer.text, body, 3))):
            replies[j + 1] = offer
    for index, s in enumerate(sentences):
        if index + 1 in replies:
            continue
        body = PREFIX.sub("", s.text, count=1).strip() or s.text
        excerpt = body[:240]
        if DISCUSSION.search(body) and not overview.discussion:
            overview.discussion.append(Claim(content=excerpt, evidence=[Quote(quote=excerpt, segment_index=s.segment_index)]))
        partners = _partners(body, people)
        for clause in ([body] if partners else task_clauses(body, people)):
            clause = clause.strip()
            if not clause:
                continue
            # 被代读的具名自述不构成本场认领，匿名发言仍正常抽取。
            if s.speaker not in people and is_person_label(s.speaker):
                continue
            owner, owner_state, raw, due_state = None, "unmentioned", None, "unmentioned"
            due = _deadline(clause)
            # 只在识别任务时排除旧计划和完成背景，保留同句后续分工及完整引文。
            work = BACKGROUND.sub("", clause)
            task = ACTION.search(work) or partners or (due and re.search(r"我来|我把|发到|发你|需要", work))
            if DISCUSSION.search(clause) and not ASSIGNED.search(clause) and not OFFER.search(clause):
                task = False
            direct = bool(re.search(r"(?<![给发帮])你(?!们)", clause)) and not clause.endswith(("？", "?"))
            task = (direct or task) and not NO_ACTION.search(clause)
            evidence = [Quote(quote=clause, segment_index=s.segment_index)]
            paired = index in replies
            if paired:
                offer = replies[index]
                offer_text = OFFER.sub("", PREFIX.sub("", offer.text), count=1).strip(" 。")
                clause = offer_text or clause
                evidence.insert(0, Quote(quote=offer.text, segment_index=offer.segment_index))
                owner, owner_state = offer.speaker, "explicit"
            statement = re.sub(r"“[^”]*”|(?:初步|原|暂|拟)定[在为]", "", clause)
            decision = DECISION.search(statement) or (due and "定在" in statement)
            pending = PENDING.search(clause)
            # 有出处的进展可用于推进原任务，不能因“我负责的…”再次生成待办。
            result = RESULT.search(clause) or _reports_progress(work)
            if (deferred(clause) or OPEN_QUESTION.search(clause) or any(w in clause for w in ("提议", "建议", "我可以"))
                    or re.search(r"(?:未|没(?:有)?)(?:能|按期|按时)?完成", clause)
                    or (result or "完成" in clause) and re.search(r"如果|假如|一旦|若|除非", clause)
                    or result and pending):
                kind = "question"
                # 保留明确推迟决定的对象，省去之前的对话铺垫。
                delayed = re.search(r"(?:今天|目前|现在)(?:先)?不定([^，,。；;！？]+)[。；;！？]?$", clause)
                if delayed:
                    clause = delayed[1] + "待定"
                clause = re.sub(r"^(?:谁来|由谁)负责[，,]\s*(?:我们)?等", "负责人待", clause)
            elif result:
                kind = "conclusion"
            elif NATURAL_DECISION.search(clause) and not (
                paired or direct or "负责" in clause or OFFER.search(clause) or ASSIGNED.search(clause) or pending
            ):
                kind = "conclusion"
            elif paired or (task and (not decision or re.search(VERB, clause))):
                kind = "action_item"
                if not owner:
                    owner, owner_state = extract_owner(clause, s.speaker, people, partners)
                    if direct and owner_state == "unmentioned":
                        previous = previous_turn(turns, s.segment_index)
                        if previous and previous.speaker in people and previous.speaker != s.speaker:
                            owner, owner_state = previous.speaker, "explicit"
                if paired and not due:
                    due = _deadline(clause)
                # 相邻的需求陈述随后明确分工时，保留带负责人和交付要求的版本。
                if owner and items:
                    prior = items[-1]
                    if (prior.item_type == "action_item" and not prior.owner and not prior.due_date_raw
                            and "需要" in prior.content and s.segment_index - prior.evidence[-1].segment_index <= 2
                            and shares_text(prior.content.split("需要")[0], clause, 4)):
                        items.pop()
                if due:
                    raw = due[0]
                    due_state = "tbd" if VAGUE.search(raw) else "explicit"
                if owner and items and _restates(items[-1], clause, owner, raw, s.segment_index):
                    continue
            # 先保留“确认一下”等明确任务，再排除“待确认”对肯定词“确认”的误命中。
            elif pending:
                kind = "question"
            elif decision and not re.search(r"不(?:急着|作|做|予)?(?:拍板|决定|确认)|敲定一下", clause):
                kind = "conclusion"
            else:
                continue
            if kind == "question":
                clause = pending_question(clause).replace("我提议", "是否").replace("我建议", "是否")
            items.append(Candidate(content=clause, item_type=kind, owner=owner, owner_status=owner_state,
                                   due_date_raw=raw, due_date_status=due_state,
                                   evidence=evidence, confidence=72 if kind == "question" else 94))
    # 结论与分工直接使用核对后的条目组装，避免模拟输出重复统计或拼写人名。
    return Extraction(participants=participants, summary=overview, items=items)


def mock_summary(segments, cards):
    """摘要模式只读取当前卡片。卡片没有出处时保留空数组。"""
    sections = SummarySections()
    for card in cards:
        group = sections.other if card["confirmation_source"] == "unconfirmed" else (
            sections.actions if card["item_type"] == "action_item" else sections.conclusions)
        sources = [r["quote"] for r in card["source_refs"]] or [card["content"]]
        evidence = [Quote(quote=q, segment_index=s.segment_index) for q in sources for s in segments if q in s.text]
        if evidence or not card["source_refs"]:
            group.append(Claim(content=card["summary_content"], evidence=evidence))
    return sections
