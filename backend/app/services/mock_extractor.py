"""离线规则只从当前任务所在子句提取人名、日期和证据。"""
import re
from dataclasses import replace
from datetime import date

from app.schemas.api import MetadataExtractOut
from app.schemas.llm import Candidate, Claim, Extraction, Quote
from .transcript import HEADER, PREFIX, is_header, sentence_spans
from .verifier import (CLOCK, DECISION, DUE_PHRASE, NAME, OFFER, VAGUE, accepts_offer, assignment_clauses,
                       clock_value, deferred, joint_assignments, joint_task, offered_task, pending_question)

ACTION = re.compile(r"负责|跟进|行动项|待办|需要|请|提交|整理|完成|准备|协调|对接|更新|制作|撰写|发布|安排|交付|收集|发给|交给|确认一下|先出|联系|\b(?:will|must|needs? to|assigned to|action item|please|to do|prepare|submit|deliver)\b", re.I)
NO_ACTION = re.compile(r"(?:没有|暂无|无)(?:新增|安排|布置|任何|新的)*(?:待办|行动项|任务)|(?:不需要|不用|无需)|已(?:经)?(?:完成|提交|发布|整理)|(?:完成|提交|发布|整理|交付)了|\b(?:no action|no tasks?|already|completed|do not need)\b", re.I)
DISCUSSION = re.compile(r"同步|讨论|回顾|复盘|过一下|交流|谈到|分享|介绍|discuss(?:ed|ion)|reviewed|shared", re.I)
ASSIGNED = re.compile(r"由.{1,12}负责|请|需要|必须|后续要|我来|\b(?:will|must|assigned|please)\b", re.I)
PENDING = re.compile(r"待确认|需讨论|待讨论|尚未|还没|是否|有分歧|卡点|open question|unresolved|undecided|[？?]", re.I)
NATURAL_DECISION = re.compile(r"只收|先按.+(?:准备|执行|安排)|优先(?:申请|采用)")
VERB = r"(?:负责|跟进|提交|整理|完成|准备|协调|对接|更新|制作|撰写|交付|收集|发给|确认一下|联系|先出)"
CLAUSE_BREAK = re.compile(r"(?:[，,、]|同时|以及|\band\b)\s*(?!你|我)(?=(?:由|请)?" + NAME
                          + r"\s*(?:(?:将|会|来|需|须|在)?\s*" + VERB + r"|(?:will|must|owns?|to)\b|(?:"
                          + DUE_PHRASE.pattern + r")\s*" + VERB + r"))")
OWNER_TBD = re.compile(r"(?:负责人|责任人|人选|由谁|谁来)(?:还没定|[：:为是\s]*(?:尚未确定|待定|待确认|未定|另定))|owner (?:is )?tbd", re.I)


def extract_owner(body, speaker):
    task, partners = joint_task(body)
    lead, state = single_owner(task, speaker)
    if state == "tbd":
        return None, state
    if speaker and partners and re.match(r"我(?:会|将)?(?:和|与|跟|同)", body):
        lead = speaker
    names = list(dict.fromkeys(([lead] if lead else []) + partners))
    return ("、".join(names), "explicit") if names else (None, state)


def single_owner(body, speaker):
    if OWNER_TBD.search(body):
        return None, "tbd"
    if (OFFER.search(body) or re.search(r"我(?:会|将|明天|下周)|\bI(?: will|'ll| own)\b", body, re.I)) and speaker:
        return speaker, "explicit"
    for pattern in (
        r"^(" + NAME + r")\s*[,，]\s*你",
        r"^(" + NAME + r")(?:这边|先)(?=负责|出|做|来|联系|准备|整理|跟进|确认|提交)",
        r"(?:由|交给|指派给|请|负责人[：:是为\s]+)\s*(" + NAME + r")(?=\s*(?:来|将|会|在|于|" + VERB + r"|[,，。；;]|$))",
        r"(?:^|[，,:：]\s*)(" + NAME + r")\s*(?:来|将|会|须|需)?\s*(?:" + DUE_PHRASE.pattern + r")?\s*" + VERB,
        r"\b([A-Z][\w-]*(?: [A-Z][a-z]+)?)\s+(?:will|must|owns?|to|is assigned)\b",
        r"(?i:assigned to|owner\s*[:=])\s*([A-Z][\w-]*)",
    ):
        match = re.search(pattern, body)
        if match:
            name = match[1]
            if not name.startswith(("你", "我")) and not DUE_PHRASE.search(name) and not re.fullmatch(VERB, name) and name not in ("需要", "本周", "下周", "任务", "计划", "必须", "请大家", "大家"):
                return name, "explicit"
    return None, "unmentioned"


def is_person_label(name):
    return bool(name and len(name) <= 128 and not HEADER.fullmatch(name) and not re.search(r"会议|议程|背景|地点", name)
                and not re.fullmatch(r"主持人?|发言人|旁白|记录|总结|出席人[员]?|与会人[员]?|参会名单|[A-Z]|Speaker\s*\d+", name, re.I))


def mock_metadata(text, segments):
    """只采纳会议标题、时间行、开场说明或参会人名单，避免把任务期限当成开会时间。"""
    title, day, hour = None, None, None
    names = []
    for line in text.splitlines():
        prefix = PREFIX.match(line)
        label = prefix["speaker"] if prefix else ""
        value = line[prefix.end():].strip() if prefix else line
        if re.fullmatch(r"(?:会议)?(?:主题|名称|标题)|第.+(?:场|次)会议", label):
            title = title or value.rstrip("。")
        if not title:
            topic = re.search(r"(?:本次会议(?:的)?主题[是为]|今天(?:我们)?(?:主要)?讨论)[：: ]?([^，。；！？]+)", value)
            if topic:
                title = topic[1]
        if re.fullmatch(r"(?:参会人[员]?|出席人[员]?)", label):
            names.extend(n.strip() for n in re.split(r"[、,，；;和]", value.rstrip("。")))
        when = re.fullmatch(r"(?:会议|开会)?(?:时间|日期)", label)
        if not (when or re.match(r"(?:今天是|现在是|本次会议(?:于|时间)|\d{4}[-年/])", value)
                or (not label and re.fullmatch(CLOCK, value))):
            continue
        calendar = re.search(r"(?<!\d)(\d{4})[-年/](\d{1,2})[-月/](\d{1,2})(?!\d)", value)
        if calendar and not day:
            try:
                day = date(*map(int, calendar.groups()))
            except ValueError:
                pass  # 日期无法确定时保留空值，交给用户补填。
        clock = re.search(CLOCK, value.replace("：", ":"))
        if clock and not hour and (parsed := clock_value(clock)):
            hour = parsed[:2] + ":00"
    names.extend(s.speaker for s in segments if s.speaker)
    return MetadataExtractOut(title=title[:255] if title else None, meeting_date=day, meeting_hour=hour,
                              participants=list(dict.fromkeys(n for n in names if is_person_label(n))))


def mock_extract(segments):
    overview, items = {}, []
    participants = list(dict.fromkeys(s.speaker for s in segments if is_person_label(s.speaker)))
    # 模拟抽取按句识别任务，所有引文仍使用数据库中整条发言的段号。
    sentences = [replace(s, text=s.text[a:b]) for s in segments if not is_header(s.text)
                 for a, b in sentence_spans(s.text)]
    accepted, replies = set(), {}
    for j, reply in enumerate(sentences):
        if not reply.speaker or not re.search(r"你|做出来", reply.text):
            continue
        for i in range(j-1, -1, -1):
            offer = sentences[i]
            distance = reply.segment_index - offer.segment_index
            if distance > 6:
                break
            if (0 < distance and is_person_label(offer.speaker) and reply.speaker != offer.speaker
                    and offered_task(offer.text)
                    and accepts_offer(reply.text, offer.text, offer.speaker)):
                accepted.add(i)
                replies[j] = offer
                break
    for index, s in enumerate(sentences):
        if index in accepted:
            continue
        prefix = PREFIX.match(s.text)
        body = s.text[prefix.end():] if prefix else s.text
        if not body.strip():
            body = s.text
        excerpt = body[:240]
        key = "本次会议主要讨论内容"
        if key not in overview or (DISCUSSION.search(body) and not DISCUSSION.search(overview[key].evidence[0].quote)):
            overview[key] = Claim(content=key + "：" + excerpt,
                                  evidence=[Quote(quote=excerpt, segment_index=s.segment_index)])
        for clause in assignment_clauses(body, CLAUSE_BREAK):
            clause = clause.strip()
            if not clause:
                continue
            owner, owner_state, raw, due_state = None, "unmentioned", None, "unmentioned"
            task = (ACTION.search(clause) or any(joint_assignments(clause))) and not NO_ACTION.search(clause)
            if DISCUSSION.search(clause) and not ASSIGNED.search(clause):
                task = False
            evidence = [Quote(quote=clause, segment_index=s.segment_index)]
            paired = index in replies and accepts_offer(clause, replies[index].text, replies[index].speaker)
            if paired:
                offer = replies[index]
                main = offered_task(offer.text)
                clause = main[OFFER.search(main).end():].strip() or clause
                evidence.insert(0, Quote(quote=offer.text, segment_index=offer.segment_index))
                owner, owner_state, task = offer.speaker, "explicit", True
            if deferred(clause) or re.match(r"^(?:谁来|由谁)负责", clause):
                kind = "question"
                # “今天先不定测试时间”直接给出未决对象，可省去之前的对话铺垫。
                delayed = re.search(r"(?:今天|目前|现在)(?:先)?不定([^，,。；;！？]+)[。；;！？]?$", clause)
                if delayed:
                    clause = delayed[1] + "待定"
                clause = re.sub(r"^(?:谁来|由谁)负责[，,]\s*(?:我们)?等", "负责人待", clause)
            elif NATURAL_DECISION.search(clause):
                kind = "conclusion"
            elif paired or (task and not (DECISION.search(clause) and not re.search(VERB, clause))):
                kind = "action_item"
                if not owner:
                    owner, owner_state = extract_owner(clause, s.speaker)
                due = DUE_PHRASE.search(body if paired else clause)
                if not due and paired:
                    due = DUE_PHRASE.search(clause)
                if due:
                    raw = due[0]
                    due_state = "tbd" if VAGUE.search(raw) else "explicit"
            elif DECISION.search(clause):
                kind = "conclusion"
            elif PENDING.search(clause):
                kind = "question"
            else:
                continue
            if kind == "question":
                clause = pending_question(clause)
            items.append(Candidate(content=clause, item_type=kind, owner=owner, owner_status=owner_state,
                                   due_date_raw=raw, due_date_status=due_state,
                                   evidence=evidence, confidence=72 if kind == "question" else 94))
            label = {"question": "其他重要信息", "conclusion": "核心结论概况", "action_item": "主要待办概况"}[kind]
            overview.setdefault(label, Claim(content=label + "：" + clause, evidence=evidence))
    if not overview:
        first = segments[0]
        overview["原文"] = Claim(content=first.text, evidence=[Quote(quote=first.text, segment_index=first.segment_index)])
    return Extraction(participants=participants, summary=list(overview.values()), items=items)
