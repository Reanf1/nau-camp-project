"""业务错误与 HTTP 响应只需在此处转换一次。"""
import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from .trace import trace_id as current_trace


class AppError(Exception):
    def __init__(self, http_status: int, code: int, message: str, data=None):
        super().__init__(message)
        self.http_status, self.code, self.message, self.data = http_status, code, message, data


def ok(data, trace_id=None):
    return {"code": 0, "message": "ok", "data": data, "trace_id": trace_id or current_trace.get()}


def error_response(request, status, code, message, data=None):
    ref = request.state.trace_id
    return JSONResponse({"code": code, "message": message, "data": data, "trace_id": ref},
                        status_code=status, headers={"X-Trace-Id": ref})


def register_handlers(app: FastAPI):
    @app.exception_handler(AppError)
    async def business_error(request: Request, exc: AppError):
        return error_response(request, exc.http_status, exc.code, exc.message, exc.data)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        details = [{"field": ".".join(map(str, e["loc"])), "message": e["msg"]} for e in exc.errors()]
        return error_response(request, 422, 42200, "请求参数格式有误", details)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        code = {404: 40401, 413: 41300, 415: 41500}.get(exc.status_code, 42200)
        return error_response(request, exc.status_code, code, str(exc.detail))

    @app.exception_handler(Exception)
    async def internal_error(request: Request, exc: Exception):
        # 不将上游响应、SQL 参数或用户输入写到访问日志。
        logging.getLogger(__name__).error("内部错误 %s trace_id=%s", type(exc).__name__, request.state.trace_id)
        return error_response(request, 500, 50000, "服务暂时无法完成请求")
