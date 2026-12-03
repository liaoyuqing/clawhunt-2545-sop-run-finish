"""数据库引擎与会话工厂。

引擎按需创建：应用启动时（create_app）用 Settings.from_env() 构造，
配置缺失会抛 ConfigError，从而让进程拒绝启动。
"""
from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import Settings


class Base(DeclarativeBase):
    """所有 ORM 模型的声明式基类。"""


def build_engine(settings: Settings) -> Engine:
    """按配置构造引擎（pool_pre_ping 避免隧道/网络抖动带来的坏连接）。"""
    return create_engine(
        settings.database_url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        future=True,
    )


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


engine: Engine | None = None
SessionLocal: sessionmaker[Session] | None = None


def init_engine(settings: Settings) -> Engine:
    """初始化模块级引擎与会话工厂，返回引擎。"""
    global engine, SessionLocal
    engine = build_engine(settings)
    SessionLocal = build_session_factory(engine)
    return engine


def get_session():
    """FastAPI 依赖：每请求一个会话。"""
    if SessionLocal is None:
        raise RuntimeError("数据库会话工厂尚未初始化，请通过 create_app() 启动应用")
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
