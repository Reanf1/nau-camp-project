"""保留原话，按 Unicode 码点生成可以跨浏览器重放的坐标。"""
import hashlib
import re
from dataclasses import dataclass

from app.core.errors import AppError

PREFIX = re.compile(r"^(?P<speaker>[\w·-]{1,32}(?: [A-Za-z\d_-]{1,24})?)\s*[:：](?![/\d])\s*")
SENTENCE = re.compile(r".+?(?:[。！？!?；;]+[”’」』\"]*|(?<!\d)\.(?=\s|$)|\.(?=\s+[A-Z]|$)|$)")


@dataclass(frozen=True)
class Slice:
    segment_index: int
    speaker: str | None
    text: str
    char_start: int
    char_end: int
    uncertain: bool = False


def prepare(raw: str, limit: int):
    lines = []
    for line in raw.splitlines():
        line = re.sub(r"[^\S\n]+", " ", line).strip()
        prefix = PREFIX.match(line)
        if prefix:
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
    segments = []
    offset = 0
    for line in lines:
        speaker = None
        for match in SENTENCE.finditer(line):
            text = match[0].strip()
            if not text:
                continue
            start = offset + match.start() + len(match[0]) - len(match[0].lstrip())
            if prefix := PREFIX.match(text):
                speaker = prefix["speaker"]
            segments.append(Slice(len(segments), speaker, text, start, start + len(text)))
        offset += len(line) + 1
    return normalized, hashlib.sha256(normalized.encode()).hexdigest(), segments
