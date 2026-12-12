"""逐字稿分段及共用的句内表述：保留原文坐标、识别否定和指派称谓。"""
import hashlib
import re
from dataclasses import dataclass, replace

from app.core.errors import AppError

COLON_LABEL = re.compile(r"^(?!\d+\s*[:：])(?P<speaker>[\w·-]{1,32}(?: [A-Za-z\d_-]{1,24})?)\s*[:：](?!/)\s*")
# 冒号可引出说明或元数据。只有可能的署名才参与发言轮次和“你”的承接。
HAN = r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U000323af]"
LEAD_IN = r"注意|记住|提醒|比如|例如|补充|情况|问题|原因|结论|说明|重点|关键|方案|建议|不过|但是|另外|顺便|其实|首先|其次|最后|总结|举例|意思是|具体来说"
NON_SPEAKER = rf"(?:{HAN}{{5,}}|(?:{LEAD_IN}){HAN}*|(?:请|再|小|新|一个|有个|一点|几点|我的|这个)(?:{LEAD_IN}))"
PREFIX = re.compile(rf"^(?!{NON_SPEAKER}\s*[:：])" + COLON_LABEL.pattern.removeprefix("^"))
HEADER = re.compile(rf"第.+(?:场|次|轮).*会议.*|会议.*|{HAN}{{0,8}}(?:时间|日期|形式|地点|背景|主题|议程|标题)|(?:参会|出席|与会|请假|缺席|未到场|未参会)(?:人员?)?(?:名单)?|记录人|备注|讨论内容|摘要|部门|主持人名单")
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


ANONYMOUS_SPEAKER = re.compile(r"(?:说话人|发言人|speaker)[\s_-]*\d+", re.I)
ROSTER = re.compile(r"^(?:参会|出席|与会)(?:人员?(?:名单)?|名单)\s*[:：]\s*(.*)$")
# 仅在两侧均可能是姓名时用连词分隔，保留姓名内部的字和英文全名。
ROSTER_SEPARATOR = re.compile(rf"[、,，；;/]|(?<={HAN}{{2}})\s*和\s*(?={HAN}{{2}})|(?<={HAN})\s+(?={HAN})")


ABSENCE = r"(?:请假|缺席|未到场|没(?:有)?来|未参会|未(?:能)?出席|(?:未(?:能)?|没(?:有)?)参加(?:本次)?会议)"
ABSENT_NOTE = re.compile(rf"[（(][^()（）]*{ABSENCE}[^()（）]*[）)]$")
ABSENT_LIST = re.compile(rf"{ABSENCE}(?:人员?)?(?:名单)?\s*[:：]\s*([^。！？；;\n]*)")
ATTENDANCE_TIME = re.compile(r"昨天|昨日|上次|上周|上回|前次|之前|今天|本次|这次")
CLAUSE = re.compile(r"[，,。；;！？!?\n]+")


def is_person_label(name):
    return bool(name and len(name) <= 128 and not HEADER.fullmatch(name) and not re.search(rf"会议|议程|背景|地点|{ABSENCE}", name)
                and not ANONYMOUS_SPEAKER.fullmatch(name)
                and not re.fullmatch(r"主持人?|发言人|旁白|记录|总结|出席人[员]?|与会人[员]?|参会名单|[A-Z]", name, re.I))


def _current_clause(part):
    # “昨日通知本次缺席”和“缺席了昨日例会”按最后一个时间指向区分。
    times = ATTENDANCE_TIME.findall(part)
    return not times or times[-1] in ("今天", "本次", "这次")


def metadata_participants(text, segments, candidates=(), *, supplied=()):
    """分段器允许句中换人，参会证据仅采信真实行首、抬头名单和明确的出席陈述。"""
    roster, signed, absent = [], [], set()
    speakers = {s.speaker for s in segments if s.speaker}
    previous = ""
    for line in text.splitlines():
        if match := ROSTER.match(line):
            names = re.split(r"[。！？!?]", match[1], maxsplit=1)[0]
            for part in ROSTER_SEPARATOR.split(names):
                name = part.strip()
                if COLON_LABEL.match(name):
                    break
                if note := ABSENT_NOTE.search(name):
                    name = name[:note.start()].strip()
                    if _current_clause(note[0]):
                        absent.add(name)
                        continue
                if name not in ("无", "暂无", "不详", "未知", "待定", "未列出"):
                    roster.append(name)
        elif (prefix := PREFIX.match(line)) and prefix["speaker"] in speakers:
            # 明确代读后紧跟的署名是邮件作者，不能作为本人在场的证据。
            name = prefix["speaker"]
            if not (name in previous and re.search(r"代读|(?:我|下面)[读念]", previous)):
                signed.append(name)
        previous = line
    if not speakers and not roster:
        signed.extend(n for n in candidates if n and re.search(
            rf"{re.escape(n)}\s*(?:参加|参会|出席|到场)", text))
    names = [n for n in dict.fromkeys([*roster, *signed, *supplied]) if is_person_label(n)]
    if not re.search(ABSENCE, text):
        return names
    # 去掉往次会议的分句，保留分隔符，避免把相邻人名拼在一起。
    current = "".join(part for part in re.split(f"({CLAUSE.pattern})", text) if _current_clause(part))
    absent.update(part.strip() for m in ABSENT_LIST.finditer(current) for part in ROSTER_SEPARATOR.split(m[1]))
    # “甲、乙均缺席”等并列主语共用出席状态，不能把句首转述人的署名算入其中。
    for match in re.finditer(rf"([^：:，,。；;！？\n]{{1,128}}?)(?:均|都){ABSENCE}", current):
        absent.update(part.strip() for part in ROSTER_SEPARATOR.split(match[1]))
    present = set(roster).intersection(signed)
    # 名单尾部的姓名不能跨行匹配下一行的“缺席人员”标题。
    return [n for n in names if n not in absent and (n in present or not re.search(
        rf"{re.escape(n)}[ \t]*[（(]?(?:今天|本次会议|本次|这次)?(?:因[^，,。；;：:\n]{{1,8}}|已|临时|有事|未能)?{ABSENCE}", current))]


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


def prepare(raw: str, limit: int):
    lines = []
    for line in raw.splitlines():
        line = " ".join(line.split())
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


def prepare_proof(raw, speaker_map, uncertain_segments, limit):
    """先替换署名再分段，存疑段号对应最终校对稿。"""
    lines = []
    for line in raw.splitlines(keepends=True):
        content = line.lstrip(" \t")
        prefix = COLON_LABEL.match(content.rstrip("\r\n"))
        if prefix and prefix["speaker"] in speaker_map:
            start = len(line) - len(content)
            line = line[:start] + speaker_map[prefix["speaker"]] + "：" + content[prefix.end():]
        lines.append(line)
    text = "".join(lines)
    normalized, digest, spans = prepare(text, limit)
    uncertain = set(uncertain_segments)
    if uncertain - {s.segment_index for s in spans}:
        raise AppError(422, 42213, "存疑段号不属于校对后的原文")
    spans = [replace(s, uncertain=s.segment_index in uncertain) for s in spans]
    return text, (normalized, digest, spans)


def shares_text(left, right, size=2):
    """两段文字是否共用连续字词，用于缩小查证范围，不推断同义词。"""
    a, b = left.casefold(), right.casefold()
    return any(a[i:i+size] in b for i in range(len(a)-size+1))


# 只核对明确的否定、延期和字段待定。肯定句的措辞和任务分类交给模型。
DEFER = re.compile(r"(?:今天|暂时|暂|先)先?不定|暂缓|搁置|不拍板|尚未确定|(?:不|未|没有|没)[做作]?决定|再决定|留待[^，,。；;]*确定|下次再讨论|待定|no decision|deferred", re.I)
FIELD_PENDING = re.compile(r"(负责人|责任人|人选|时间|日期|期限)[：: 为是]*(?:目前|暂时|尚|还)?(?:待定|未定|待确认|尚未确定|没定)")
# 否定作用于原文里的谓词，无需枚举具体行业的动作；连接词和固定副词单独排除。
NEGATIVE = re.compile(rf"不同意|没有同意|未通过|未批准|禁止|不得|取消|否决|不要|不用|不能|不是|还没有|没有|不(?!仅|但|过|妨|同|论|管|时|久|断|错)(?={HAN})|未(?!来|免)(?={HAN})|\b(?:not|never)\b", re.I)
STABLE = ("没有调整", "未调整", "不再调整", "不变", "照旧")


def deferred(text):
    core = FIELD_PENDING.sub("", text)
    # 同一句先讨论未定方案、随后明确拍板时，以后面的决定为准。
    marker = list(DEFER.finditer(core))
    return bool(marker and not core[marker[-1].end():].startswith(("，最终决定", "，随后决定", "，就按")))


def loses_negation(claim, context):
    """核对同一对象的明确否定，不把另一子句里的禁令套到整段。"""
    def parts(text):
        text = text.replace("的", "").replace("当成", "当作").replace("已经", "已").replace("有没有", "是否有")
        previous = ""
        for clause in CLAUSE.split(text):
            part = PREFIX.sub("", clause).strip()
            if not part:
                continue
            stable = next((word for word in STABLE if word in part), None)
            if stable:
                yield "stable", part.replace(stable, "").strip() or previous
            elif m := NEGATIVE.search(part):
                # “愿不愿意”是在询问意向；重复的动词本身没有被否定。
                if m[0].startswith("不") and m.start() and part[m.start()-1] == part[m.start()+1:m.start()+2]:
                    yield "positive", part
                else:
                    target = part[m.end():].strip("了 ") or part[:m.start()]
                    for verb in ("采用", "购买", "做", "提供"):
                        target = target.removeprefix(verb) or target
                    yield "negative", target
            else:
                yield "positive", part
            previous = part

    source = list(parts(context))
    for polarity, obj in parts(claim):
        if not obj or (polarity, obj) in source:
            continue
        same = [s for p, s in source if p == polarity]
        if polarity == "positive":
            if any(obj in s for s in same):
                continue
            if any(p == "negative" and s and (s in obj or obj in s) for p, s in source):
                return True
            if "调整" in obj and any(p == "stable" and shares_text(s, obj) for p, s in source):
                return True
        elif any(obj in s for p, s in source if p == "positive"):
            return True
        elif polarity == "negative":
            # 引文本身已明确否定或维持原状时，允许同义转述使用不同的连续字词。
            if not any(p in ("negative", "stable") for p, _ in source):
                return True
        elif not any(shares_text(s, obj) for s in same):
            return True
    return False


def split_owners(text):
    """保持模型列出的顺序，逐个人名核对出处。"""
    return list(dict.fromkeys(n.strip() for n in re.split(r"[、,，/和与及跟]|\band\b", text or "", flags=re.I) if n.strip()))


def pending_question(text):
    """去掉署名、肯定式模板前缀和重复状态尾缀，保留原有否定与先决条件。"""
    text = " ".join(PREFIX.sub("", text[a:b], count=1) for a, b in sentence_spans(text)).strip()
    for prefix in ("会议一致", "会议已", "会议", "大家一致", "我们一致", ""):
        for decision in ("决定", "确定", "敲定", "拍板", "通过"):
            if text.startswith(prefix + decision):
                text = text[len(prefix + decision):].removeprefix("了").strip()
                break
    for status in ("待确认", "未确定", "暂未确定", "待定"):
        for suffix in (f"（{status}）", f"({status})"):
            if text.rstrip("。；; ").endswith(suffix):
                return text.rstrip("。；; ").removesuffix(suffix).rstrip() or "相关事项待确认"
    return text or "相关事项待确认"
