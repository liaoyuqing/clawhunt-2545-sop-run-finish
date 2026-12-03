"""SOP 实例完成、取消与时间线回写基线迁移

Revision ID: 0001_sop_run_finish_baseline
Revises:
Create Date: 2026-12-03

建表：sop_template / sop_run / sop_step_state / timeline_entry / sop_event_receipt。
CHECK 约束：实例状态枚举、待办状态枚举、取消必须带非空原因、completed 必须有完成时间。
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0001_sop_run_finish_baseline"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _common_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("org_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("site_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    ]


def upgrade() -> None:
    op.create_table(
        "sop_template",
        *_common_columns(),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("cancel_on", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("steps", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint(
            "jsonb_typeof(cancel_on) = 'array'",
            name="ck_sop_template_cancel_on_array",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(steps) = 'array'",
            name="ck_sop_template_steps_array",
        ),
    )

    op.create_table(
        "sop_run",
        *_common_columns(),
        sa.Column("template_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("metrics", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_reason", sa.Text(), nullable=True),
        sa.Column("cancel_source", sa.String(length=32), nullable=True),
        sa.Column("assignee_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(["template_id"], ["sop_template.id"]),
        sa.CheckConstraint(
            "status IN ('running', 'completed', 'cancelled')",
            name="ck_sop_run_status",
        ),
        sa.CheckConstraint(
            "status <> 'cancelled' OR (cancel_reason IS NOT NULL AND length(btrim(cancel_reason)) > 0)",
            name="ck_sop_run_cancelled_requires_reason",
        ),
        sa.CheckConstraint(
            "status <> 'completed' OR completed_at IS NOT NULL",
            name="ck_sop_run_completed_requires_completed_at",
        ),
    )
    op.create_index("ix_sop_run_org_site", "sop_run", ["org_id", "site_id"])
    op.create_index("ix_sop_run_template", "sop_run", ["template_id"])

    op.create_table(
        "sop_step_state",
        *_common_columns(),
        sa.Column("run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("step_id", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("escalated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["run_id"], ["sop_run.id"], ondelete="CASCADE"),
        sa.CheckConstraint(
            "status IN ('pending', 'in_progress', 'done', 'skipped', 'cancelled')",
            name="ck_sop_step_status",
        ),
        sa.UniqueConstraint("run_id", "step_id", name="uq_sop_step_state_run_step"),
    )
    op.create_index("ix_sop_step_state_run", "sop_step_state", ["run_id"])

    op.create_table(
        "timeline_entry",
        *_common_columns(),
        sa.Column("object_type", sa.String(length=32), nullable=False),
        sa.Column("object_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("interaction_type", sa.String(length=48), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_timeline_entry_object",
        "timeline_entry",
        ["object_type", "object_id"],
    )

    op.create_table(
        "sop_event_receipt",
        *_common_columns(),
        sa.Column("event_id", sa.String(length=128), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("outcome", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.UniqueConstraint("org_id", "event_id", name="uq_sop_event_receipt_org_event"),
    )


def downgrade() -> None:
    op.drop_table("sop_event_receipt")
    op.drop_index("ix_timeline_entry_object", table_name="timeline_entry")
    op.drop_table("timeline_entry")
    op.drop_index("ix_sop_step_state_run", table_name="sop_step_state")
    op.drop_table("sop_step_state")
    op.drop_index("ix_sop_run_template", table_name="sop_run")
    op.drop_index("ix_sop_run_org_site", table_name="sop_run")
    op.drop_table("sop_run")
    op.drop_table("sop_template")
