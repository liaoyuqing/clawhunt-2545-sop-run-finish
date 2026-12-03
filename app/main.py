"""应用装配：create_app 组装路由、端口与会话工厂。

启动口径：create_app() 先读 Settings.from_env()，配置缺失即 ConfigError，
进程拒绝启动（fail-closed）。
"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .api import router
from .config import Settings
from .database import build_engine, build_session_factory
from .errors import DomainError
from .integrations.crm import InMemoryTimelinePort
from .integrations.notifier import InMemoryNotifier


def create_app(settings: Settings | None = None) -> FastAPI:
    """构造 FastAPI 应用。settings 缺省时从环境变量读取。"""
    resolved = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield

    app = FastAPI(
        title="SOP 实例完成、取消与业务时间线回写",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.state.settings = resolved
    app.state.engine = build_engine(resolved)
    app.state.session_factory = build_session_factory(app.state.engine)
    app.state.timeline = InMemoryTimelinePort()
    app.state.notifier = InMemoryNotifier()

    @app.exception_handler(DomainError)
    async def domain_error_handler(request: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    app.include_router(router)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = None


def main() -> None:  # pragma: no cover - 手工启动入口
    """命令行启动入口：缺配置直接失败，不做任何兜底。

    监听地址与端口只用于本地自测：SOP_BIND_HOST 默认回环地址，SOP_BIND_PORT 默认 8099。
    这两项是运行参数而不是业务配置，业务配置（数据库地址、签名密钥）仍然必填无默认。
    """
    import os

    import uvicorn

    application = create_app()
    uvicorn.run(
        application,
        host=os.environ.get("SOP_BIND_HOST", "::1"),
        port=int(os.environ.get("SOP_BIND_PORT", "8099")),
        log_level="info",
    )


if __name__ == "__main__":  # pragma: no cover
    main()
