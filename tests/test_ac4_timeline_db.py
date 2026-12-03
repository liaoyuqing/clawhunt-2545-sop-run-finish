"""AC4（连库）：启动、完成、取消三个时点各写一条时间线记录（桩断言）。"""
from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from app.integrations.crm import InMemoryTimelinePort
from app.integrations.notifier import InMemoryNotifier
from app.services.cancel import cancel_run_manual
from app.services.finish import complete_run
from app.services.runs import start_run

pytestmark = pytest.mark.db


def _start(session, template, timeline):
    from tests.conftest import ACTOR_ID, ASSIGNEE_ID, ORG_ID, SITE_ID

    run = start_run(
        session=session,
        template=template,
        assignee_id=ASSIGNEE_ID,
        actor_id=ACTOR_ID,
        org_id=ORG_ID,
        site_id=SITE_ID,
        timeline=timeline,
    )
    session.commit()
    return run


def test_start_complete_write_one_timeline_each(
    session: Session, template, timeline: InMemoryTimelinePort, notifier: InMemoryNotifier
) -> None:
    from tests.conftest import ACTOR_ID

    run = _start(session, template, timeline)
    assert len(timeline.calls) == 1
    assert timeline.calls[0]["interaction_type"] == "sop_run.started"

    for step in run.step_states:
        step.status = "done"
    session.commit()
    complete_run(session=session, run=run, timeline=timeline, actor_id=ACTOR_ID)
    session.commit()

    assert len(timeline.calls) == 2
    assert timeline.calls[1]["interaction_type"] == "sop_run.completed"
    types = [c["interaction_type"] for c in timeline.calls]
    assert types == ["sop_run.started", "sop_run.completed"]
    assert all(c["object_type"] == "sop_run" for c in timeline.calls)
    assert all(c["object_id"] == str(run.id) for c in timeline.calls)


def test_start_cancel_write_one_timeline_each(
    session: Session, template, timeline: InMemoryTimelinePort, notifier: InMemoryNotifier
) -> None:
    from tests.conftest import ACTOR_ID

    run = _start(session, template, timeline)
    cancel_run_manual(
        session=session,
        run=run,
        reason="会员企业终止合作",
        timeline=timeline,
        notifier=notifier,
        actor_id=ACTOR_ID,
    )
    session.commit()

    assert len(timeline.calls) == 2
    types = [c["interaction_type"] for c in timeline.calls]
    assert types == ["sop_run.started", "sop_run.cancelled"]


def test_completed_run_rejects_cancel_so_no_third_timeline(
    session: Session, template, timeline: InMemoryTimelinePort, notifier: InMemoryNotifier
) -> None:
    """启动 -> 完成后再取消被 409 拦下，时间线仍只有两条。"""
    from app.errors import RunConflict
    from tests.conftest import ACTOR_ID

    run = _start(session, template, timeline)
    for step in run.step_states:
        step.status = "done"
    session.commit()
    complete_run(session=session, run=run, timeline=timeline, actor_id=ACTOR_ID)
    session.commit()
    with pytest.raises(RunConflict):
        cancel_run_manual(
            session=session,
            run=run,
            reason="完成后又取消",
            timeline=timeline,
            notifier=notifier,
            actor_id=ACTOR_ID,
        )
    types = [c["interaction_type"] for c in timeline.calls]
    assert types == ["sop_run.started", "sop_run.completed"]


def test_timeline_payload_contains_run_context(
    session: Session, template, timeline: InMemoryTimelinePort, notifier: InMemoryNotifier
) -> None:
    run = _start(session, template, timeline)
    started = timeline.calls[0]["payload"]
    assert started["run_id"] == str(run.id)
    assert started["template_id"] == str(template.id)
    assert started["status"] == "running"


def test_in_memory_port_rejects_unknown_interaction_type() -> None:
    import uuid

    from app.integrations.crm import InMemoryTimelinePort

    port = InMemoryTimelinePort()
    with pytest.raises(ValueError):
        port.write_interaction(
            object_type="sop_run",
            object_id=uuid.uuid4(),
            interaction_type="sop_run.unknown",
        )

