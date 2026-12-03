"""AC1（连库）：最后一个待办完成后实例变为 completed，metrics 各字段有值。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import Session

from app.integrations.crm import InMemoryTimelinePort
from app.integrations.notifier import InMemoryNotifier
from app.models import SopRun, SopStepState
from app.services.finish import complete_run
from app.services.runs import transition_step

pytestmark = pytest.mark.db

BASE = datetime(2026, 12, 3, 8, 0, 0, tzinfo=timezone.utc)


def _advance(session, run, step, target, timeline, start_moment, end_moment=None):
    """走完 pending -> in_progress -> 目标状态，模拟真实操作序列。"""
    transition_step(
        session=session,
        run=run,
        step=step,
        target_status="in_progress",
        timeline=timeline,
        actor_id=run.created_by,
        now=start_moment,
    )
    return transition_step(
        session=session,
        run=run,
        step=step,
        target_status=target,
        timeline=timeline,
        actor_id=run.created_by,
        now=end_moment or start_moment,
    )


def test_last_step_done_makes_run_completed_with_metrics(
    session: Session, run_factory, timeline: InMemoryTimelinePort, notifier: InMemoryNotifier
) -> None:
    run = run_factory(started_at=BASE)
    steps = {s.step_id: s for s in run.step_states}

    # s1：正常完成，耗时 20 秒
    _advance(session, run, steps["s1"], "done", timeline, BASE, BASE + timedelta(seconds=20))
    # s2：正常完成但晚于 due_at（due_at=40 秒），且升级过一次
    steps["s2"].due_at = BASE + timedelta(seconds=40)
    steps["s2"].escalated_at = BASE + timedelta(seconds=35)
    session.commit()
    _advance(session, run, steps["s2"], "done", timeline, BASE + timedelta(seconds=20), BASE + timedelta(seconds=50))
    assert run.status == "running"

    # s3：被跳过，due_at 已过 -> 记为逾期；跳过步骤耗时为 null
    steps["s3"].due_at = BASE + timedelta(seconds=30)
    session.commit()
    _advance(session, run, steps["s3"], "skipped", timeline, BASE + timedelta(seconds=50), BASE + timedelta(seconds=60))
    session.commit()

    assert run.status == "completed"
    assert run.completed_at is not None
    metrics = run.metrics
    assert metrics is not None
    assert metrics["total_duration_seconds"] == 60.0
    assert metrics["skipped_count"] == 1
    assert metrics["overdue_count"] == 2
    assert metrics["escalation_count"] == 1
    assert [item["step_id"] for item in metrics["per_step"]] == ["s1", "s2", "s3"]
    assert metrics["per_step"][0]["seconds"] == 20.0
    assert metrics["per_step"][1]["seconds"] == 30.0
    assert metrics["per_step"][2]["seconds"] is None


def test_run_not_completed_while_steps_pending(
    session: Session, run_factory, timeline: InMemoryTimelinePort
) -> None:
    run = run_factory(started_at=BASE)
    steps = {s.step_id: s for s in run.step_states}
    _advance(session, run, steps["s1"], "done", timeline, BASE, BASE + timedelta(seconds=10))
    session.commit()
    assert run.status == "running"
    assert run.metrics is None


def test_completed_run_step_change_conflicts(
    session: Session, run_factory, timeline: InMemoryTimelinePort
) -> None:
    from app.errors import RunConflict

    run = run_factory(started_at=BASE)
    steps = {s.step_id: s for s in run.step_states}
    for step_id in ("s1", "s2"):
        _advance(session, run, steps[step_id], "done", timeline, BASE, BASE + timedelta(seconds=10))
    _advance(session, run, steps["s3"], "skipped", timeline, BASE + timedelta(seconds=10), BASE + timedelta(seconds=20))
    session.commit()
    assert run.status == "completed"

    with pytest.raises(RunConflict) as exc:
        transition_step(
            session=session,
            run=run,
            step=steps["s1"],
            target_status="skipped",
            timeline=timeline,
            actor_id=run.created_by,
        )
    assert exc.value.status_code == 409


def test_complete_run_rejects_non_running(
    session: Session, run_factory, timeline: InMemoryTimelinePort
) -> None:
    from app.errors import RunConflict

    run = run_factory(started_at=BASE, status="cancelled")
    session.commit()
    with pytest.raises(RunConflict):
        complete_run(session=session, run=run, timeline=timeline, actor_id=run.created_by)


def test_pending_step_cannot_jump_straight_to_done(
    session: Session, run_factory, timeline: InMemoryTimelinePort
) -> None:
    from app.errors import StepConflict

    run = run_factory(started_at=BASE)
    steps = {s.step_id: s for s in run.step_states}
    with pytest.raises(StepConflict) as exc:
        transition_step(
            session=session,
            run=run,
            step=steps["s1"],
            target_status="done",
            timeline=timeline,
            actor_id=run.created_by,
        )
    assert exc.value.status_code == 409


def test_metrics_persisted_in_database(
    session: Session, run_factory, timeline: InMemoryTimelinePort
) -> None:
    run = run_factory(started_at=BASE)
    steps = {s.step_id: s for s in run.step_states}
    for step_id in ("s1", "s2", "s3"):
        _advance(session, run, steps[step_id], "done", timeline, BASE, BASE + timedelta(seconds=15))
    session.commit()
    session.expire_all()
    row = session.get(SopRun, run.id)
    assert row is not None
    assert row.status == "completed"
    assert row.metrics is not None
    assert row.metrics["total_duration_seconds"] == 15.0
    assert row.metrics["skipped_count"] == 0

