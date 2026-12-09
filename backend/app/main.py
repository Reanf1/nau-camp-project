"""应用工厂仅装配基础设施和路由，导入模块不读取配置或连接数据库。"""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.decisions import router as decisions_router
from app.api.projects import router as projects_router
from app.api.routes import health_router, router
from app.core.config import Settings
from app.core.errors import register_handlers
from app.core.trace import TraceMiddleware
from app.db.session import Database
from app.services.background import TaskQueue


def create_app(settings: Settings | None = None):
    @asynccontextmanager
    async def lifespan(application):
        config = settings if settings is not None else Settings()
        db = Database(config.database_url)
        application.state.settings = config
        application.state.db = db
        queue = application.state.queue = TaskQueue(db, config)
        try:
            db.migrate()
            queue.recover()
            yield
        finally:
            queue.pool.shutdown(wait=True)
            db.engine.dispose()

    application = FastAPI(title="可回查原文的会议纪要", version="1.0.0", lifespan=lifespan)
    application.add_middleware(CORSMiddleware,
        allow_origin_regex=r"https?://(?:localhost|127\.0\.0\.1|10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2})(?::\d+)?",
        allow_methods=["GET", "POST", "PATCH", "DELETE"], allow_headers=["Content-Type", "X-Trace-Id", "Range"],
        expose_headers=["Content-Disposition", "X-Trace-Id", "Accept-Ranges", "Content-Range"])
    application.add_middleware(TraceMiddleware)
    register_handlers(application)
    application.include_router(health_router)
    application.include_router(router)
    application.include_router(projects_router)
    application.include_router(decisions_router)
    return application


app = create_app()
