"""上传和重试统一校验容器，WAV 的帧长及时长直接读取文件本身。"""

from struct import error as StructError
import wave

from app.core.errors import AppError


def check_audio(stream, ext, size, limit_seconds):
    head = stream.read(32)
    valid = False
    if ext == "wav" and head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        end = int.from_bytes(head[4:8], "little") + 8
        stream.seek(0)
        try:
            with wave.open(stream) as reader:
                frames, rate = reader.getnframes(), reader.getframerate()
                width = reader.getnchannels() * reader.getsampwidth()
                if frames > 0 and rate > 0 and width > 0 and end <= size:
                    reader.setpos(frames - 1)
                    valid = len(reader.readframes(1)) == width and stream.tell() <= end
                    if valid and frames / rate > limit_seconds:
                        raise AppError(413, 41300, "录音超过时长上限")
        except (wave.Error, EOFError, OSError, ValueError, RuntimeError, StructError):
            valid = False
    elif ext == "mp3" and len(head) >= 4:
        if head.startswith(b"ID3") and len(head) >= 10:
            tag_size = 0
            for byte in head[6:10]:
                tag_size = tag_size * 128 + byte
            valid = head[3] in (2, 3, 4) and max(head[6:10]) < 128 and 10 + tag_size < size
        else:
            valid = (
                head[0] == 255
                and head[1] & 0xE0 == 0xE0
                and (head[1] >> 3) & 3 != 1
                and head[1] & 6 != 0
                and head[2] >> 4 != 15
                and head[2] & 12 != 12
                and size > 4
            )
    elif ext == "m4a" and head[4:8] == b"ftyp":
        box_size = int.from_bytes(head[:4], "big")
        if box_size == 1:  # ISO BMFF 也支持 64 位盒长。
            valid = 24 <= int.from_bytes(head[8:16], "big") <= size
        else:
            valid = 16 <= box_size <= size
    elif ext == "aac":
        if head.startswith(b"ADIF"):
            valid = size > 4
        elif len(head) >= 7 and head[0] == 255 and head[1] & 0xF6 == 0xF0:
            frame_size = (head[3] & 3) << 11 | head[4] << 3 | head[5] >> 5
            header_size = 7 if head[1] & 1 else 9
            valid = ((head[2] >> 2) & 15) < 13 and header_size < frame_size <= size
    elif ext == "flac" and head.startswith(b"fLaC"):
        # STREAMINFO 是首个必需的元数据块，长度固定为 34 字节。
        valid = size > 42 and head[4] & 127 == 0 and int.from_bytes(head[5:8], "big") == 34
    elif ext == "ogg" and head.startswith(b"OggS") and len(head) >= 27 and head[4] == 0:
        # 每段的长度记录在页头后的段表，文件必须容得下整张首页。
        count = head[26]
        stream.seek(27)
        lengths = stream.read(count)
        valid = len(lengths) == count and 27 + count + sum(lengths) <= size
    elif ext == "webm" and head.startswith(b"\x1a\x45\xdf\xa3") and len(head) >= 5 and head[4]:
        # EBML 长度首个非零位决定长度字段的字节数。
        width = 9 - head[4].bit_length()
        prefix = 4 + width
        if len(head) >= prefix:
            length = int.from_bytes(head[4:prefix], "big") & ((1 << (7 * width)) - 1)
            valid = length > 0 and prefix + length < size
    if not valid:
        raise AppError(422, 42200, "音频文件内容损坏或与格式不符，请重新选择有效音频")
