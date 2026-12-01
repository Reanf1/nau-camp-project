"""逐字稿分段及共用的句内表述：保留原文坐标、识别否定和指派称谓。"""
import hashlib
import re
from dataclasses import dataclass

from app.core.errors import AppError

COLON_LABEL = re.compile(r"^(?!\d+\s*[:：])(?P<speaker>[\w·-]{1,32}(?: [A-Za-z\d_-]{1,24})?)\s*[:：](?!/)\s*")
# 冒号可引出说明或元数据。只有可能的署名才参与发言轮次和“你”的承接。
HAN = r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U000323af]"
LEAD_IN = r"注意|记住|提醒|比如|例如|补充|情况|问题|原因|结论|说明|重点|关键|方案|建议|不过|但是|另外|顺便|其实|首先|其次|最后|总结|举例|意思是|具体来说"
NON_SPEAKER = rf"(?:{HAN}{{5,}}|(?:{LEAD_IN}){HAN}*|(?:请|再|小|新|一个|有个|一点|几点|我的|这个)(?:{LEAD_IN}))"
PREFIX = re.compile(rf"^(?!{NON_SPEAKER}\s*[:：])" + COLON_LABEL.pattern.removeprefix("^"))
HEADER = re.compile(r"第.+(?:场|次|轮)会议.*|会议.*|(?:活动)?(?:时间|日期|形式|地点|背景|主题|议程|标题|参会人[员]?|记录人|备注|讨论内容|摘要|部门)|主持人名单")
SENTENCE = re.compile(r".+?(?:[。！？!?；;]+[”’」』\"]*|(?<!\d)\.(?=\s|$)|\.(?=\s+[A-Z]|$)|$)", re.M)


@dataclass(frozen=True)
class Slice:
    segment_index: int
    speaker: str | None
    text: str
    char_start: int
    char_end: int
    uncertain: bool = False


def is_header(text):
    prefix = COLON_LABEL.match(text)
    return bool(prefix and HEADER.fullmatch(prefix["speaker"]))


def previous_turn(segments, index):
    """只有标题可以跨过；中间有匿名发言时也不能继续猜测“你”的指向。"""
    while (segment := segments.get(index - 1)) is not None:
        if not is_header(segment.text):
            return segment
        index -= 1


def sentence_spans(text):
    """产生段内句子的相对码点坐标，供合并发言、局部匹配和模拟抽取复用。"""
    for match in SENTENCE.finditer(text):
        sentence = match[0].strip()
        if sentence:
            start = match.start() + len(match[0]) - len(match[0].lstrip())
            yield start, start + len(sentence)


def directive_sentences(quote):
    for a, b in sentence_spans(quote):
        yield from re.split(r"[，,](?=记住|注意|提醒)", quote[a:b])


def prepare(raw: str, limit: int):
    lines = []
    for line in raw.splitlines():
        line = re.sub(r"[^\S\n]+", " ", line).strip()
        prefix = PREFIX.match(line)
        if prefix and not is_header(line):
            rest = line[prefix.end():]
            while (again := PREFIX.match(rest)) and again["speaker"] == prefix["speaker"]:
                rest = rest[again.end():]
            line = line[:prefix.end()] + rest
        if line:
            lines.append(line)
    normalized = "\n".join(lines)
    if not normalized:
        raise AppError(422, 42210, "会议原文不能为空")
    if len(normalized) > limit:
        raise AppError(413, 41300, "会议原文超过字数上限", {"char_count": len(normalized), "limit": limit})
    bounds = []
    offset = 0
    speaker = None
    dialogue = any(PREFIX.match(line[a:b]) for line in lines if not is_header(line)
                   for a, b in sentence_spans(line))
    for line in lines:
        if is_header(line):
            bounds.append((None, offset, offset + len(line)))
            speaker = None
        else:
            for start, end in sentence_spans(line):
                if prefix := PREFIX.match(line[start:end]):
                    speaker = prefix["speaker"]
                # 对话中的无署名引言保留整行；纯记录仍按句细分。
                same_paragraph = dialogue and bounds and bounds[-1][1] >= offset
                if bounds and speaker == bounds[-1][0] and (speaker or same_paragraph):
                    bounds[-1] = (speaker, bounds[-1][1], offset + end)
                else:
                    bounds.append((speaker, offset + start, offset + end))
        offset += len(line) + 1
    segments = [Slice(i, name, normalized[start:end], start, end)
                for i, (name, start, end) in enumerate(bounds)]
    return normalized, hashlib.sha256(normalized.encode()).hexdigest(), segments


def shares_text(left, right, size=2):
    """两段文字是否共用连续字词，用于缩小查证范围，不推断同义词。"""
    a, b = left.casefold(), right.casefold()
    return any(a[i:i+size] in b for i in range(len(a)-size+1))


# 否定的作用域是被否决的具体动作。口语询问以及“批不下来”等原因描述不属于禁令。
DENIAL = re.compile(r"不同意(?!见)|未(?:通过|同意|批准)|不得|禁止|否决|取消|不要|不用|不再(?!调整)|"
                    r"不能|不可|不(?!再调整|变|同|止|少|低于|超过|限于|下来|上来|定|确定|仅|但|过|论|管|妨|是)|"
                    r"\b(?:not|never)\s+", re.I)
# 这些表述能佐证否定改写，但单纯描述现状并不等于禁止执行某项任务。
UNCHANGED = re.compile(r"(?:没有|并未|未|无|不再)(?:调整|改变|变动|变化)|保持不变|不变|维持原状|照旧")
WEAK_NEGATIVE = re.compile(r"没有|不是|并未|未(?!来|必)|无(?!论|疑)")
CLAUSE = re.compile(r"[，,。；;！？!?\n]+")


def loses_negation(claim, context):
    def parts(text):
        text = re.sub(r"(.)不\1", r"是否\1", text).replace("有没有", "是否有")
        text = text.replace("当成", "当作").replace("已经", "已").replace("的", "")
        previous = ""
        for part in CLAUSE.split(text):
            part = PREFIX.sub("", part).strip()
            if not part:
                continue
            state = UNCHANGED.search(part)
            if m := DENIAL.search(part):
                target = (part[m.end():] or part[:m.start()]).strip(" 。了")
                if target in ("做", "进行", "执行"):
                    target = re.sub(r"^(?:不过|但是|但)", "", part[:m.start()]) or target
                obj = re.sub(r"^(?:采用|做|开放|购买|承诺|举办|提供)", "", target)
                yield obj or target, "negative"
            elif state:
                # “日程没有调整”不能支撑“经费不变”；省略主语时承接上一个子句。
                topic = (part[:state.start()] + part[state.end():]).strip() or previous
                yield topic, "unchanged"
            elif m := WEAK_NEGATIVE.search(part):
                yield part[m.end():] or part[:m.start()], "negative"
            else:
                yield part, "positive"
            previous = part

    source = list(parts(context))
    targets = [target for target, kind in source if kind == "negative" and target]
    affirmative = [target for target, kind in source if kind == "positive"]
    stable = [topic for topic, kind in source if kind == "unchanged"]
    for wording, kind in parts(claim):
        if kind == "unchanged":
            if not any(not t or not wording or t == wording or shares_text(t, wording) for t in stable):
                return True
        elif kind == "negative":
            if any(target in wording or wording in target for target in targets):
                continue
            # 同一对象已有明确肯定原话时，不借用另一个对象的否定。
            if any(wording in t for t in affirmative) or not any(shares_text(wording, t) for t in targets):
                return True
        elif (re.search(r"调整|变更|改变|发生变化|上调|下调", wording) and any(shares_text(t, wording) for t in stable)
              and not any(wording in t for t in affirmative)):
            return True
        elif any(t in wording or wording in t for t in targets) and not any(wording in t for t in affirmative):
            return True
    return False


NAME = r"(?:(?:(?![你我])[\u3400-\u9fff]){2,4}?|[A-Z][\w-]*(?: [A-Z][a-z]+)?)"
NAMED_ASSIGNMENT = re.compile(
    rf"(?:由|交给|指派给)\s*(?P<assignee>{NAME})\s*(?:来负责|负责|"
    r"(?=来|先|出|做|在|于|联系|确认|整理|完成|跟进|制作|准备|提交|设计|绘制|撰写|协调|对接|更新|安排|核对|[。，；]|$))"
    rf"|(?:^|(?<=[，,：:；;。\s]))(?P<name>{NAME})你?\s*(?:来负责|负责)")


OWNER_SEPARATOR = r"(?:[、,，/]|和|与|及|跟|\band\b)"
JOINT_SEPARATOR = r"(?:[、/]|和|与|及|跟|\band\b)"
JOINT_PERSON = r"(?:(?:(?![和与及跟])[\u3400-\u9fff]){2,4}?|[A-Z][A-Za-z'-]*(?: [A-Z][a-z'-]+)?)"
JOINT_VERB = r"负责|跟进|测试?|核对|完成|准备|整理|处理|对接|确认|提交"
JOINT_MODE = r"(?:一起|共同|一块|协同|配合|合作|分别)"
RECIPIENT = r"(?:通知|告知|询问|征询|发给|抄送|转告|汇报给|问|联系)"
ASSIGN_TO = r"(?:由|请|交给|指派给|让)"
JOINT_LIST = re.compile(
    rf"(?:^|(?<=[，,。；;：:\s])|(?={ASSIGN_TO}))(?:(?:先|再|改)?{ASSIGN_TO})?\s*"
    rf"(?P<names>{JOINT_PERSON}(?:\s*{JOINT_SEPARATOR}\s*{JOINT_PERSON})+)\s*"
    rf"(?:{JOINT_MODE}|(?:来)?(?={JOINT_VERB})|(?i:will|to|own|must)\b)")
JOINT_PARTNER = re.compile(
    rf"(?:并)?(?:和|与|跟|同)\s*(?P<names>{JOINT_PERSON}(?:、{JOINT_PERSON})*)\s*{JOINT_MODE}")
JOINT_INVITE = re.compile(
    rf"(?:并)?(?:拉上|叫上|联合)\s*(?P<names>{JOINT_PERSON}(?:、{JOINT_PERSON})*)\s*(?:{JOINT_MODE}|(?={JOINT_VERB}))")
DENIED_ROLE = re.compile(
    rf"(?:不要|不必|不用|无需|不能|不得|不再|别|不(?=由))(?:再)?(?:叫上|拉上|安排|请|让|与|和|跟|由)\s*"
    rf"(?P<names>{JOINT_PERSON}(?:\s*{OWNER_SEPARATOR}\s*{JOINT_PERSON})*)"
    rf"(?=(?:来|{JOINT_MODE})?(?:{JOINT_VERB}|[，,。；;！]|$))[^，,。；;！但]*")
EN_NAME = r"[A-Z][A-Za-z'-]*(?: [A-Z][a-z'-]+)?"
EN_PARTNER = re.compile(rf"\b(?i:with)\s+(?P<names>{EN_NAME}(?:\s+(?i:and)\s+{EN_NAME})*)\b")


def split_owners(text):
    """公开字段仍为字符串，核对时按首次出现的顺序逐人处理。"""
    return list(dict.fromkeys(n.strip() for n in re.split(OWNER_SEPARATOR, text or "", flags=re.I) if n.strip()))


def joint_assignments(text):
    """只取协作句式中的执行人，普通并列宾语、收件人和否定指派不参与认领。"""
    matches = sorted((m for pattern in (JOINT_LIST, JOINT_PARTNER, JOINT_INVITE, EN_PARTNER) for m in pattern.finditer(text)),
                     key=lambda m: (m.start(), -m.end()))
    end = 0
    for m in matches:
        if m.start() < end:
            continue
        lead = re.split(r"[，,。；;.!?]", text[:m.start()])[-1]
        if re.search(r"不要|不用|不再|不必|无需|不能|不得|\b(?:not|never)\b", lead, re.I):
            continue
        if m.re in (JOINT_PARTNER, JOINT_INVITE) and re.search(RECIPIENT + JOINT_PERSON + r"$", lead):
            continue
        if m.re is EN_PARTNER and re.search(r"\b(?:shar(?:e|ing)|send|provide|inform|notify)\b", lead, re.I):
            continue
        names = split_owners(m["names"])
        if any(n.startswith(("你", "我", "由", "请")) or n.endswith(("你", "我"))
               or re.match(rf"(?:{JOINT_VERB}|{RECIPIENT})", n)
               or n in ("大家", "团队", "负责人", "没问题", "可以", "好的", "同意", "那就", "另外", "然后") for n in names):
            continue
        end = m.end()
        yield m, names


def assignment_clauses(text, separator):
    """分隔独立任务时保留联名主语中的顿号、逗号和 and。"""
    spans = [m.span("names") for m, _ in joint_assignments(text)]
    start = 0
    for match in separator.finditer(text):
        if not any(a <= match.start() < b for a, b in spans):
            yield text[start:match.start()]
            start = match.end()
    yield text[start:]


def joint_task(text):
    """提取共同执行人，去除协作称谓后用剩余的动作和对象核对内容。"""
    parts, people, end = [], [], 0
    for match, names in joint_assignments(text):
        parts.append(text[end:match.start()])
        people.extend(names)
        end = match.end()
    return "".join(parts) + text[end:], list(dict.fromkeys(people))


OFFER = re.compile(r"我(?:这边)?(?:可以(?:先|一起)?|先|来|负责)")
DEFER = re.compile(r"(?:今天|暂时|暂|先)先?不定|还?没(?:有)?(?:定|决定)|尚未(?:决定|确定)|待定|下次再(?:说|讨论)|不拍板|搁置|暂缓|未决定|not (?:yet )?(?:decided|approved)|no decision|defer", re.I)
DECISION = re.compile(r"决定|确定|达成一致|同意|确认|通过|拍板|敲定|定为|就按|一致采用|agreed|approved|decided|confirmed", re.I)
PROPOSAL = re.compile(r"提议|建议|要不要|我(?:这边)?可以|propos(?:e|ed)|suggest", re.I)
ROLE_PENDING = re.compile(r"(?:负责人|责任人|人选).{0,5}(?:待定|未定|待确认|没定)|谁来负责.{0,10}(?:再定|再安排)")


def deferred(text, accepted=False):
    # 待定的时间或人选不改变另已明确布置的任务。
    core = re.sub(r"(?:负责人|责任人|人选|时间|期限|日期)[：:为是 ]*(?:目前|现在|暂时|还|仍)?(?:待定|未定|待确认|尚未确定|还没定)", "", text)
    markers = list(DEFER.finditer(core))
    if markers:
        return not re.search(r"(?:最终|随后|已经?|一致)(?:决定|确定|通过)|就按|敲定", core[markers[-1].end():])
    return not accepted and bool(PROPOSAL.search(core)) and not bool(re.search(r"同意|就按|敲定|已决定", core))


def pending_question(text):
    """以候选概括表述未决事务，保留否定与“待场地确定后”等先决条件，不拼接括号尾缀。"""
    text = " ".join(PREFIX.sub("", text[a:b], count=1) for a, b in sentence_spans(text)).strip()
    text = re.sub(r"^(?:对|嗯|好的?)[，,]\s*", "", text)
    text = re.sub(r"^(?:(?:我(?:们)?|[\u3400-\u9fff]{2,3})?(?:提议|建议)|我(?:这边)?可以(?:先|一起)?)\s*", "是否", text)
    if not re.search(r"(?:留待|待|等)[^，,。；;]{1,24}(?:决定|敲定|拍板|确定)", text):
        text = re.sub(r"(?<![不未没待再后])(?<!没有)(?<![不未没][作做])(?<!没有[作做])"
                      r"(?:(?:会议|大家|我们)?(?:已经?|一致|正式)?(?:决定|敲定|拍板|确定)"
                      r"|(?:会议|大家|我们|已经?|一致|正式)通过|通过(?=了|[。；，]|$))了?"
                      r"(?!性|后|前|时(?!间)|才|再)", "", text).strip(" ，,")
    text = re.sub(r"\s*[（(]\s*(?:待确认|未确定|暂未确定|待定)\s*[）)]\s*[。；;]?$", "", text).strip(" ，,")
    if not text.strip("。！？;； "):
        return "相关事项待确认"
    return text


def excluded_actor(name, context):
    """核对完整引文上下文，避免截短出处把收件人或被排除者变成执行人。"""
    n = re.escape(name)
    return bool(ROLE_PENDING.search(context) or re.search(
        rf"(?:不是|并非|不由|{RECIPIENT})\s*{n}|{n}(?:不负责|不参与)", context))


def owner_supported(name, quotes, speaker=None):
    n = re.escape(name)
    if name.isascii():
        n = rf"(?<![A-Za-z'-]){n}(?![A-Za-z'-])"
    for quote in quotes:
        prefix = PREFIX.match(quote)
        body = DENIED_ROLE.sub("", PREFIX.sub("", quote))
        if excluded_actor(name, body):
            continue
        if any(name in names for _, names in joint_assignments(body)):
            return True
        if re.search(rf"(?:\bwith|\bto)\s*{n}|{n}\s*[,，]?\s*你(?:觉得|认为|能否|是否)", body, re.I):
            continue
        if re.search(rf"(?:由|交给|指派给|负责人[是为：: ]*){n}|{n}\s*[,，]?\s*你|{n}(?:这边|先|来|将|会|负责)|{n}\s+(?:will|to|must|owns?)\b", body, re.I):
            return True
        if re.match(n, body) and not re.search(r"觉得|认为|能否|是否|[？?]|的(?:意见|建议)", body):
            return True
        if name == (prefix["speaker"] if prefix else speaker) and not PROPOSAL.search(body):
            if re.search(r"我(?:来|负责|会|将|明天|本周|这周|下周|和|与|跟)|\bI(?: will|'ll| own)", body, re.I):
                return True
    return False
