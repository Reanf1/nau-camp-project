"""三个格式共享同一份已保存快照、列序和缺失值显示规则。"""
import re
from io import BytesIO
from itertools import zip_longest

from docx import Document
from openpyxl import Workbook

from .minutes_service import saved_for_export

ACTION_HEADERS = ("序号", "任务内容", "负责人", "截止时间", "状态", "来源定位", "原文依据摘录")
TEXT_HEADERS = ("序号", "内容", "来源定位", "原文依据摘录")
FORMATS = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "md": "text/markdown",
}
LABELS = {"tbd": "待确认", "unmentioned": "未提及"}


def evidence(refs):
    return ("；".join(f"原文 #{r.document_id} · 句 {r.segment_index+1} [{r.char_start},{r.char_end})" for r in refs),
            "；".join(r.quote for r in refs))


def item_row(item, index):
    if item.item_type != "action_item":
        return (index, item.content, *evidence(item.source_refs))
    owner = item.owner or LABELS.get(item.owner_status, "待确认")
    due = item.due_date.isoformat() if item.due_date else LABELS.get(item.due_date_status, "待确认")
    return (index, item.content, owner, due, item.status, *evidence(item.source_refs))


def sections(meeting, minutes):
    summary = [("会议主题", meeting.title), ("会议日期", str(meeting.meeting_date or "未提及")),
               ("参会人", "、".join(meeting.participants) or "未提及"), ("纪要版本", minutes.revision_no),
               ("摘要", minutes.summary)]
    location, quotes = evidence(minutes.summary_source_refs)
    yield "摘要", ("字段", "内容"), summary + [("来源定位", location), ("原文依据摘录", quotes)]
    for name, kind, items in (("已确定结论", "conclusion", minutes.conclusions), ("待确认议题", "question", minutes.questions),
                               ("行动项", "action_item", minutes.action_items)):
        rows = [item_row(item, n) for n, item in enumerate(items, 1)]
        review = [i for i in minutes.review_items if i.item_type == kind]
        if review:
            rows.append(("待核对区",))
            rows.extend(item_row(item, n) for n, item in enumerate(review, 1))
        yield name, ACTION_HEADERS if kind == "action_item" else TEXT_HEADERS, rows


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
