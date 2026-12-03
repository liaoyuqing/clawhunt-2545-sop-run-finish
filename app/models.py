"""ORM 模型：sop_template / sop_run / sop_step_state / timeline_entry / sop_event_receipt。

统一技术约定：业务表统一含 id(UUID)、org_id、site_id、created_at、created_by、
updated_at、deleted_at（软删除）。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base

#: 实例状态取值（写死，不自创）。
RUN_STATUSES = ("running", "completed", "cancelled")
#: 待办状态取值（写死，不自创）。
STEP_STATUSES = ("pending", "in_progress", "done", "skipped", "cancelled")
#: 待办终态集合。
STEP_TERMINAL = ("done", "skipped", "cancelled")
#: 实例终态集合。
RUN_TERMINAL = ("completed", "cancelled")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TimestampMixin:
    """统一的主键、租户字段与时间戳（软删除）。"""

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    created_by: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SopTemplate(Base, TimestampMixin):
    """SOP 模板：步骤清单与事件取消列表 cancel_on。"""

    __tablename__ = "sop_template"

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    cancel_on: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    steps: Mapped[list[dict]] = mapped_column(JSONB, nullable=False, default=list)

    __table_args__ = (
        CheckConstraint(
            "jsonb_typeof(cancel_on) = 'array'",
            name="ck_sop_template_cancel_on_array",
        ),
        CheckConstraint(
            "jsonb_typeof(steps) = 'array'",
            name="ck_sop_template_steps_array",
        ),
    )


class SopRun(Base, TimestampMixin):
    """SOP 实例：一次模板执行的主记录。"""

    __tablename__ = "sop_run"

    template_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sop_template.id"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")
    metrics: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancel_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    assignee_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)

    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'completed', 'cancelled')",
            name="ck_sop_run_status",
        ),
        CheckConstraint(
            "status <> 'cancelled' OR (cancel_reason IS NOT NULL AND length(btrim(cancel_reason)) > 0)",
            name="ck_sop_run_cancelled_requires_reason",
        ),
        CheckConstraint(
            "status <> 'completed' OR completed_at IS NOT NULL",
            name="ck_sop_run_completed_requires_completed_at",
        ),
        Index("ix_sop_run_org_site", "org_id", "site_id"),
        Index("ix_sop_run_template", "template_id"),
    )

    template: Mapped[SopTemplate] = relationship("SopTemplate", lazy="joined")
    step_states: Mapped[list["SopStepState"]] = relationship(
        "SopStepState", back_populates="run", cascade="all, delete-orphan", lazy="selectin"
    )


class SopStepState(Base, TimestampMixin):
    """SOP 实例下的待办（步骤）状态。"""

    __tablename__ = "sop_step_state"

    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sop_run.id", ondelete="CASCADE"), nullable=False
    )
    step_id: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'in_progress', 'done', 'skipped', 'cancelled')",
            name="ck_sop_step_status",
        ),
        UniqueConstraint("run_id", "step_id", name="uq_sop_step_state_run_step"),
        Index("ix_sop_step_state_run", "run_id"),
    )

    run: Mapped[SopRun] = relationship("SopRun", back_populates="step_states")


class TimelineEntry(Base, TimestampMixin):
    """业务对象时间线互动记录（CRM 时间线端口的落库实现）。"""

    __tablename__ = "timeline_entry"

    object_type: Mapped[str] = mapped_column(String(32), nullable=False)
    object_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    interaction_type: Mapped[str] = mapped_column(String(48), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        Index("ix_timeline_entry_object", "object_type", "object_id"),
    )


class SopEventReceipt(Base, TimestampMixin):
    """事件投递回执：按 (org_id, event_id) 唯一，保证事件取消幂等。"""

    __tablename__ = "sop_event_receipt"

    event_id: Mapped[str] = mapped_column(String(128), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    outcome: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)

    __table_args__ = (
        UniqueConstraint("org_id", "event_id", name="uq_sop_event_receipt_org_event"),
    )
