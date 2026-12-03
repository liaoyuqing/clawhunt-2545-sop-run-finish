"""HTTP 层（连库）：取消接口 422 / 409 / 成功路径，以及事件接口。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.events import sign_payload

pytestmark = pytest.mark.db


def test_cancel_without_reason_returns_422(
    session: Session, run_factory, client: TestClient
) -> None:
    run = run_factory()
    resp = client.post(f"/api/sop/runs/{run.id}/cancel", json={})
    assert resp.status_code == 422
    body = resp.json()
    assert body["error"]["code"] == "sop_run.reason_required"


def test_cancel_with_blank_reason_returns_422(
    session: Session, run_factory, client: TestClient
) -> None:
    run = run_factory()
    resp = client.post(f"/api/sop/runs/{run.id}/cancel", json={"reason": "   "})
    assert resp.status_code == 422


def test_cancel_with_reason_returns_200_and_cancels(
    session: Session, run_factory, client: TestClient, notifier
) -> None:
    run = run_factory()
    resp = client.post(f"/api/sop/runs/{run.id}/cancel", json={"reason": "会员企业撤回入驻申请"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["run"]["status"] == "cancelled"
    assert body["run"]["cancel_reason"] == "会员企业撤回入驻申请"
    assert body["run"]["cancel_source"] == "manual"
    assert [s["status"] for s in body["run"]["steps"]] == ["cancelled", "cancelled", "cancelled"]
    assert len(notifier.notifications) == 1


def test_cancel_missing_run_returns_404(client: TestClient) -> None:
    resp = client.post("/api/sop/runs/9f0b9f3e-0000-4000-8000-000000000000/cancel", json={"reason": "x"})
    assert resp.status_code == 404


def test_cancel_twice_returns_409(
    session: Session, run_factory, client: TestClient
) -> None:
    run = run_factory()
    first = client.post(f"/api/sop/runs/{run.id}/cancel", json={"reason": "第一次"})
    assert first.status_code == 200
    second = client.post(f"/api/sop/runs/{run.id}/cancel", json={"reason": "第二次"})
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "sop_run.conflict"


def test_transition_endpoint_auto_completes_run(
    session: Session, run_factory, client: TestClient
) -> None:
    run = run_factory()
    for step_id in ("s1", "s2", "s3"):
        started = client.post(f"/api/sop/runs/{run.id}/steps/{step_id}/transition", json={"status": "in_progress"})
        assert started.status_code == 200
        resp = client.post(f"/api/sop/runs/{run.id}/steps/{step_id}/transition", json={"status": "done"})
        assert resp.status_code == 200
    body = client.get(f"/api/sop/runs/{run.id}").json()
    assert body["run"]["status"] == "completed"
    assert body["run"]["metrics"]["total_duration_seconds"] is not None
    assert body["run"]["metrics"]["skipped_count"] == 0


def test_event_endpoint_cancels_and_duplicate_is_idempotent(
    session: Session, run_factory, template, client: TestClient, timeline
) -> None:
    run = run_factory()
    payload = {"event_id": "evt-http-1", "event_type": "event.cancelled", "run_id": str(run.id)}
    signature = sign_payload(payload, "test-signing-key-2545")
    body = dict(payload)
    body["signature"] = signature
    first = client.post("/api/sop/events", json=body)
    assert first.status_code == 200
    assert first.json()["event"]["outcome"] == "cancelled"
    assert first.json()["run"]["status"] == "cancelled"

    writes = len(timeline.calls)
    second = client.post("/api/sop/events", json=body)
    assert second.status_code == 200
    assert second.json()["event"]["outcome"] == "duplicate"
    assert len(timeline.calls) == writes


def test_event_endpoint_rejects_bad_signature(
    session: Session, run_factory, client: TestClient
) -> None:
    run = run_factory()
    resp = client.post(
        "/api/sop/events",
        json={"event_id": "evt-http-2", "event_type": "event.cancelled", "run_id": str(run.id), "signature": "deadbeef"},
    )
    assert resp.status_code == 401


def test_healthz_ok(client: TestClient) -> None:
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}

def test_transition_endpoint_rejects_illegal_jump(
    session: Session, run_factory, client: TestClient
) -> None:
    run = run_factory()
    resp = client.post(f"/api/sop/runs/{run.id}/steps/s1/transition", json={"status": "done"})
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "sop_step.conflict"


def test_escalate_endpoint_marks_escalated_at(
    session: Session, run_factory, client: TestClient
) -> None:
    run = run_factory()
    resp = client.post(f"/api/sop/runs/{run.id}/steps/s1/escalate")
    assert resp.status_code == 200
    step = next(s for s in resp.json()["run"]["steps"] if s["step_id"] == "s1")
    assert step["escalated_at"] is not None
