"""FastAPI 应用入口。

当前只提供一个最简接口：返回服务器当前时间，用于验证工程可启动、接口可访问。
响应沿用项目约定的统一格式：{code, message, data, trace_id}。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import FastAPI

app = FastAPI(
    title="peixun-demo",
    version="0.1.0",
    description="最简骨架：一个返回当前时间的接口",
)


def _utc_offset(now: datetime) -> str:
    """把时区偏移格式化成 `+08:00` 这种稳定写法，避免依赖系统语言。"""
    total = int((now.utcoffset() or timedelta()).total_seconds())
    sign = "-" if total < 0 else "+"
    hours, minutes = divmod(abs(total) // 60, 60)
    return f"{sign}{hours:02d}:{minutes:02d}"


@app.get("/api/v1/time", tags=["system"], summary="当前服务器时间")
def current_time() -> dict:
    """返回服务器当前时间。

    - `iso`：带时区偏移的 ISO 8601 字符串，前端可直接解析
    - `date` / `time`：拆开的日期与时间，便于直接展示
    - `timestamp`：Unix 秒级时间戳
    - `timezone`：UTC 偏移，如 `+08:00`
    """
    now = datetime.now().astimezone()
    return {
        "code": 0,
        "message": "ok",
        "data": {
            "iso": now.isoformat(timespec="seconds"),
            "date": now.date().isoformat(),
            "time": now.strftime("%H:%M:%S"),
            "timestamp": int(now.timestamp()),
            "timezone": _utc_offset(now),
        },
        "trace_id": None,
    }
