"""按 Word 正文顺序提取段落和表格行，保留发言和出处的顺序。"""
from io import BytesIO
from zipfile import ZipFile

from docx import Document
from docx.text.paragraph import Paragraph

from app.core.errors import AppError


def read_transcript(name, blob, limit):
    if name.lower().endswith(".txt"):
        if b"\x00" in blob or blob.removeprefix(b"\xef\xbb\xbf").startswith((b"%PDF-", b"PK\x03\x04")):
            raise AppError(422, 42200, "文件内容与文本格式不符，请选择 UTF-8 文本")
        return blob.decode("utf-8-sig")
    try:
        # python-docx 会加载压缩包内的附件，先检查解压后的总大小。
        with ZipFile(BytesIO(blob)) as package:
            if "word/document.xml" not in package.namelist():
                raise AppError(422, 42200, "Word 文档缺少有效正文")
            if sum(info.file_size for info in package.infolist()) > max(16 * 1024**2, limit * 8):
                raise AppError(413, 41300, "Word 文档解压后超过上限")
        document = Document(BytesIO(blob))
        lines = []
        for block in document.iter_inner_content():
            if isinstance(block, Paragraph):
                lines.append(block.text.strip())
            else:
                for row in block.rows:
                    lines.append(" ".join(cell.text.strip() for cell in row.cells if cell.text.strip()))
        return "\n".join(filter(None, lines))
    except AppError:
        raise
    except Exception as exc:
        raise AppError(422, 42200, "Word 文档损坏或无法解析") from exc
