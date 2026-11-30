"""按 Unicode 码点定位和合并原文出处，所有返回的 quote 均来自绑定文档。"""
import unicodedata
from difflib import SequenceMatcher

from app.core.errors import AppError
from .transcript import PREFIX, sentence_spans


def folded(text):
    # 保留规范化字符到原始码点的位置，大小写折叠可能把一个字符展开为多个。
    chars, offsets = [], []
    for i, char in enumerate(text):
        for c in unicodedata.normalize("NFKC", char).casefold():
            if not (c.isspace() or unicodedata.category(c).startswith("P")):
                chars.append(c)
                offsets.append(i)
    return "".join(chars), offsets


def _positions(text, needle):
    start = text.find(needle)
    while start >= 0:
        yield start
        start = text.find(needle, start + 1)


class Grounder:
    def __init__(self, doc_id, text, segments):
        self.doc_id, self.text = doc_id, text
        self.segments = {s.segment_index: s for s in segments}
        self.normal = {}

    def sentences(self, ref, *, following=0):
        """返回覆盖引用的整句及可选的相邻后句，偏移量仍相对于该段。"""
        segment = self.segments[ref["segment_index"]]
        start, end = ref["char_start"] - segment.char_start, ref["char_end"] - segment.char_start
        for a, b in sentence_spans(segment.text):
            if b <= start:
                continue
            if a >= end:
                if not following:
                    break
                following -= 1
            yield a, b, segment.text[a:b]

    def turn_sentences(self, indices, *, reverse=False):
        """按给定段号遍历发言原句，允许向前查找最近的原话。"""
        for i in indices:
            segment = self.segments.get(i)
            if segment and segment.speaker:
                spans = sentence_spans(segment.text)
                for a, b in reversed(list(spans)) if reverse else spans:
                    yield segment, a, b, segment.text[a:b]

    def context(self, ref, task=None):
        return " ".join(sentence for _, _, sentence in self.sentences(ref))

    def reference(self, s, start, end, level):
        a, b = s.char_start + start, s.char_start + end
        quote = self.text[a:b]
        if start < 0 or end > len(s.text) or start >= end or s.text[start:end] != quote:
            return None
        return dict(document_id=self.doc_id, segment_index=s.segment_index, char_start=a, char_end=b,
                    quote=quote, match_level=level)

    @staticmethod
    def overlaps(refs, candidate):
        """只比较同段内实际重叠的引文，不使用展示用的合并区间。"""
        return any(r["segment_index"] == candidate["segment_index"] and r["char_start"] < candidate["char_end"]
                   and candidate["char_start"] < r["char_end"] for r in refs)

    def match(self, hint):
        region = list(self.segments.values()) if hint.segment_index is None else [self.segments.get(hint.segment_index)]
        region = [s for s in region if s is not None]
        query = hint.quote
        normalized, _ = folded(query)
        for level in ("exact", "normalized", "fuzzy"):
            hits = []
            for s in region:
                if level == "exact":
                    for p in _positions(s.text, query):
                        hits.append((s, p, p + len(query)))
                        if len(hits) > 1:
                            return None
                elif level == "normalized" and normalized:
                    if s.segment_index not in self.normal:
                        self.normal[s.segment_index] = folded(s.text)
                    body, offsets = self.normal[s.segment_index]
                    for p in _positions(body, normalized):
                        hits.append((s, offsets[p], offsets[p + len(normalized) - 1] + 1))
                        if len(hits) > 1:
                            return None
                elif level == "fuzzy" and len(normalized) >= 5:
                    for start, end in sentence_spans(s.text):
                        prefix = PREFIX.match(s.text[start:end])
                        start += prefix.end() if prefix else 0
                        body, offsets = folded(s.text[start:end])
                        # 用最长连续匹配估计局部窗口，在窗口内评估相似度。
                        # 命中后继续查同句余下部分，同一引文有两个位置时不猜。
                        cursor = 0
                        while len(body) - cursor >= len(normalized) * .72:
                            anchor = SequenceMatcher(None, normalized, body[cursor:], autojunk=False).find_longest_match()
                            if anchor.size < 2:
                                break
                            estimate = cursor + anchor.b - anchor.a
                            slack = max(1, len(normalized) // 6)
                            lo = max(cursor, estimate - slack)
                            hi = min(len(body), estimate + len(normalized) + slack)
                            blocks = SequenceMatcher(None, normalized, body[lo:hi], autojunk=False).get_matching_blocks()[:-1]
                            first, last = blocks[0], blocks[-1]
                            left = max(lo, lo + first.b - first.a)
                            right = min(hi, lo + last.b + len(normalized) - last.a)
                            if SequenceMatcher(None, normalized, body[left:right], autojunk=False).ratio() >= .86:
                                finish = start + offsets[right-1] + 1
                                if finish < end and query[-1] == s.text[finish]:
                                    finish += 1
                                hits.append((s, start + offsets[left], finish))
                                if len(hits) > 1:
                                    return None
                                cursor = right
                            else:
                                cursor += anchor.b + anchor.size
            if hits:
                return self.reference(*hits[0], level)
        return None

    def validate_manual(self, refs, anchor_target=None):
        checked = []
        for ref in refs:
            s = self.segments.get(ref.segment_index)
            if (ref.document_id != self.doc_id or s is None
                    or not s.char_start <= ref.char_start < ref.char_end <= s.char_end
                    or self.text[ref.char_start:ref.char_end] != ref.quote):
                raise AppError(422, 42212, "引用与该版原文或分句不一致，请重新选择")
            checked_ref = ref.model_dump()
            if anchor_target is not None and ref.anchor_texts is not None:
                checked_ref["anchor_texts"] = [t for t in ref.anchor_texts if t in anchor_target] or None
            checked.append(checked_ref)
        return checked


def merge_refs(refs, grounder=None, *, summary=None):
    """在同一组出处内合并区间；只有绑定原文可用时才能补齐区间间隙。"""
    merged = {}
    for ref in refs:
        values = ref.get("anchor_texts")
        values = values if isinstance(values, list) else []
        anchors = [a.strip() for a in values if isinstance(a, str) and a.strip() and (summary is None or a.strip() in summary)]
        if summary is not None and ref.get("anchor_texts") and not anchors:
            continue
        location = (ref["document_id"], ref["segment_index"])
        can_merge = grounder is not None and ref["document_id"] == grounder.doc_id
        if not can_merge:
            location += (ref["char_start"], ref["char_end"])
        entry = merged.setdefault(location, {**ref, "anchor_texts": None})
        # 合并区间后保留较弱的匹配等级，避免掩盖局部模糊匹配。
        levels = ("exact", "manual", "normalized", "fuzzy")
        entry["match_level"] = max(entry["match_level"], ref["match_level"], key=levels.index)
        if can_merge:
            entry["char_start"] = min(entry["char_start"], ref["char_start"])
            entry["char_end"] = max(entry["char_end"], ref["char_end"])
            entry["quote"] = grounder.text[entry["char_start"]:entry["char_end"]]
        if anchors:
            entry["anchor_texts"] = list(dict.fromkeys((entry["anchor_texts"] or []) + anchors))
    return list(merged.values())


def merge_summary_refs(refs, summary, grounder=None):
    return merge_refs(refs, grounder, summary=summary)
