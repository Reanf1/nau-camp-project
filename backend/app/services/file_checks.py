"""文本解码与 Office 解压大小的共同检查，错误文案由调用接口决定。"""

from app.core.errors import AppError


def decode_text(blob, binary_error):
    if b"\x00" in blob or blob.removeprefix(b"\xef\xbb\xbf").startswith((b"%PDF-", b"PK\x03\x04")):
        raise binary_error
    return blob.decode("utf-8-sig")


def check_office_size(package, limit, message):
    if sum(entry.file_size for entry in package.infolist()) > max(16 * 1024**2, limit * 8):
        raise AppError(413, 41300, message)
