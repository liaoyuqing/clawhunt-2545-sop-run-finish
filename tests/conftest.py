"""pytest 全局装置。

破坏性守卫：连库用例只允许跑在库名以 _test 结尾的数据库上。
任何非 _test 库名一律 raise，不给默认值、不做兜底，避免误删生产数据。
"""
from __future__ import annotations

import os
import pathlib
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.database import Base
from app.integrations.crm import InMemoryTimelinePort
from app.integrations.notifier import InMemoryNotifier
from app.models import SopRun, SopStepState, SopTemplate

#: 允许被破坏性用例使用的库名后缀。
ALLOWED_DB_SUFFIX = "_test"


def _database_url() -> str:
    """从环境变量取数据库地址；缺失即失败。"""
    url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url or not url.strip():
        pytest.skip("未设置 TEST_DATABASE_URL / DATABASE_URL，跳过需要真实数据库的用例")
    return url.strip()


def _assert_test_database(url: str) -> str:
    """破坏性守卫：库名必须以 _test 结尾，否则直接 raise。"""
    tail = url.rsplit("/", 1)[-1]
    dbname = tail.split("?", 1)[0].strip()
    if not dbname.endswith(ALLOWED_DB_SUFFIX):
        raise RuntimeError(
            f"拒绝在非测试库上执行破坏性用例: 库名 {dbname!r} 必须以 {ALLOWED_DB_SUFFIX} 结尾"
        )
    return dbname


@pytest.fixture(scope="session")
def database_url() -> str:
    """会话级数据库地址（已过破坏性守卫）。"""
    url = _database_url()
    _assert_test_database(url)
    return url


@pytest.fixture(scope="session")
def engine(database_url: str):
    """会话级引擎：用 Alembic 迁移建表一次，所有 db 用例复用。"""
    from alembic import command
    from alembic.config import Config

    project_root = pathlib.Path(__file__).resolve().parents[1]
    alembic_cfg = Config(str(project_root / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(project_root / "alembic"))
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = database_url
    try:
        command.upgrade(alembic_cfg, "head")
    finally:
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous
    eng = create_engine(database_url, pool_pre_ping=True, future=True)
    yield eng
    eng.dispose()


@pytest.fixture()
def session(engine) -> Session:
    """用例级会话：每个用例前后清空业务表。"""
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    db = factory()
    _truncate(db)
    try:
        yield db
    finally:
        _truncate(db)
        db.close()


def _truncate(db: Session) -> None:
    """清空业务表（仅在 _test 库上执行，守卫见 _assert_test_database）。"""
    db.rollback()
    db.execute(text("TRUNCATE TABLE sop_event_receipt, timeline_entry, sop_step_state, sop_run, sop_template RESTART IDENTITY CASCADE"))
    db.commit()


@pytest.fixture()
def timeline() -> InMemoryTimelinePort:
    """CRM 时间线端口桩。"""
    return InMemoryTimelinePort()


@pytest.fixture()
def notifier() -> InMemoryNotifier:
    """通知端口桩。"""
    return InMemoryNotifier()


@pytest.fixture()
def settings(database_url: str) -> Settings:
    """测试用配置。"""
    return Settings(database_url=database_url, sop_signing_key="test-signing-key-2545")


@pytest.fixture()
def client(settings: Settings, timeline, notifier):
    """FastAPI 测试客户端；时间线与通知用内存桩。"""
    from fastapi.testclient import TestClient

    from app.main import create_app

    app = create_app(settings)
    app.state.timeline = timeline
    app.state.notifier = notifier
    with TestClient(app) as c:
        yield c


#: 测试用的固定虚构标识。
ORG_ID = uuid.UUID("11111111-1111-4111-8111-111111111111")
SITE_ID = uuid.UUID("22222222-2222-4222-8222-222222222222")
ACTOR_ID = uuid.UUID("33333333-3333-4333-8333-333333333333")
ASSIGNEE_ID = uuid.UUID("44444444-4444-4444-8444-444444444444")


@pytest.fixture()
def template(session: Session) -> SopTemplate:
    """默认模板：三个待办 + cancel_on 事件列表。"""
    tpl = SopTemplate(
        org_id=ORG_ID,
        site_id=SITE_ID,
        created_by=ACTOR_ID,
        name="会员入驻 SOP（虚构）",
        cancel_on=["event.cancelled", "membership.terminated"],
        steps=[
            {"step_id": "s1", "title": "资料核验"},
            {"step_id": "s2", "title": "合同签署"},
            {"step_id": "s3", "title": "开通权限"},
        ],
    )
    session.add(tpl)
    session.commit()
    return tpl


@pytest.fixture()
def run_factory(session: Session, template: SopTemplate):
    """建实例的工厂函数（默认 running 状态 + 三个 pending 待办）。"""

    def _make(*, started_at: datetime | None = None, status: str = "running") -> SopRun:
        started = started_at or datetime.now(timezone.utc) - timedelta(minutes=10)
        run = SopRun(
            org_id=ORG_ID,
            site_id=SITE_ID,
            created_by=ACTOR_ID,
            template_id=template.id,
            status=status,
            started_at=started,
            assignee_id=ASSIGNEE_ID,
            cancel_reason="既有取消原因" if status == "cancelled" else None,
            cancelled_at=started if status == "cancelled" else None,
        )
        session.add(run)
        session.flush()
        for spec in template.steps:
            session.add(
                SopStepState(
                    org_id=ORG_ID,
                    site_id=SITE_ID,
                    created_by=ACTOR_ID,
                    run_id=run.id,
                    step_id=spec["step_id"],
                    title=spec["title"],
                    status="pending",
                )
            )
        session.commit()
        return run

    return _make
