"""从同一份保存稿生成适合阅读的纪要，以及可筛选的表格明细。"""
import re
import unicodedata
from io import BytesIO
from itertools import zip_longest

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .minutes_service import saved_for_export

FORMATS = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "md": "text/markdown",
}
CONFIRMATION = {"ai_confirmed": "AI确认", "manual_confirmed": "人工确认", "unconfirmed": "待确认"}
KINDS = {"conclusion": "待确认结论", "question": "待确认议题", "action_item": "待确认行动项"}
MISSING = {"tbd": "待确认", "unmentioned": "未提及"}
STATUS = {"open": "未完成", "in_progress": "进行中", "done": "已完成", "cancelled": "已取消"}
HEADINGS = ("一、会议摘要", "二、已确定结论", "三、行动项清单", "四、待确认事项")
SUMMARY_HEADING = re.compile(r"^(本次会议主要讨论|核心结论(?:概况)?|行动待办|其他重要信息)(?:[（(][^）)]*[）)])?\s*[：:]\s*(.*)")
ACTION_HEADERS = ("序号", "任务内容", "负责人", "截止时间", "状态", "置信度", "确认方式", "来源段号", "原文依据摘录")
FOREST, MINT, LINE = "073E32", "E2F0EA", "CBDAD2"
FONT = "微软雅黑"


def download_name(meeting, fmt):
    title = re.sub(r'[/\\:*?"<>|\x00-\x1f\x7f-\x9f]', " ", meeting.title)
    # 按字节截断以适应文件系统的长度限制，丢弃末尾不完整的 Unicode 字符。
    title = " ".join(title.split()).encode("utf-8")[:220].decode("utf-8", "ignore").strip(" .")
    return f"{meeting.meeting_date}_{title or '会议纪要'}.{fmt}"


def xml_safe(value):
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", str(value))


def summary_sections(summary):
    """只去掉摘要开头的元信息；人工摘要和栏目内部的换行照常保留。"""
    sections = []
    label, lines = "", []
    for line in summary.splitlines():
        if not label and not lines and (not line.strip() or re.match(r"^\s*会议(?:主题|时间)\s*[：:]", line)):
            continue
        heading = SUMMARY_HEADING.match(line.strip())
        if heading:
            if label or lines:
                sections.append((label, "\n".join(lines).strip()))
            label, lines = heading[1].removesuffix("概况"), [heading[2]]
        else:
            lines.append(line)
    if label or lines:
        sections.append((label, "\n".join(lines).strip()))
    return sections


def location(refs):
    numbers = sorted({r.segment_index + 1 for r in refs})
    return "第 " + "、".join(map(str, numbers)) + " 段" if numbers else "无"


def assignment(item):
    owner = item.owner or MISSING.get(item.owner_status, "待确认")
    due = item.due_time_display or item.due_date or item.due_date_raw or MISSING.get(item.due_date_status, "待确认")
    return owner, str(due), STATUS.get(item.status, item.status)


def confirmation(item):
    return f"{CONFIRMATION[item.confirmation_source]} · 置信度 {item.confidence}%"


def md_inline(value):
    # 会议正文按文本处理，竖线、链接和标记字符不能改变导出的表格或列表结构。
    value = " ".join(xml_safe(value).splitlines()).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return re.sub(r"([\\|`*_\[\]~])", r"\\\1", value)


def markdown(meeting, minutes, meta, summary):
    lines = ["# " + md_inline(meeting.title), ""]
    lines.extend(f"- {label}：{md_inline(value)}" for label, value in meta)
    lines.extend(["", "## " + HEADINGS[0], ""])
    for label, body in summary:
        parts = body.splitlines() or [""]
        lines.append("- " + (f"**{label}**：" if label else "") + md_inline(parts[0]))
        lines.extend("  " + md_inline(part) if part else "" for part in parts[1:])
    lines.extend(["", "参考出处：" + location(minutes.summary_source_refs)])

    def cards(heading, items, pending=False):
        lines.extend(["", "## " + heading, ""])
        for n, item in enumerate(items, 1):
            label = f"【{KINDS[item.item_type]}】" if pending else ""
            lines.extend([f"{n}. {label}{md_inline(item.content)}", ""])
            if pending and item.item_type == "action_item":
                owner, due, status = assignment(item)
                lines.extend([f"   负责人：{md_inline(owner)} · 截止时间：{md_inline(due)} · 状态：{md_inline(status)}", ""])
            lines.extend([f"   {confirmation(item)} · 出处：{location(item.source_refs)}", ""])
            for ref in item.source_refs:
                quote_lines = ("原文依据：「" + ref.quote + "」").splitlines()
                lines.extend("   > " + md_inline(part) for part in quote_lines)
                lines.append("")
        if not items:
            lines.append("暂无。")

    cards(HEADINGS[1], minutes.conclusions)
    lines.extend(["", "## " + HEADINGS[2], "", "| 序号 | 任务内容 | 负责人 | 截止时间 | 状态 | 确认与出处 |",
                  "| --- | --- | --- | --- | --- | --- |"])
    for n, item in enumerate(minutes.action_items, 1):
        row = (n, item.content, *assignment(item), confirmation(item) + " · " + location(item.source_refs))
        lines.append("| " + " | ".join(md_inline(v) for v in row) + " |")
    for n, item in enumerate(minutes.action_items, 1):
        for ref in item.source_refs:
            lines.extend(["", f"- 行动项 {n} 原文依据：「{md_inline(ref.quote)}」"])
    cards(HEADINGS[3], minutes.pending_items, pending=True)
    return ("\n".join(lines).rstrip() + "\n").encode()


def word_element(parent, tag, *, before=(), **attributes):
    element = OxmlElement("w:" + tag)
    for key, value in attributes.items():
        element.set(qn("w:" + key), str(value))
    if before:
        parent.insert_element_before(element, *before)
    else:
        parent.append(element)
    return element


def word_table(document, rows, widths, *, header=False):
    table = document.add_table(rows=0, cols=len(widths))
    table.autofit = False
    for column, width in zip(table.columns, widths):
        column.width = Cm(width)
    props = table._tbl.tblPr
    # 同时指定整表、表格网格与单元格宽度，Word/WPS 可按相同版心布局。
    preferred = props.find(qn("w:tblW"))
    preferred.set(qn("w:w"), str(Cm(sum(widths)).twips))
    preferred.set(qn("w:type"), "dxa")
    borders = word_element(props, "tblBorders", before=("w:tblLayout", "w:tblLook"))
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        word_element(borders, edge, val="single", sz="4", color=LINE)
    margins = word_element(props, "tblCellMar", before=("w:tblLook",))
    for edge in ("top", "left", "bottom", "right"):
        word_element(margins, edge, w=52 if edge in ("top", "bottom") else 75, type="dxa")
    for i, values in enumerate(rows):
        row = table.add_row()
        if header and i == 0:
            word_element(row._tr.get_or_add_trPr(), "tblHeader", val="true")
        for j, (cell, value, width) in enumerate(zip(row.cells, values, widths)):
            cell.width = Cm(width)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            emphasis = (header and i == 0) or (not header and j == 0)
            if emphasis:
                word_element(cell._tc.get_or_add_tcPr(), "shd", before=("w:vAlign",), val="clear", fill=MINT)
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(1)
            run = p.add_run(xml_safe(value))
            run.font.size, run.bold = Pt(10), emphasis
            if emphasis:
                run.font.color.rgb = RGBColor.from_string(FOREST)


def word(meeting, minutes, meta, summary):
    document = Document()
    page = document.sections[0]
    page.page_width, page.page_height = Cm(21), Cm(29.7)
    page.left_margin = page.right_margin = Cm(1.8)
    page.top_margin = page.bottom_margin = Cm(2)
    for name, size in (("Normal", 11), ("Title", 23), ("Heading 1", 15)):
        style = document.styles[name]
        style.font.name, style.font.size = FONT, Pt(size)
        fonts = style.element.rPr.rFonts
        for attr in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme"):
            fonts.attrib.pop(qn("w:" + attr), None)
        fonts.set(qn("w:eastAsia"), FONT)
        if name != "Normal":
            style.font.color.rgb = RGBColor.from_string(FOREST)
            style.font.bold = True
    title_rule = document.styles["Title"].element.find(".//" + qn("w:bottom"))
    title_rule.set(qn("w:color"), LINE)
    title_rule.attrib.pop(qn("w:themeColor"), None)
    document.styles["Normal"].paragraph_format.space_after = Pt(4)
    document.add_heading(xml_safe(meeting.title), 0)
    word_table(document, meta, (2.8, 14.6))

    def note(text, *, indent=False):
        p = document.add_paragraph()
        p.paragraph_format.space_after = Pt(3)
        if indent:
            p.paragraph_format.left_indent = Cm(0.45)
        run = p.add_run(xml_safe(text))
        run.font.size, run.font.color.rgb = Pt(9), RGBColor.from_string("50655C")

    document.add_heading(HEADINGS[0], 1)
    for label, body in summary:
        p = document.add_paragraph()
        if label:
            p.add_run(label + "　").bold = True
        p.add_run(xml_safe(body))
    note("参考出处：" + location(minutes.summary_source_refs))

    def cards(heading, items, pending=False):
        document.add_heading(heading, 1)
        for n, item in enumerate(items, 1):
            label = f"【{KINDS[item.item_type]}】" if pending else ""
            p = document.add_paragraph()
            p.paragraph_format.keep_with_next = True
            p.add_run(f"{n}. {label}" + xml_safe(item.content)).bold = True
            if pending and item.item_type == "action_item":
                owner, due, status = assignment(item)
                note(f"负责人：{owner} · 截止时间：{due} · 状态：{status}")
            note(confirmation(item) + " · 出处：" + location(item.source_refs))
            for ref in item.source_refs:
                note(f"原文依据：「{ref.quote}」", indent=True)
        if not items:
            document.add_paragraph("暂无。")

    cards(HEADINGS[1], minutes.conclusions)
    document.add_heading(HEADINGS[2], 1)
    rows = [("序号", "任务内容", "负责人", "截止时间", "状态与出处")]
    for n, item in enumerate(minutes.action_items, 1):
        owner, due, status = assignment(item)
        rows.append((n, item.content, owner, due,
                     f"{status}\n{CONFIRMATION[item.confirmation_source]} {item.confidence}%\n{location(item.source_refs)}"))
    word_table(document, rows, (1.1, 7.4, 2.1, 3.1, 3.7), header=True)
    for n, item in enumerate(minutes.action_items, 1):
        for ref in item.source_refs:
            note(f"行动项 {n} 原文依据：「{ref.quote}」", indent=True)
    cards(HEADINGS[3], minutes.pending_items, pending=True)
    stream = BytesIO()
    document.save(stream)
    return stream.getvalue()


def excel_chunks(value, width):
    """按实际换行和中英文显示宽度留出行高，长文本续行，保留所有字符。"""
    if not isinstance(value, str):
        yield value, 1
        return
    limit = width - 2
    # 英文单词通常整体移到下一行；逐字符估算会低估多行英文摘录的高度。
    words = re.finditer(r"[!-~]+", value)
    word = next(words, None)
    start = used = units = 0
    lines = 1
    for index, char in enumerate(value):
        size = 2 if unicodedata.east_asian_width(char) in "WFA" else 1
        wrap_word = False
        if word and index == word.start():
            length = word.end() - index
            wrap_word = length <= limit < used + length
            word = next(words, None)
        if char == "\n" or wrap_word or used + size > limit:
            lines += 1
            used = 0
        cost = 2 if ord(char) > 0xffff else 1
        # Excel 单行最高 409 点，单元格最多 32767 个 UTF-16 单元。
        if lines > 19 or units + cost > 32767:
            yield value[start:index], min(lines, 19)
            start, lines, used, units = index, 2 if char == "\n" else 1, 0, 0
        used += size if char != "\n" else 0
        units += cost
    yield value[start:], lines


def spreadsheet(meeting, minutes, meta, summary):
    book = Workbook()
    book.remove(book.active)
    border = Side(style="thin", color=LINE)
    frame = Border(top=border, left=border, right=border, bottom=border)
    header_fill = PatternFill("solid", fgColor=MINT)
    stripe = PatternFill("solid", fgColor="F3F8F5")

    def sheet(name, headers, widths, rows):
        ws = book.create_sheet(name)
        ws.freeze_panes = "A2"
        number = 0
        for i, width in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = width
        for index, row in enumerate((headers, *rows)):
            columns = [excel_chunks(xml_safe(v) if isinstance(v, str) else v, w) for v, w in zip(row, widths)]
            for chunks in zip_longest(*columns, fillvalue=(None, 1)):
                number += 1
                ws.row_dimensions[number].height = max(24, 9 + 20 * max(count for _, count in chunks))
                for column, (value, _) in enumerate(chunks, 1):
                    cell = ws.cell(number, column, value)
                    if isinstance(value, str):
                        cell.data_type = "s"
                    cell.font = Font(name=FONT, size=11, bold=index == 0, color=FOREST if index == 0 else "20392F")
                    cell.border = frame
                    cell.alignment = Alignment(vertical="center" if index == 0 else "top", wrap_text=True,
                                               horizontal="center" if index == 0 or isinstance(cell.value, int) else "left")
                    if index == 0 or index % 2 == 0:
                        cell.fill = header_fill if index == 0 else stripe
        ws.auto_filter.ref = ws.dimensions

    def excerpt(refs):
        return "\n".join(r.quote for r in refs)

    summary_rows = [(label or "会议摘要", body) for label, body in summary]
    present = {label for label, _ in summary if label}
    if present:
        summary_rows.extend((label, "—") for label in ("本次会议主要讨论", "核心结论", "行动待办", "其他重要信息") if label not in present)
    overview = [("会议主题", meeting.title), *meta, *summary_rows,
                ("参考出处", location(minutes.summary_source_refs)), ("原文依据摘录", excerpt(minutes.summary_source_refs))]
    sheet("摘要", ("字段", "内容"), (22, 86), overview)
    rows = [(n, i.content, f"{i.confidence}%", CONFIRMATION[i.confirmation_source], location(i.source_refs),
             excerpt(i.source_refs)) for n, i in enumerate(minutes.conclusions, 1)]
    sheet("已确定结论", ("序号", "结论内容", "置信度", "确认方式", "来源段号", "原文依据摘录"),
          (8, 46, 12, 14, 16, 54), rows)
    rows = [(n, i.content, *assignment(i), f"{i.confidence}%", CONFIRMATION[i.confirmation_source],
             location(i.source_refs), excerpt(i.source_refs)) for n, i in enumerate(minutes.action_items, 1)]
    sheet("行动项", ACTION_HEADERS, (8, 46, 12, 22, 12, 12, 14, 16, 54), rows)
    rows = [(n, KINDS[i.item_type], i.content, *(assignment(i) if i.item_type == "action_item" else ("", "", "")),
             f"{i.confidence}%", location(i.source_refs), excerpt(i.source_refs))
            for n, i in enumerate(minutes.pending_items, 1)]
    sheet("待确认事项", ("序号", "类型", "事项内容", "负责人", "截止时间", "状态", "置信度", "来源段号", "原文依据摘录"),
          (8, 16, 46, 12, 22, 12, 12, 16, 54), rows)
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()


def render(db, minutes_id, fmt):
    meeting, minutes = saved_for_export(db, minutes_id)
    meta = [("会议时间", f"{meeting.meeting_date} {meeting.meeting_hour}"),
            ("参会人", "、".join(meeting.participants) or "未提及"), ("模型", minutes.model_name or "未提及")]
    writer = {"md": markdown, "docx": word, "xlsx": spreadsheet}[fmt]
    return writer(meeting, minutes, meta, summary_sections(minutes.summary)), download_name(meeting, fmt)
