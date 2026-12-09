"""系统信息：健康检查实际访问数据库，能力接口仅报告配置状态。"""
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import AUDIO_FORMATS
from app.core.errors import AppError


def health(db):
    try:
        with db.read() as session:
            session.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        raise AppError(503, 50301, "数据库暂时不可用") from exc
    return {"status": "ok", "database": "ok"}


def current_time():
    now = datetime.now().astimezone()
    offset = int((now.utcoffset() or timedelta()).total_seconds()) // 60
    hours, minutes = divmod(abs(offset), 60)
    return {"iso": now.isoformat(timespec="seconds"), "date": now.date().isoformat(),
            "time": now.strftime("%H:%M:%S"), "timestamp": int(now.timestamp()),
            "timezone": f"{'+' if offset >= 0 else '-'}{hours:02d}:{minutes:02d}"}


def capabilities(cfg):
    data = {}
    for service in ("llm", "asr", "tts", "realtime_voice"):
        mode = getattr(cfg, f"{service}_mode")
        key = getattr(cfg, f"{service}_api_key").get_secret_value()
        endpoint = cfg.realtime_voice_ws_url if service == "realtime_voice" else getattr(cfg, f"{service}_base_url")
        model = getattr(cfg, f"{service}_model")
        data[service] = {"mode": mode, "provider": getattr(cfg, f"{service}_provider"), "model": model,
                         "available": mode == "mock" or bool(mode != "disabled" and key and endpoint and model),
                         "streaming": service == "llm" and mode == "openai" and cfg.llm_stream_upstream}
        if service in ("tts","realtime_voice"):
            data[service]["voice"] = getattr(cfg, f"{service}_voice")
        if service == "tts":
            data[service]["available"] &= mode == "mock" or cfg.tts_provider in ("dashscope", "openai_compatible")
        if service == "realtime_voice":
            data[service]["streaming"] = mode != "disabled"
            data[service]["available"] &= mode == "mock" or cfg.realtime_voice_provider == "dashscope"
    data["limits"] = {k: getattr(cfg, k) for k in
                      ("t1_max_chars", "t3_max_context_chars", "max_audio_upload_mb", "max_doc_upload_mb")}
    data["limits"].update(audio_formats=list(AUDIO_FORMATS), max_audio_duration_seconds=cfg.max_audio_duration_seconds)
    return data
