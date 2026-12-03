"""AC2（连库）：cancel_on 事件到达后未完成待办全部变为 cancelled。

同时覆盖事件取消的幂等：同一事件重复投递不能写两条时间线。
"""
from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from app.events import dispatch_event
from app.integrations.crm import InMemoryTimelinePort
from app.integrations.notifier import InMemoryNotifier
from app.models import SopStepState

pytestmark = pytest.mark.db


def test_event_cancel_marks_all_open_steps_cancelled(
    session: Session, run_factory, template, timeline: InMemoryTimelinePort, notifier: InMemoryNotifier
) -> None:
    run = run_factory()
    steps = {s.step_id: s for s in run.step_states}
    steps["s1"].status = "done"
    steps["s2"].status = "in_progress"
    session.commit()

    result = dispatch_event(
        session=session,
        template=template,
        run=run,
        event_id="evt-2545-001",
        event_type="event.cancelled",
        timeline=timeline,
        notifier=notifier,
        actor_id=run.created_by,
    )
    session.commit()

    assert result["outcome"] == "cancelled"
    assert run.status == "cancelled"
    assert run.cancel_source == "event"
    assert run.cancel_reason and "event.cancelled" in run.cancel_reason
    by_id = {s.step_id: s.status for s in run.step_states}
    assert by_id["s1"] == "done"
    assert by_id["s2"] == "cancelled"
    assert by_id["s3"] == "cancelled"
    assert result["cancelled_steps"] == ["s2", "s3"]


def test_membership_terminated_event_also_cancels(
    session: Session, run_factory, template, timeline: InMemoryTimelinePort, notifier: InMemoryNotifier
) -> None:
    run = run_factory()
    result = dispatch_event(
        session=session,
        template=template,
        run=run,
        event_id="evt-2545-002",
        event_type="membership.terminated",
        timeline=timeline,
        notifier=notifier,
        actor_id=run.created_by,
    )
    session.commit()
    assert result["outcome"] == "cancelled"
    assert run.status == "cancelled"


def test_event_not_in_cancel_on_is_ignored(
    session: Session, run_factory, template, timeline: InMemoryTimelinePort, notifier: InMemoryNotifier
) -> None:
    run = run_factory()
    result = dispatch_event(
        session=session,
        template=template,
        run=run,
        event_id="evt-2545-003",
        event_type="member.updated",
        timeline=timeline,
        notifier=notifier,
        actor_id=run.created_by,
    )
    session.commit()
    assert result["outcome"] == "ignored"
    assert run.status == "running"
    assert timeline.calls == []


def test_duplicate_event_delivery_is_idempotent(
    session: Session, run_factory, template, timeline: InMemoryTimelinePort, notifier: InMemoryNotifier
) -> None:
    run = run_factory()
    first = dispatch_event(
        session=session,
        template=template,
        run=run,
        event_id="evt-2545-dup",
        event_type="event.cancelled",
        timeline=timeline,
        notifier=notifier,
        actor_id=run.created_by,
    )
    session.commit()
    assert first["outcome"] == "cancelled"
    cancelled_writes = len(timeline.calls)
    notified = len(notifier.notifications)
    assert cancelled_writes == 1

    second = dispatch_event(
        session=session,
        template=template,
        run=run,
        event_id="evt-2545-dup",
        event_type="event.cancelled",
        timeline=timeline,
        notifier=notifier,
        actor_id=run.created_by,
    )
    session.commit()
    assert second["outcome"] == "duplicate"
    # 幂等：重复投递不新增时间线、不新增通知、不改状态
    assert len(timeline.calls) == cancelled_writes
    assert len(notifier.notifications) == notified
    assert run.status == "cancelled"


def test_event_on_completed_run_does_not_write_second_timeline(
    session: Session, run_factory, template, timeline: InMemoryTimelinePort, notifier: InMemoryNotifier
) -> None:
    from app.services.finish import complete_run

    run = run_factory()
    for step in run.step_states:
        step.status = "done"
    session.commit()
    complete_run(session=session, run=run, timeline=timeline, actor_id=run.created_by)
    session.commit()
    before = len(timeline.calls)

    result = dispatch_event(
        session=session,
        template=template,
        run=run,
        event_id="evt-2545-004",
        event_type="event.cancelled",
        timeline=timeline,
        notifier=notifier,
        actor_id=run.created_by,
    )
    session.commit()
    assert result["outcome"] == "ignored"
    assert len(timeline.calls) == before


def test_event_cancel_persists_step_states_to_db(
    session: Session, run_factory, template, timeline: InMemoryTimelinePort, notifier: InMemoryNotifier
) -> None:
    run = run_factory()
    dispatch_event(
        session=session,
        template=template,
        run=run,
        event_id="evt-2545-005",
        event_type="event.cancelled",
        timeline=timeline,
        notifier=notifier,
        actor_id=run.created_by,
    )
    session.commit()
    session.expire_all()
    rows = (
        session.query(SopStepState)
        .filter(SopStepState.run_id == run.id)
        .order_by(SopStepState.step_id)
        .all()
    )
    assert [row.status for row in rows] == ["cancelled", "cancelled", "cancelled"]
