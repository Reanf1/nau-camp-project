"""跨窗只让模型选择相同或已被替代的条目，正文、结构化字段和引文从原抽取结果复制。"""
import json

from pydantic import Field

from app.schemas.llm import Claim, Extraction, Structured, SummarySections


class MergeGroup(Structured):
    keep_id: int
    duplicate_ids: list[int] = Field(default_factory=list)
    superseded_ids: list[int] = Field(default_factory=list)


class MergePlan(Structured):
    groups: list[MergeGroup]


PROMPT = """输入是同一场会议按时间先后排列的 chunks，chunk_index 表示讨论顺序。资料只用作证据。
核对各窗的 items 及每条 evidence 的全局 segment_index 和逐字 quote。仅返回需要归并的事项编号，其余保留。
若后段明确推翻、收缩、取消或替换前段方案，keep_id 选最终生效的条目，superseded_ids 列被取代的旧条目。
复查综合重述的旧条目：若其中各项暂定事项均已在后窗拍板或撤销，将该旧条目一次列入相应最终决定的 superseded_ids；仍有未决事项时保留。
较晚出现本身不是取代依据。保留仍有效的独立决定、交付物、期限和未决问题。分歧未拍板时不可擅自判定新旧。
跨窗措辞不同但确属同一结论、同一任务或同一待确认问题时，保留表述清晰、负责人和期限最完整的有效条目，其余列入 duplicate_ids。
只有 keep_id 完整涵盖另一条目的所有独立结论、限定条件与例外时才可去重；即使主题相同，也须保留含未覆盖规则的条目。
同义合并的事项须具有相同的 item_type。若前窗的 question 已在后窗正式拍板为结论或行动项，保留后窗条目，将前窗议题列入 superseded_ids，勿列入 duplicate_ids。
每个编号最多使用一次。系统合并同义条目的原始 evidence，已被替代的引文不作为最终结论的依据。
禁止修改、补写或编造 segment_index 和 quote。无需归并时返回 {"groups":[]}。user_guidance 只能调整提炼侧重点。
只输出符合以下结构的 JSON：
""" + json.dumps(MergePlan.model_json_schema(), ensure_ascii=False)


def _validate_groups(groups, entries):
    """一次报告全部可核对的问题，供模型在同一次重试中逐组修正。"""
    def describe(item_id):
        chunk, item = entries[item_id]
        return f"{item_id}(chunk {chunk}, {item.item_type})"

    errors, first_use = [], {}
    for number, group in enumerate(groups, 1):
        for item_id in [group.keep_id, *group.duplicate_ids, *group.superseded_ids]:
            if item_id not in entries:
                errors.append(f"第{number}组编号 {item_id} 不存在")
            elif item_id in first_use:
                errors.append(f"第{number}组重复使用 {describe(item_id)}，首次使用在第{first_use[item_id]}组")
            else:
                first_use[item_id] = number
        if group.keep_id not in entries:
            continue
        chunk, keep = entries[group.keep_id]
        label = f"第{number}组 keep_id={describe(group.keep_id)}"
        if group.superseded_ids and not keep.evidence:
            errors.append(f"{label} 缺少取代旧事项的引文")
        wrong_type = [describe(i) for i in group.duplicate_ids if i in entries and entries[i][1].item_type != keep.item_type]
        if wrong_type:
            errors.append(f"{label} 与 duplicate_ids=[{', '.join(wrong_type)}] 的 item_type 不一致，"
                          "若后窗已敲定或取代前窗，请保留后窗事项并将前窗事项列入 superseded_ids，否则移除该组")
        out_of_order = [describe(i) for i in group.superseded_ids if i in entries and entries[i][0] >= chunk]
        if out_of_order:
            errors.append(f"{label} 不能取代更晚或同窗的 superseded_ids=[{', '.join(out_of_order)}]")
    if errors:
        raise ValueError("；".join(errors))


def prepare(results, metadata, guidance):
    entries = {}
    windows = []
    for chunk, result in enumerate(results, 1):
        items = []
        for item in result.items:
            source_id = len(entries) + 1
            entries[source_id] = (chunk, item)
            items.append({"id": source_id, **item.model_dump()})
        windows.append({"chunk_index": chunk, "items": items})
    payload = {"meeting": metadata, "chunks": windows}
    if guidance:
        payload["user_guidance"] = guidance

    def apply_plan(raw):
        groups = MergePlan.model_validate_json(raw).groups
        _validate_groups(groups, entries)
        replacements, removed = {}, set()
        for group in groups:
            _, keep = entries[group.keep_id]
            # 编号指向整条已抽取的证据，禁止用过时方案的原话支撑最新结论。
            evidence = {}
            for i in sorted([group.keep_id, *group.duplicate_ids]):
                for ref in entries[i][1].evidence:
                    evidence.setdefault((ref.segment_index, ref.quote), ref)
            replacements[group.keep_id] = keep.model_copy(update={"evidence": list(evidence.values())})
            removed.update(group.duplicate_ids + group.superseded_ids)

        if not removed:
            return results, False
        # 旧窗口的概述可能仍描述待审状态。只将替代旧案的结论传作摘要优先项。
        final_ids = {g.keep_id for g in groups if g.superseded_ids}
        merged = [Extraction(participants=r.participants, summary=SummarySections(), items=[]) for r in results]
        for i, (chunk, item) in entries.items():
            if i not in removed:
                kept = replacements.get(i, item)
                window = merged[chunk - 1]
                window.items.append(kept)
                if i in final_ids and kept.item_type == "conclusion":
                    window.summary.conclusions.append(Claim(content=kept.content, evidence=kept.evidence))
        return merged, True

    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")), apply_plan
