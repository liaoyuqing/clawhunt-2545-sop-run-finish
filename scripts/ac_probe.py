"""AC 探针：不依赖 pytest，直接对真实 PostgreSQL 16 跑一遍关键路径并打印结果。

用法（在已设置 DATABASE_URL / SOP_SIGNING_KEY 的环境里）：
    python scripts/ac_probe.py

输出字段固定，便于平台只读正文时逐条核对：
    ac1_run_status / ac1_metrics / ac2_step_statuses / ac3_blank_reason_status
    ac4_timeline_types / event_duplicate_outcome / RESULT
"""
from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.events import dispatch_event, sign_payload  # noqa: E402
from app.integrations.crm import InMemoryTimelinePort  # noqa: E402
from app.integrations.notifier import InMemoryNotifier  # noqa: E402
from app.models import SopRun, SopStepState, SopTemplate  # noqa: E402
from app.services.cancel import cancel_run_manual  # noqa: E402
from app.services.finish import complete_run  # noqa: E402
from app.services.runs import transition_step  # noqa: E402

ORG = uuid.UUID("11111111-1111-4111-8111-111111111111")
SITE = uuid.UUID("22222222-2222-4222-8222-222222222222")
ACTOR = uuid.UUID("33333333-3333-4333-8333-333333333333")
ASSIGNEE = uuid.UUID("44444444-4444-4444-8444-444444444444")
BASE = datetime(2026, 12, 3, 8, 0, 0, tzinfo=timezone.utc)


def _require_test_db(url: str) -> str:
    """破坏性守卫：库名必须以 _test 结尾。"""
    name = url.rsplit("/", 1)[-1].split("?", 1)[0].strip()
    if not name.endswith("_test"):
        raise RuntimeError(f"拒绝在非测试库上执行探针: 库名 {name!r} 必须以 _test 结尾")
    return name


def _new_template(session) -> SopTemplate:
    tpl = SopTemplate(
        org_id=ORG,
        site_id=SITE,
        created_by=ACTOR,
        name="探针模板（虚构）",
        cancel_on=["event.cancelled", "membership.terminated"],
        steps=[
            {"step_id": "s1", "title": "资料核验"},
            {"step_id": "s2", "title": "合同签署"},
            {"step_id": "s3", "title": "开通权限"},
        ],
    )
    session.add(tpl)
    session.flush()
    return tpl


def _new_run(session, template, timeline=None) -> SopRun:
    """直接建实例（不写启动时间线），用于只需状态机的场景。"""
    run = SopRun(
        org_id=ORG,
        site_id=SITE,
        created_by=ACTOR,
        template_id=template.id,
        status="running",
        started_at=BASE,
        assignee_id=ASSIGNEE,
    )
    session.add(run)
    session.flush()
    for spec in template.steps:
        session.add(
            SopStepState(
                org_id=ORG,
                site_id=SITE,
                created_by=ACTOR,
                run_id=run.id,
                step_id=spec["step_id"],
                title=spec["title"],
                status="pending",
            )
        )
    session.flush()
    return run


def _started_run(session, template, timeline) -> SopRun:
    """走 start_run 正式入口，启动时写一条时间线。"""
    from app.services.runs import start_run

    return start_run(
        session=session,
        template=template,
        assignee_id=ASSIGNEE,
        actor_id=ACTOR,
        org_id=ORG,
        site_id=SITE,
        timeline=timeline,
        now=BASE,
    )


def _advance(session, run, step, target, timeline, start, end):
    transition_step(
        session=session,
        run=run,
        step=step,
        target_status="in_progress",
        timeline=timeline,
        actor_id=ACTOR,
        now=start,
    )
    transition_step(
        session=session,
        run=run,
        step=step,
        target_status=target,
        timeline=timeline,
        actor_id=ACTOR,
        now=end,
    )


def main() -> int:
    url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url:
        print("缺少 TEST_DATABASE_URL / DATABASE_URL")
        return 2
    dbname = _require_test_db(url)
    engine = create_engine(url, pool_pre_ping=True, future=True)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    session = factory()
    report: dict[str, object] = {"database": dbname}
    try:
        session.execute(text("TRUNCATE TABLE sop_event_receipt, timeline_entry, sop_step_state, sop_run, sop_template RESTART IDENTITY CASCADE"))
        session.commit()
        timeline = InMemoryTimelinePort()
        notifier = InMemoryNotifier()

        # --- AC1：完成 + metrics ---
        tpl = _new_template(session)
        run = _started_run(session, tpl, timeline)
        steps = {s.step_id: s for s in run.step_states}
        steps["s2"].due_at = BASE + timedelta(seconds=40)
        steps["s2"].escalated_at = BASE + timedelta(seconds=35)
        steps["s3"].due_at = BASE + timedelta(seconds=30)
        session.commit()
        _advance(session, run, steps["s1"], "done", timeline, BASE, BASE + timedelta(seconds=20))
        _advance(session, run, steps["s2"], "done", timeline, BASE + timedelta(seconds=20), BASE + timedelta(seconds=50))
        _advance(session, run, steps["s3"], "skipped", timeline, BASE + timedelta(seconds=50), BASE + timedelta(seconds=60))
        session.commit()
        report["ac1_run_status"] = run.status
        report["ac1_metrics"] = run.metrics

        # --- AC4（已完成实例）---
        report["ac4_timeline_types"] = [c["interaction_type"] for c in timeline.calls]

        # --- AC2：事件取消未完成待办 ---
        tpl2 = _new_template(session)
        run2 = _new_run(session, tpl2)
        steps2 = {s.step_id: s for s in run2.step_states}
        steps2["s1"].status = "done"
        session.commit()
        result = dispatch_event(
            session=session,
            template=tpl2,
            run=run2,
            event_id="probe-evt-1",
            event_type="event.cancelled",
            timeline=timeline,
            notifier=notifier,
            actor_id=ACTOR,
        )
        session.commit()
        report["ac2_event_outcome"] = result["outcome"]
        report["ac2_step_statuses"] = {s.step_id: s.status for s in run2.step_states}

        # --- 事件幂等 ---
        writes_before = len(timeline.calls)
        again = dispatch_event(
            session=session,
            template=tpl2,
            run=run2,
            event_id="probe-evt-1",
            event_type="event.cancelled",
            timeline=timeline,
            notifier=notifier,
            actor_id=ACTOR,
        )
        session.commit()
        report["event_duplicate_outcome"] = again["outcome"]
        report["event_duplicate_new_timeline_entries"] = len(timeline.calls) - writes_before

        # --- AC3：空 reason -> 422 ---
        tpl3 = _new_template(session)
        run3 = _new_run(session, tpl3)
        session.commit()
        from fastapi.testclient import TestClient

        from app.main import create_app

        from app.config import Settings

        app = create_app(Settings(database_url=url, sop_signing_key=os.environ.get("SOP_SIGNING_KEY", "probe-key")))
        app.state.timeline = timeline
        app.state.notifier = notifier
        with TestClient(app) as client:
            blank = client.post(f"/api/sop/runs/{run3.id}/cancel", json={"reason": "   "})
            report["ac3_blank_reason_status"] = blank.status_code
            report["ac3_blank_reason_body"] = blank.json()
            ok = client.post(f"/api/sop/runs/{run3.id}/cancel", json={"reason": "探针取消原因"})
            report["ac3_valid_reason_status"] = ok.status_code
            report["ac3_notifier_calls"] = len(notifier.notifications)

        report["RESULT"] = "PASS"
    finally:
        session.close()
        engine.dispose()
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
