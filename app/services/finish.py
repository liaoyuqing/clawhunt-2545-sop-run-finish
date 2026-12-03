"""收尾服务：实例完成判定、metrics 计算与完成时间线回写。

口径（本单交付约定，全文一致）：
  * 总耗时 total_duration_seconds = completed_at − started_at（秒，保留 3 位小数）；
  * 各步骤耗时 per_step = [{step_id, seconds, status}]，
    seconds = finished_at − started_at；被跳过的步骤 seconds 取 null（跳过没有执行时长）；
    已完成但缺时间戳的步骤 seconds 取 0.0；
  * 跳过数 skipped_count = status 为 skipped 的步骤数；
  * 逾期数 overdue_count = due_at 非空、且在 completed_at 之前已过期、
    且该步骤未在 due_at 之前完成的步骤数（finished_at 为空或晚于 due_at 都算逾期）；
  * 升级次数 escalation_count = escalated_at 非空的步骤行数。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Iterable, Sequence

from ..integrations.crm import TimelinePort
from ..models import SopRun, SopStepState

#: 完成时间线互动类型。
COMPLETED_INTERACTION = 'sop_run.completed'
#: 业务对象类型：SOP 实例。
RUN_OBJECT_TYPE = 'sop_run'


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _seconds_between(start: datetime | None, end: datetime | None) -> float | None:
    """两个时间点之间的秒数；缺任一端返回 None。"""
    if start is None or end is None:
        return None
    return round((end - start).total_seconds(), 3)


def compute_metrics(
    *,
    started_at: datetime,
    completed_at: datetime,
    steps: Sequence[SopStepState],
) -> dict[str, Any]:
    """按统一口径计算实例 metrics。

    只依赖入参，不读全局状态，便于单元测试直接验证边界。
    """
    per_step: list[dict[str, Any]] = []
    skipped_count = 0
    overdue_count = 0
    escalation_count = 0

    for step in steps:
        if step.status == 'skipped':
            skipped_count += 1
            seconds: float | None = None
        else:
            seconds = _seconds_between(step.started_at, step.finished_at)
            if seconds is None and step.finished_at is not None:
                seconds = 0.0

        if step.escalated_at is not None:
            escalation_count += 1

        if (
            step.due_at is not None
            and step.due_at < completed_at
            and (step.finished_at is None or step.finished_at > step.due_at)
        ):
            overdue_count += 1

        per_step.append(
            {
                'step_id': step.step_id,
                'seconds': seconds,
                'status': step.status,
            }
        )

    return {
        'total_duration_seconds': _seconds_between(started_at, completed_at),
        'per_step': per_step,
        'skipped_count': skipped_count,
        'overdue_count': overdue_count,
        'escalation_count': escalation_count,
    }


def all_steps_finished(steps: Iterable[SopStepState]) -> bool:
    """所有待办是否都已处于 done 或 skipped。"""
    items = list(steps)
    if not items:
        return False
    return all(step.status in ('done', 'skipped') for step in items)


def complete_run(
    *,
    session,
    run: SopRun,
    timeline: TimelinePort,
    actor_id: uuid.UUID,
    now: datetime | None = None,
) -> SopRun:
    """把实例收尾为 completed：写 metrics、落 completed_at、写完成时间线。

    调用前提：run.status == 'running' 且所有待办已 done/skipped。
    """
    if run.status != 'running':
        from ..errors import RunConflict

        raise RunConflict(f'实例状态为 {run.status}，不能收尾')

    finished_at = now or _utcnow()
    steps = list(run.step_states)
    run.metrics = compute_metrics(
        started_at=run.started_at,
        completed_at=finished_at,
        steps=steps,
    )
    run.completed_at = finished_at
    run.status = 'completed'
    session.flush()

    timeline.write_interaction(
        object_type=RUN_OBJECT_TYPE,
        object_id=run.id,
        interaction_type=COMPLETED_INTERACTION,
        payload={
            'run_id': str(run.id),
            'template_id': str(run.template_id),
            'status': run.status,
            'completed_at': finished_at.isoformat(),
            'metrics': run.metrics,
            'actor_id': str(actor_id),
        },
        occurred_at=finished_at,
    )
    return run


def try_auto_complete(
    *,
    session,
    run: SopRun,
    timeline: TimelinePort,
    actor_id: uuid.UUID,
    now: datetime | None = None,
) -> bool:
    """若所有待办已 done/skipped 则自动收尾；否则不动作。

    返回是否发生了收尾。
    """
    if run.status != 'running':
        return False
    if not all_steps_finished(run.step_states):
        return False
    complete_run(session=session, run=run, timeline=timeline, actor_id=actor_id, now=now)
    return True
