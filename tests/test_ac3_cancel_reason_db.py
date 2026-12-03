"""AC3（连库）：手动取消未填原因返回 422。"""
from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from app.errors import ReasonRequired, RunConflict
from app.integrations.crm import InMemoryTimelinePort
from app.integrations.notifier import InMemoryNotifier
from app.services.cancel import cancel_run_manual, normalize_reason

pytestmark = pytest.mark.db


@pytest.mark.parametrize("reason", [None, "", "   ", "\n\t"])
def test_blank_reason_raises_reason_required(
    session: Session, run_factory, reason, timeline: InMemoryTimelinePort, notifier: InMemoryNotifier
) -> None:
    run = run_factory()
    with pytest.raises(ReasonRequired) as exc:
        cancel_run_manual(
            session=session,
            run=run,
            reason=reason,
            timeline=timeline,
            notifier=notifier,
            actor_id=run.created_by,
        )
    assert exc.value.status_code == 422
    assert run.status == "running"


def test_normalize_reason_strips_whitespace() -> None:
    assert normalize_reason("  会员主动退出  ") == "会员主动退出"


def test_manual_cancel_cancels_open_steps_and_notifies(
    session: Session, run_factory, timeline: InMemoryTimelinePort, notifier: InMemoryNotifier
) -> None:
    run = run_factory()
    steps = {s.step_id: s for s in run.step_states}
    steps["s1"].status = "done"
    session.commit()

    cancel_run_manual(
        session=session,
        run=run,
        reason="会员企业主动撤回申请",
        timeline=timeline,
        notifier=notifier,
        actor_id=run.created_by,
    )
    session.commit()

    assert run.status == "cancelled"
    assert run.cancel_reason == "会员企业主动撤回申请"
    assert run.cancel_source == "manual"
    assert run.cancelled_at is not None
    by_id = {s.step_id: s.status for s in run.step_states}
    assert by_id["s1"] == "done"
    assert by_id["s2"] == "cancelled"
    assert by_id["s3"] == "cancelled"
    assert len(notifier.notifications) == 1
    assert notifier.notifications[0].recipient_id == str(run.assignee_id)


def test_cancel_twice_conflicts(
    session: Session, run_factory, timeline: InMemoryTimelinePort, notifier: InMemoryNotifier
) -> None:
    run = run_factory()
    cancel_run_manual(
        session=session,
        run=run,
        reason="第一次取消",
        timeline=timeline,
        notifier=notifier,
        actor_id=run.created_by,
    )
    session.commit()
    with pytest.raises(RunConflict) as exc:
        cancel_run_manual(
            session=session,
            run=run,
            reason="第二次取消",
            timeline=timeline,
            notifier=notifier,
            actor_id=run.created_by,
        )
    assert exc.value.status_code == 409


def test_cancel_completed_run_conflicts(
    session: Session, run_factory, timeline: InMemoryTimelinePort, notifier: InMemoryNotifier
) -> None:
    run = run_factory()
    run.status = "completed"
    run.completed_at = run.started_at
    session.commit()
    with pytest.raises(RunConflict) as exc:
        cancel_run_manual(
            session=session,
            run=run,
            reason="试图取消已完成实例",
            timeline=timeline,
            notifier=notifier,
            actor_id=run.created_by,
        )
    assert exc.value.status_code == 409
