"""请求编号随协程上下文传递到业务、调用日志与响应。"""
import logging
import re
from contextvars import ContextVar
from time import monotonic
from uuid import uuid4

from starlette.datastructures import Headers, MutableHeaders

trace_id = ContextVar("trace_id", default="")
# 两种启动方式均配置了 uvicorn.error，直接启动时根记录器默认不输出 INFO。
log = logging.getLogger("uvicorn.error.trace")


class TraceMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        incoming = Headers(scope=scope).get("x-trace-id", "")
        request_id = incoming if re.fullmatch(r"[\w.:-]{1,64}", incoming, re.ASCII) else uuid4().hex
        scope.setdefault("state", {})["trace_id"] = request_id
        token = trace_id.set(request_id)
        started = monotonic()
        status = 500

        async def send_traced(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["X-Trace-Id"] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_traced)
        finally:
            log.info("%s %s status=%s latency_ms=%.1f trace_id=%s", scope["method"], scope["path"],
                     status, (monotonic() - started) * 1000, request_id)
            trace_id.reset(token)
