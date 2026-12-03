"""实例与待办服务：启动实例、待办状态机流转。

状态机（写死，不自创）：
  run:  running -> completed（所有待办 done/skipped 时自动）
        running -> cancelled（手动或事件）
  step: pending -> in_progress -> done | skipped
        pending/in_progress -> cancelled（取消实例时）
  已终态（completed/cancelled）的实例再取消 -> 409；
  已完成实例的待办不能再改 -> 409。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Sequence

from ..integrations.crm import TimelinePort
from ..models import SopRun, SopStepState, SopTemplate
from .finish import try_auto_complete

#: 启动时间线互动类型。
STARTED_INTERACTION = "sop_run.started"
#: 业务对象类型：SOP 实例。
RUN_OBJECT_TYPE = "sop_run"

#: 待办允许的流转（写死：pending -> in_progress -> done | skipped）。
STEP_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "pending": ("in_progress",),
    "in_progress": ("done", "skipped"),
    "done": (),
    "skipped": (),
    "cancelled": (),
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def start_run(
    *,
    session,
    template: SopTemplate,
    assignee_id: uuid.UUID,
    actor_id: uuid.UUID,
    org_id: uuid.UUID,
    site_id: uuid.UUID,
    timeline: TimelinePort,
    now: datetime | None = None,
) -> SopRun:
    """启动一个 SOP 实例：建待办行、置 running、写启动时间线。"""
    started_at = now or _utcnow()
    run = SopRun(
        org_id=org_id,
        site_id=site_id,
        created_by=actor_id,
        template_id=template.id,
        status="running",
        started_at=started_at,
        assignee_id=assignee_id,
    )
    session.add(run)
    session.flush()

    for index, spec in enumerate(template.steps or []):
        session.add(
            SopStepState(
                org_id=org_id,
                site_id=site_id,
                created_by=actor_id,
                run_id=run.id,
                step_id=str(spec.get("step_id") or f"step-{index + 1}"),
                title=str(spec.get("title") or spec.get("step_id") or f"步骤 {index + 1}"),
                status="pending",
                due_at=spec.get("due_at"),
            )
        )
    session.flush()

    timeline.write_interaction(
        object_type=RUN_OBJECT_TYPE,
        object_id=run.id,
        interaction_type=STARTED_INTERACTION,
        payload={
            "run_id": str(run.id),
            "template_id": str(template.id),
            "status": run.status,
            "started_at": started_at.isoformat(),
            "actor_id": str(actor_id),
        },
        occurred_at=started_at,
    )
    return run


def transition_step(
    *,
    session,
    run: SopRun,
    step: SopStepState,
    target_status: str,
    timeline: TimelinePort,
    actor_id: uuid.UUID,
    now: datetime | None = None,
) -> tuple[SopStepState, bool]:
    """流转单个待办状态；返回 (待办, 是否触发了实例收尾)。"""
    from ..errors import RunConflict, StepConflict

    if run.status in ("completed", "cancelled"):
        raise RunConflict(f"实例已处于终态 {run.status}，待办不能再修改")
    if target_status not in STEP_TRANSITIONS:
        raise StepConflict(f"未知的目标状态 {target_status}")
    allowed = STEP_TRANSITIONS.get(step.status, ())
    if target_status not in allowed:
        raise StepConflict(f"待办不能从 {step.status} 变更为 {target_status}")

    moment = now or _utcnow()
    if target_status == "in_progress":
        if step.started_at is None:
            step.started_at = moment
    elif target_status in ("done", "skipped"):
        if step.started_at is None:
            step.started_at = moment
        step.finished_at = moment
    step.status = target_status
    session.flush()

    completed = try_auto_complete(session=session, run=run, timeline=timeline, actor_id=actor_id, now=moment)
    return step, completed


def escalate_step(
    *,
    session,
    run: SopRun,
    step: SopStepState,
    now: datetime | None = None,
) -> SopStepState:
    """标记一次升级（escalated_at 非空即计入 escalation_count）。"""
    from ..errors import RunConflict

    if run.status in ("completed", "cancelled"):
        raise RunConflict(f"实例已处于终态 {run.status}，待办不能再修改")
    if step.escalated_at is None:
        step.escalated_at = now or _utcnow()
        session.flush()
    return step
