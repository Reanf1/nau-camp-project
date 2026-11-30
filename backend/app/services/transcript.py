"""保留原话，按 Unicode 码点生成可以跨浏览器重放的坐标。"""
import hashlib
import re
from dataclasses import dataclass

from app.core.errors import AppError

PREFIX = re.compile(r"^(?!\d+\s*[:：])(?P<speaker>[\w·-]{1,32}(?: [A-Za-z\d_-]{1,24})?)\s*[:：](?!/)\s*")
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
    prefix = PREFIX.match(text)
    return bool(prefix and HEADER.fullmatch(prefix["speaker"]))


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
