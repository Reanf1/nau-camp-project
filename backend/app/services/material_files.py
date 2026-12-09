"""把多格式材料转成可引用的 Unicode 文本，页与工作表标题保留在正文中。"""

import re
from contextlib import closing
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from app.core.errors import AppError
from docx import Document
from docx.text.paragraph import Paragraph
from openpyxl import load_workbook
from pypdf import PdfReader

from .transcript import sentence_spans


def unreadable():
    return AppError(422, 42214, "材料损坏、加密或无法提取文字，请先转为可读文本")


def table(rows):
    lines = []
    for row in rows:
        cells = [
            str(c).strip().replace("|", r"\|").replace("\n", "<br>") if c is not None else "" for c in row
        ]
        if any(cells):
            lines.append("| " + " | ".join(cells) + " |")
            if len(lines) == 1:
                lines.append("| " + " | ".join("---" for _ in cells) + " |")
    return "\n".join(lines)


def excel_cell(value_cell, formula_cell):
    value = value_cell.value
    if value is None:
        return (
            getattr(formula_cell.value, "text", formula_cell.value) if formula_cell.data_type == "f" else None
        )
    if type(value) in (int, float) and "%" in (value_cell.number_format or ""):
        # 常见百分比格式沿用表内的小数位；数值 0 也是有效的计算结果。
        fmt = value_cell.number_format.split(";")[0]
        match = re.search(r"[0#]+(?:\.([0#]+))?\s*%", fmt)
        if match:
            return f"{value:.{len(match[1] or '')}%}"
    return value


def workbook_tables(blob):
    with (
        closing(load_workbook(BytesIO(blob), read_only=True, data_only=True)) as values,
        closing(load_workbook(BytesIO(blob), read_only=True, data_only=False)) as formulas,
    ):
        for sheet in values.worksheets:
            source = formulas[sheet.title]
            sheet.reset_dimensions()
            source.reset_dimensions()
            rows = table(
                [excel_cell(v, f) for v, f in zip(vrow, frow, strict=True)]
                for vrow, frow in zip(sheet.rows, source.rows, strict=True)
            )
            if rows:
                yield f"[工作表 {sheet.title}]\n{rows}"


def file_text(filename, blob, limit):
    fmt = Path(filename).suffix.lower().lstrip(".")
    if fmt not in ("txt", "md", "docx", "xlsx", "pdf"):
        raise AppError(415, 41500, "不支持该材料格式")
    if len(blob) > limit:
        raise AppError(413, 41300, "材料文件超过上传上限")
    if not blob:
        if fmt in ("docx", "xlsx", "pdf"):
            raise unreadable()
        raise AppError(422, 42210, "材料没有正文")
    try:
        if fmt in ("txt", "md"):
            text = blob.decode("utf-8-sig")
            if "\x00" in text or blob.removeprefix(b"\xef\xbb\xbf").startswith((b"%PDF-", b"PK\x03\x04")):
                raise unreadable()
        elif fmt == "pdf":
            if not blob.startswith(b"%PDF-"):
                raise unreadable()
            reader = PdfReader(BytesIO(blob), strict=True)
            if reader.is_encrypted:
                raise unreadable()
            pages = [(page.extract_text() or "").strip() for page in reader.pages]
            if not any(pages):
                raise unreadable()
            text = "\n".join(f"[第 {n} 页]\n{page}" for n, page in enumerate(pages, 1))
        else:
            with ZipFile(BytesIO(blob)) as package:
                if sum(i.file_size for i in package.infolist()) > max(16 * 1024**2, limit * 8):
                    raise AppError(413, 41300, "材料解压后超过上限")
                has_media = any("/media/" in n for n in package.namelist())
            blocks = []
            if fmt == "docx":
                for block in Document(BytesIO(blob)).iter_inner_content():
                    blocks.append(
                        block.text
                        if isinstance(block, Paragraph)
                        else table(([c.text for c in row.cells] for row in block.rows))
                    )
            else:
                blocks.extend(workbook_tables(blob))
            text = "\n".join(filter(None, blocks))
            if not text.strip() and has_media:
                raise unreadable()
    except AppError:
        raise
    except Exception as exc:
        raise unreadable() from exc
    return fmt, text


def normalize(raw):
    text = "\n".join(s.strip() for s in raw.splitlines() if s.strip())
    if not text:
        raise AppError(422, 42210, "材料没有正文")
    offset, section = 0, ""
    segments = []
    for n, line in enumerate(text.split("\n"), 1):
        if line.startswith(("[第 ", "[工作表 ")) and line.endswith("]"):
            section = line
        for a, b in sentence_spans(line):
            segments.append(
                dict(
                    segment_index=len(segments),
                    char_start=offset + a,
                    char_end=offset + b,
                    text=line[a:b],
                    location=f"{section} 第 {n} 段".strip(),
                )
            )
        offset += len(line) + 1
    return text, segments
