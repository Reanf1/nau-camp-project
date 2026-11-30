"""离线规则只从当前任务所在子句提取人名、日期和证据。"""
import re

from app.schemas.llm import Candidate, Claim, Extraction, Quote
from .transcript import PREFIX
from .verifier import DECISION, DUE_PHRASE, VAGUE, deferred

ACTION = re.compile(r"负责|跟进|行动项|待办|需要|请|提交|整理|完成|准备|协调|对接|更新|制作|撰写|发布|安排|交付|收集|发给|交给|\b(?:will|must|needs? to|assigned to|action item|please|to do|prepare|submit|deliver)\b", re.I)
NO_ACTION = re.compile(r"(?:没有|暂无|无)(?:新增|安排|布置|任何|新的)*(?:待办|行动项|任务)|(?:不需要|不用|无需)|已(?:经)?(?:完成|提交|发布|整理)|(?:完成|提交|发布|整理|交付)了|\b(?:no action|no tasks?|already|completed|do not need)\b", re.I)
DISCUSSION = re.compile(r"同步|讨论|回顾|交流|谈到|分享|介绍|discuss(?:ed|ion)|reviewed|shared", re.I)
ASSIGNED = re.compile(r"由.{1,12}负责|请|需要|必须|后续要|我来|\b(?:will|must|assigned|please)\b", re.I)
PENDING = re.compile(r"待确认|需讨论|待讨论|尚未|还没|是否|有分歧|卡点|open question|unresolved|undecided|[？?]", re.I)
NAME = r"(?:[\u3400-\u9fff]{2,4}?|[A-Z][\w-]*(?: [A-Z][a-z]+)?)"
VERB = r"(?:负责|跟进|提交|整理|完成|准备|协调|对接|更新|制作|撰写|交付|收集|发给)"
CLAUSE_BREAK = re.compile(r"(?:[，,、]|同时|以及|\band\b)\s*(?=(?:由|请)?" + NAME
                          + r"\s*(?:(?:将|会|来|需|须|在)?\s*" + VERB + r"|(?:will|must|owns?|to)\b|(?:"
                          + DUE_PHRASE.pattern + r")\s*" + VERB + r"))")
OWNER_TBD = re.compile(r"(?:负责人|责任人|人选|由谁|谁来)(?:还没定|[：:为是\s]*(?:尚未确定|待定|待确认|未定|另定))|owner (?:is )?tbd", re.I)


def extract_owner(body, speaker):
    if OWNER_TBD.search(body):
        return None, "tbd"
    if re.search(r"我(?:来|负责|会|将|明天|下周)|\bI(?: will|'ll| own)\b", body, re.I) and speaker:
        return speaker, "explicit"
    for pattern in (
        r"(?:由|交给|指派给|请|负责人[：:是为\s]+)\s*(" + NAME + r")(?=\s*(?:来|将|会|在|于|" + VERB + r"|[,，。；;]|$))",
        r"(?:^|[，,:：]\s*)(" + NAME + r")\s*(?:来|将|会|须|需)?\s*(?:" + DUE_PHRASE.pattern + r")?\s*" + VERB,
        r"\b([A-Z][\w-]*(?: [A-Z][a-z]+)?)\s+(?:will|must|owns?|to|is assigned)\b",
        r"(?i:assigned to|owner\s*[:=])\s*([A-Z][\w-]*)",
    ):
        match = re.search(pattern, body)
        if match:
            name = match[1]
            if not DUE_PHRASE.search(name) and name not in ("需要", "本周", "下周", "任务", "计划", "必须", "请大家", "大家"):
                return name, "explicit"
    return None, "unmentioned"


def mock_extract(segments):
    summaries, items = [], []
    for s in segments:
        prefix = PREFIX.match(s.text)
        body = s.text[prefix.end():] if prefix else s.text
        if not body.strip():
            body = s.text
        if len(summaries) < 5:
            excerpt = body[:240]
            summaries.append(Claim(content=excerpt, evidence=[Quote(quote=excerpt, segment_index=s.segment_index)]))
        for clause in CLAUSE_BREAK.split(body):
            clause = clause.strip()
            if not clause:
                continue
            owner, owner_state, raw, due_state = None, "unmentioned", None, "unmentioned"
            task = ACTION.search(clause) and not NO_ACTION.search(clause)
            if DISCUSSION.search(clause) and not ASSIGNED.search(clause):
                task = False
            if deferred(clause):
                kind = "question"
            elif task and not (DECISION.search(clause) and not re.search(VERB, clause)):
                kind = "action_item"
                owner, owner_state = extract_owner(clause, s.speaker)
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
            items.append(Candidate(content=clause, item_type=kind, owner=owner, owner_status=owner_state,
                                   due_date_raw=raw, due_date_status=due_state,
                                   evidence=[Quote(quote=clause, segment_index=s.segment_index)]))
    return Extraction(summary=summaries, items=items)
