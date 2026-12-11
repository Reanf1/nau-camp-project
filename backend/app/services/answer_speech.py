"""仅朗读已发布答案，音频缓存通过临时文件原子替换。"""

import hashlib
import json
import wave
from math import pi, sin
from shutil import copyfile
from struct import pack, unpack
from threading import Lock
from uuid import uuid4

import httpx
from app.core.config import BACKEND_DIR
from app.core.errors import AppError

from .decision_model import speech_summary
from .decisions import answer

_locks = [Lock() for _ in range(16)]


def tone(rate=24000):
    return b"".join(pack("<h", int(1200 * sin(2 * pi * 440 * i / rate))) for i in range(rate // 10))


def synthesize(cfg, text, voice, fmt, destination):
    if cfg.tts_mode == "mock":
        with wave.open(str(destination), "wb") as w:
            w.setparams((1, 2, 24000, 0, "NONE", ""))
            w.writeframes(tone())
        return
    key = cfg.tts_api_key.get_secret_value()
    if (
        not key
        or not cfg.tts_base_url
        or not cfg.tts_model
        or cfg.tts_provider not in ("dashscope", "openai_compatible")
    ):
        raise AppError(503, 50301, "朗读服务尚未配置")
    try:
        with httpx.Client(timeout=cfg.tts_timeout_seconds) as client:
            base = cfg.tts_base_url.rstrip("/")
            auth = {"Authorization": "Bearer " + key}
            if cfg.tts_provider == "openai_compatible":
                stream = client.stream(
                    "POST",
                    base + "/audio/speech",
                    headers=auth,
                    json={"model": cfg.tts_model, "voice": voice, "input": text, "response_format": fmt},
                )
            else:
                res = client.post(
                    base + "/services/aigc/multimodal-generation/generation",
                    headers=auth,
                    json={"model": cfg.tts_model, "input": {"text": text, "voice": voice}},
                )
                url = res.raise_for_status().json()["output"]["audio"]["url"]
                # 签名下载地址使用自己的授权，不携带百炼密钥。
                stream = client.stream("GET", url, follow_redirects=True)
            with stream as response, destination.open("wb") as out:
                response.raise_for_status()
                for chunk in response.iter_bytes():
                    out.write(chunk)
    except httpx.TimeoutException as exc:
        raise AppError(504, 50401, "朗读服务超时") from exc
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if status == 429:
            raise AppError(429, 42901, "朗读服务限流，请稍后重试") from exc
        if status in (408, 504):
            raise AppError(504, 50401, "朗读服务超时") from exc
        if status in (401, 403):
            raise AppError(503, 50301, "朗读服务授权不可用") from exc
        raise AppError(502, 50203, "朗读服务未能生成音频") from exc
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise AppError(502, 50203, "朗读服务未返回有效音频") from exc


def valid_trailing_chunks(stream, pos, end):
    """保留 data 之后合法的 LIST 等元数据，避免将它们计入 PCM 时长。"""
    while pos < end:
        if pos + 8 > end:
            return False
        stream.seek(pos)
        tag, size = unpack("<4sI", stream.read(8))
        if not all(32 <= c <= 126 for c in tag):
            return False
        pos += 8 + size + (size % 2)
    return pos == end


def _wav_length_patches(path):
    """扫描 RIFF 块，只给与实际字节数不符的长度字段生成修补值。"""
    end = path.stat().st_size
    with path.open("rb") as stream:
        header = stream.read(12)
        if len(header) != 12 or header[:4] != b"RIFF" or header[8:] != b"WAVE" or end - 8 > 0xFFFFFFFF:
            raise AppError(502, 50203, "朗读响应的 WAV 文件头无效")
        patches = {}
        if int.from_bytes(header[4:8], "little") != end - 8:
            patches[4] = end - 8
        block_align = 1
        pos = 12
        while pos + 8 <= end:
            stream.seek(pos)
            tag, size = unpack("<4sI", stream.read(8))
            next_pos = pos + 8 + size + (size % 2)
            if tag == b"fmt " and size >= 16 and pos + 24 <= end:
                stream.seek(pos + 20)
                block_align = int.from_bytes(stream.read(2), "little") or 1
            if tag == b"data":
                remaining = end - pos - 8
                if size != remaining and (
                    size % block_align or not valid_trailing_chunks(stream, next_pos, end)
                ):
                    patches[pos + 4] = remaining
                return patches
            pos = next_pos
    raise AppError(502, 50203, "朗读响应缺少 WAV 音频数据")


def repair_wav(path, *, published=False):
    patches = _wav_length_patches(path)
    if not patches:
        return
    # 老缓存也可能含占位长度。复制、修复、替换，正在下载的客户端不会读到半写文件。
    tmp = path.with_suffix("." + uuid4().hex + ".tmp") if published else path
    try:
        if published:
            copyfile(path, tmp)
        with tmp.open("r+b") as out:
            for offset, size in patches.items():
                out.seek(offset)
                out.write(pack("<I", size))
        if published:
            tmp.replace(path)
    finally:
        if published:
            tmp.unlink(missing_ok=True)


def cached(db, cfg, body):
    with db.read() as s:
        a = answer(s, body.decision_answer_id)
    text, voice, fmt = a.result_json.speech_script, body.voice or cfg.tts_voice, body.format or cfg.tts_format
    if len(text) > 350:
        text = speech_summary(a.result_json)
    digest = hashlib.sha256(
        json.dumps([a.id, text, cfg.tts_mode, cfg.tts_provider, cfg.tts_model, voice, fmt]).encode()
    ).hexdigest()
    root = BACKEND_DIR / cfg.storage_dir / "tts_cache"
    with _locks[int(digest[0], 16)]:
        for ext, mime in (("wav", "audio/wav"), ("mp3", "audio/mpeg")):
            path = root / f"{digest}.{ext}"
            if path.is_file():
                if ext == "wav":
                    try:
                        repair_wav(path, published=True)
                    except AppError:
                        # 文件本身就是缓存记录。持锁清理损坏的文件，再走一次正常合成。
                        path.unlink(missing_ok=True)
                        continue
                return path, mime
        root.mkdir(parents=True, exist_ok=True)
        tmp = root / f"{digest}.{uuid4().hex}.tmp"
        try:
            synthesize(cfg, text, voice, fmt, tmp)
            with tmp.open("rb") as f:
                head = f.read(12)
            if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
                repair_wav(tmp)
                ext, mime = "wav", "audio/wav"
            elif head.startswith(b"ID3") or len(head) > 3 and head[0] == 255 and head[1] & 0xE0 == 0xE0:
                ext, mime = "mp3", "audio/mpeg"
            else:
                raise AppError(502, 50203, "朗读响应不是有效的 WAV 或 MP3 音频")
            path = root / f"{digest}.{ext}"
            tmp.replace(path)
            return path, mime
        finally:
            tmp.unlink(missing_ok=True)
