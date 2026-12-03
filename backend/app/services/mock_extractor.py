"""离线规则只从当前任务所在子句提取人名、日期和证据。"""
import re
from dataclasses import replace
from datetime import date

from app.schemas.api import MetadataExtractOut
from app.schemas.llm import Candidate, Claim, Extraction, Quote, SummarySections
from .datetime_parser import CLOCK, DUE_PHRASE, VAGUE, clock_value
from .transcript import (COLON_LABEL, HAN, HEADER, PREFIX, deferred, is_header, pending_question, previous_turn,
                         sentence_spans, split_owners)

# 离线模式依照发言中的指派、决定和待定措辞产生候选。
NAME = r"(?:[\u3400-\u9fff]{2,4}?|[A-Z][\w-]*(?: [A-Z][a-z]+)?)"
OFFER = re.compile(r"我(?:这边)?(?:可以(?:先|一起)?|先|来|负责)")
DECISION = re.compile(r"决定|确定|达成一致|同意|确认|通过|拍板|敲定|定为|就按|agreed|approved|decided|confirmed", re.I)
JOINT = re.compile(r"(?:由|请|^)([\u3400-\u9fff]{2,3}(?:[、和与及跟][\u3400-\u9fff]{2,3})+?)(?=一起|共同|负责)"
                   r"|(?:和|与|拉上)([\u3400-\u9fff]{2,3}?)(?=一起|共同|核对)"
                   r"|([A-Z][a-z]+ and [A-Z][a-z]+)(?= will)")
ACTION = re.compile(r"负责|跟进|行动项|待办|需要|请|提交|整理|完成|准备|协调|对接|更新|制作|撰写|发布|安排|交付|收集|发给|交给|确认一下|先出|联系|\b(?:will|must|needs? to|assigned to|action item|please|to do|prepare|submit|deliver)\b", re.I)
NO_ACTION = re.compile(r"(?:没有|暂无|无)(?:新增|安排|布置|任何|新的)*(?:待办|行动项|任务)|(?:不需要|不用|无需)|已(?:经)?(?:完成|提交|发布|整理)|(?:完成|提交|发布|整理|交付)了|\b(?:no action|no tasks?|already|completed|do not need)\b", re.I)
DISCUSSION = re.compile(r"同步|讨论|回顾|复盘|过一下|交流|谈到|分享|介绍|discuss(?:ed|ion)|reviewed|shared", re.I)
ASSIGNED = re.compile(r"由.{1,12}负责|(?:^|[，,；;：:\s])请|需要|必须|后续要|我来|\b(?:will|must|assigned|please)\b", re.I)
PENDING = re.compile(r"待确认|需讨论|待讨论|尚未|还没|是否|有分歧|卡点|open question|unresolved|undecided|[？?]", re.I)
NATURAL_DECISION = re.compile(r"(?:仅限|限于|优先|先按)|(?:只|仅)(?!是|有|要)[^，。；！？]*[一二两三四五六七八九十\d]")
VERB = r"(?:负责|跟进|提交|整理|完成|准备|协调|对接|更新|制作|撰写|交付|收集|发给|确认一下|联系|先出)"
CLAUSE_BREAK = re.compile(r"(?:[，,、]|同时|以及|\band\b)\s*(?!你|我)(?=(?:由|请)?" + NAME
                          + r"\s*(?:(?:将|会|来|需|须|在)?\s*" + VERB + r"|(?:will|must|owns?|to)\b|(?:"
                          + DUE_PHRASE.pattern + r")\s*" + VERB + r"))")
OWNER_TBD = re.compile(r"(?:负责人|责任人|人选|由谁|谁来)(?:还没定|[：:为是\s]*(?:尚未确定|待定|待确认|未定|另定))|owner (?:is )?tbd", re.I)


def extract_owner(body, speaker):
    lead, state = single_owner(body, speaker)
    if state == "tbd":
        return None, state
    joint = JOINT.search(body)
    partners = split_owners(next(p for p in joint.groups() if p)) if joint else []
    if partners and body.startswith(("我和", "我与")):
        lead = speaker
    if joint and joint.start() == 0 and partners:
        lead = partners[0]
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


ANONYMOUS_SPEAKER = re.compile(r"(?:说话人|发言人|speaker)[\s_-]*\d+", re.I)
ROSTER = re.compile(r"^(?:参会|出席|与会)(?:人员?(?:名单)?|名单)\s*[:：]\s*(.*)$")
# 仅在两侧均可能是姓名时用连词分隔，保留姓名内部的字和英文全名。
ROSTER_SEPARATOR = re.compile(rf"[、,，；;/]|(?<={HAN}{{2}})\s*和\s*(?={HAN}{{2}})|(?<={HAN})\s+(?={HAN})")


def is_person_label(name):
    return bool(name and len(name) <= 128 and not HEADER.fullmatch(name) and not re.search(r"会议|议程|背景|地点", name)
                and not ANONYMOUS_SPEAKER.fullmatch(name)
                and not re.fullmatch(r"主持人?|发言人|旁白|记录|总结|出席人[员]?|与会人[员]?|参会名单|[A-Z]", name, re.I))


def metadata_participants(text, segments, candidates):
    """有名单或发言轮次时，只采纳名单和行首署名；叙述稿保留原文核对。"""
    roster = []
    has_roster = False
    speakers = {s.speaker for s in segments if s.speaker}
    signed = set()
    for line in text.splitlines():
        if match := ROSTER.match(line):
            has_roster = True
            names = re.split(r"[。！？!?]", match[1], maxsplit=1)[0]
            for part in ROSTER_SEPARATOR.split(names):
                name = part.strip()
                if COLON_LABEL.match(name):
                    break  # 同行出现新的栏目标签时，当前名单已经结束。
                if name not in ("无", "暂无", "不详", "未知", "待定", "未列出"):
                    roster.append(name)
        # 分段器也能识别句中引语；名单校验只接受位于原文行首的署名。
        elif (prefix := PREFIX.match(line)) and prefix["speaker"] in speakers:
            signed.add(prefix["speaker"])
    names = [*roster, *(n for n in candidates if n in signed or (not speakers and not has_roster and n in text))]
    return list(dict.fromkeys(n for n in names if is_person_label(n)))


def mock_metadata(text, segments):
    """只采纳会议标题、时间行、开场说明或参会人名单，避免把任务期限当成开会时间。"""
    title, day, hour = None, None, None
    for line in text.splitlines():
        prefix = COLON_LABEL.match(line)
        label = prefix["speaker"] if prefix else ""
        value = line[prefix.end():].strip() if prefix else line
        if re.fullmatch(r"(?:会议)?(?:主题|名称|标题)|第.+(?:场|次)会议", label):
            title = title or value.rstrip("。")
        if not title:
            topic = re.search(r"(?:本次会议(?:的)?主题[是为]|今天(?:我们)?(?:主要)?讨论)[：: ]?([^，。；！？]+)", value)
            if topic:
                title = topic[1]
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
            hour = parsed
    return MetadataExtractOut(title=title[:255] if title else None, meeting_date=day, meeting_hour=hour,
                              participants=metadata_participants(text, segments, (s.speaker for s in segments if s.speaker)))


def mock_extract(segments):
    overview, items = SummarySections(), []
    participants = list(dict.fromkeys(s.speaker for s in segments if is_person_label(s.speaker)))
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
    accepted, replies = set(), {}
    for j, reply in enumerate(sentences):
        if not reply.speaker or not ("你" in reply.text or PREFIX.sub("", reply.text).startswith(("好", "行", "可以", "同意", "没问题"))):
            continue
        for i in range(j-1, -1, -1):
            offer = sentences[i]
            distance = reply.segment_index - offer.segment_index
            if distance > 3:
                break
            if (0 < distance and is_person_label(offer.speaker) and reply.speaker != offer.speaker
                    and OFFER.search(offer.text) and not deferred(reply.text)):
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
        if DISCUSSION.search(body) and not overview.discussion:
            overview.discussion.append(Claim(content=excerpt, evidence=[Quote(quote=excerpt, segment_index=s.segment_index)]))
        for clause in ([body] if JOINT.search(body) else CLAUSE_BREAK.split(body)):
            clause = clause.strip()
            if not clause:
                continue
            owner, owner_state, raw, due_state = None, "unmentioned", None, "unmentioned"
            task = (ACTION.search(clause) or JOINT.search(clause)) and not NO_ACTION.search(clause)
            if DISCUSSION.search(clause) and not ASSIGNED.search(clause):
                task = False
            direct = "你" in clause and not clause.endswith(("？", "?"))
            if direct and not NO_ACTION.search(clause):
                task = True
            evidence = [Quote(quote=clause, segment_index=s.segment_index)]
            paired = index in replies
            if paired:
                offer = replies[index]
                offer_text = OFFER.sub("", PREFIX.sub("", offer.text), count=1).strip(" 。")
                clause = offer_text or clause
                evidence.insert(0, Quote(quote=offer.text, segment_index=offer.segment_index))
                owner, owner_state, task = offer.speaker, "explicit", True
            if deferred(clause) or any(w in clause for w in ("提议", "建议", "我可以")) or re.match(r"^(?:谁来|由谁)负责", clause):
                kind = "question"
                # 保留明确推迟决定的对象，省去之前的对话铺垫。
                delayed = re.search(r"(?:今天|目前|现在)(?:先)?不定([^，,。；;！？]+)[。；;！？]?$", clause)
                if delayed:
                    clause = delayed[1] + "待定"
                clause = re.sub(r"^(?:谁来|由谁)负责[，,]\s*(?:我们)?等", "负责人待", clause)
            elif NATURAL_DECISION.search(clause) and not (
                paired or direct or "负责" in clause or OFFER.search(clause) or ASSIGNED.search(clause) or PENDING.search(clause)
            ):
                kind = "conclusion"
            elif paired or (task and not (DECISION.search(clause) and not re.search(VERB, clause))):
                kind = "action_item"
                if not owner:
                    owner, owner_state = extract_owner(clause, s.speaker)
                    if direct and owner_state == "unmentioned":
                        previous = previous_turn(turns, s.segment_index)
                        if previous and previous.speaker and previous.speaker != s.speaker:
                            owner, owner_state = previous.speaker, "explicit"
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
