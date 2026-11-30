"""三个格式共享同一份已保存快照、列序和缺失值显示规则。"""
import re
from io import BytesIO
from itertools import zip_longest

from docx import Document
from openpyxl import Workbook

from .minutes_service import saved_for_export

DETAIL_HEADERS = ("置信度", "确认方式", "来源定位", "原文依据摘录")
ACTION_HEADERS = ("序号", "任务内容", "负责人", "截止时间", "状态", *DETAIL_HEADERS)
TEXT_HEADERS = ("序号", "内容", *DETAIL_HEADERS)
PENDING_HEADERS = ("序号", "内容", "类型", "负责人", "截止时间", "状态", *DETAIL_HEADERS)
CONFIRMATION = {"ai_confirmed": "AI确认", "manual_confirmed": "人工确认", "unconfirmed": "待确认"}
KINDS = {"conclusion": "待确认结论", "question": "待确认议题", "action_item": "待确认行动项"}
FORMATS = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "md": "text/markdown",
}
LABELS = {"tbd": "待确认", "unmentioned": "未提及"}


def evidence(refs):
    return ("；".join(f"原文 #{r.document_id} · 句 {r.segment_index+1} [{r.char_start},{r.char_end})" for r in refs),
            "；".join(r.quote for r in refs))


def item_row(item, index, pending):
    fields = [index, item.content]
    if pending:
        fields.append(KINDS[item.item_type])
    if item.item_type == "action_item":
        fields.extend([item.owner or LABELS.get(item.owner_status, "待确认"), item.due_time_display or "未提及", item.status])
    elif pending:
        fields.extend(["", "", ""])
    return (*fields, f"{item.confidence}%", CONFIRMATION[item.confirmation_source], *evidence(item.source_refs))


def sections(meeting, minutes):
    summary = [("会议主题", meeting.title), ("会议时间", f"{meeting.meeting_date} {meeting.meeting_hour}"),
               ("参会人", "、".join(meeting.participants) or "未提及"), ("纪要版本", minutes.revision_no),
               ("摘要", minutes.summary)]
    location, quotes = evidence(minutes.summary_source_refs)
    yield "摘要", ("字段", "内容"), summary + [("来源定位", location), ("原文依据摘录", quotes)]
    for name, headers, items in (("已确定结论", TEXT_HEADERS, minutes.conclusions),
                                 ("待确认事项", PENDING_HEADERS, minutes.pending_items),
                                 ("行动项", ACTION_HEADERS, minutes.action_items)):
        yield name, headers, [item_row(item, n, name == "待确认事项") for n, item in enumerate(items, 1)]


def xml_safe(value):
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", str(value))


def markdown_cell(value):
    return str(value).replace("\\", "\\\\").replace("|", "\\|").replace("\r", "").replace("\n", "<br>")


def excel_rows(row):
    """Excel 单元格最多 32767 个字符。超长原话按行续写，保留全部码点。"""
    columns = []
    for value in row:
        if isinstance(value, int):
            columns.append([value])
        else:
            value = xml_safe(value)
            if len(value.encode("utf-16-le")) <= 2 * 32767:
                columns.append([value])
            else:
                columns.append([value[i:i+16000] for i in range(0, len(value), 16000)])
    return zip_longest(*columns)


def render(db, minutes_id, fmt):
    meeting, minutes = saved_for_export(db, minutes_id)
    tables = sections(meeting, minutes)
    if fmt == "md":
        lines = [f"# {markdown_cell(meeting.title)}", ""]
        for heading, headers, rows in tables:
            lines.extend([f"## {heading}", "", "| " + " | ".join(headers) + " |",
                          "| " + " | ".join("---" for _ in headers) + " |"])
            for row in rows:
                cells = [markdown_cell(c) for c in row] + [""] * (len(headers)-len(row))
                lines.append("| " + " | ".join(cells) + " |")
            lines.append("")
        return "\n".join(lines).encode()
    stream = BytesIO()
    if fmt == "xlsx":
        book = Workbook()
        book.remove(book.active)
        for heading, headers, rows in tables:
            sheet = book.create_sheet(heading)
            row_number = 1
            for row in (headers, *rows):
                for values in excel_rows(row):
                    for column, value in enumerate(values, 1):
                        cell = sheet.cell(row_number, column, value)
                        # 显式写为文本，会议原话中的等号不能变成 Excel 公式。
                        if isinstance(value, str):
                            cell.data_type = "s"
                    row_number += 1
            sheet.freeze_panes = "A2"
        book.save(stream)
    else:
        document = Document()
        document.add_heading(xml_safe(meeting.title), 0)
        for heading, headers, rows in tables:
            document.add_heading(heading, 1)
            table = document.add_table(rows=0, cols=len(headers))
            table.style = "Table Grid"
            for row in (headers, *rows):
                cells = table.add_row().cells
                for c, value in zip(cells, row):
                    c.text = xml_safe(value)
        document.save(stream)
    return stream.getvalue()
