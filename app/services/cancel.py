"""取消服务：手动取消与事件取消。

规则（本单交付约定）：
  * 手动取消：POST /api/sop/runs/{id}/cancel，body {"reason"}；reason 缺失或空白 -> 422；
  * 事件取消：模板配置 cancel_on 列表命中事件类型即取消；
  * 取消时把未完成待办（pending / in_progress）全部置为 cancelled，done/skipped 不动；
  * 已终态（completed / cancelled）实例再取消 -> 409；
  * 取消后通知执行人（通知端口桩，可断言调用过）。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from ..integrations.crm import TimelinePort
from ..integrations.notifier import Notification, NotifierPort
from ..models import SopRun, SopStepState

#: 取消时间线互动类型。
CANCELLED_INTERACTION = "sop_run.cancelled"
#: 业务对象类型：SOP 实例。
RUN_OBJECT_TYPE = "sop_run"
#: 取消来源：主管手动。
SOURCE_MANUAL = "manual"
#: 取消来源：事件。
SOURCE_EVENT = "event"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def normalize_reason(reason: Any) -> str:
    """规范化取消原因；缺失或空白抛 ReasonRequired（HTTP 422）。"""
    from ..errors import ReasonRequired

    if reason is None:
        raise ReasonRequired("取消原因不能为空")
    if not isinstance(reason, str):
        raise ReasonRequired("取消原因必须是字符串")
    text = reason.strip()
    if not text:
        raise ReasonRequired("取消原因不能为空")
    return text


def _cancel_open_steps(run: SopRun, now: datetime) -> list[str]:
    """把未完成待办置为 cancelled，返回被取消的 step_id 列表。"""
    cancelled: list[str] = []
    for step in run.step_states:
        if step.status in ("pending", "in_progress"):
            step.status = "cancelled"
            if step.finished_at is None:
                step.finished_at = now
            cancelled.append(step.step_id)
    return cancelled


def cancel_run(
    *,
    session,
    run: SopRun,
    reason: str,
    source: str,
    timeline: TimelinePort,
    notifier: NotifierPort,
    actor_id: uuid.UUID,
    now: datetime | None = None,
) -> SopRun:
    """取消运行中的实例。

    手动取消与事件取消共用这条路径，保证行为一致；
    事件侧的幂等由 SopEventReceipt 唯一约束负责（同一事件重复投递不再改状态、不再写时间线）。
    """
    from ..errors import RunConflict

    if run.status in ("completed", "cancelled"):
        raise RunConflict(f"实例已处于终态 {run.status}，不能再取消")

    cancelled_at = now or _utcnow()
    cancelled_steps = _cancel_open_steps(run, cancelled_at)
    run.status = "cancelled"
    run.cancelled_at = cancelled_at
    run.cancel_reason = reason
    run.cancel_source = source
    session.flush()

    timeline.write_interaction(
        object_type=RUN_OBJECT_TYPE,
        object_id=run.id,
        interaction_type=CANCELLED_INTERACTION,
        payload={
            "run_id": str(run.id),
            "template_id": str(run.template_id),
            "status": run.status,
            "cancelled_at": cancelled_at.isoformat(),
            "cancel_reason": reason,
            "cancel_source": source,
            "cancelled_step_ids": cancelled_steps,
            "actor_id": str(actor_id),
        },
        occurred_at=cancelled_at,
    )

    notifier.notify(
        Notification(
            recipient_id=str(run.assignee_id),
            channel="inbox",
            subject="SOP 实例已取消",
            body=f"实例 {run.id} 已取消，原因：{reason}",
            payload={
                "run_id": str(run.id),
                "status": run.status,
                "cancel_reason": reason,
                "cancel_source": source,
                "cancelled_step_ids": cancelled_steps,
            },
        )
    )
    return run


def cancel_run_manual(
    *,
    session,
    run: SopRun,
    reason: Any,
    timeline: TimelinePort,
    notifier: NotifierPort,
    actor_id: uuid.UUID,
    now: datetime | None = None,
) -> SopRun:
    """主管手动取消：原因缺失或空白直接 422。"""
    text = normalize_reason(reason)
    return cancel_run(
        session=session,
        run=run,
        reason=text,
        source=SOURCE_MANUAL,
        timeline=timeline,
        notifier=notifier,
        actor_id=actor_id,
        now=now,
    )
