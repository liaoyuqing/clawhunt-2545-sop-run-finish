"""AC1：最后一个待办完成后实例变为 completed，metrics 各字段有值。

本文件是不连数据库的纯逻辑用例（marker: notdb），用轻量替身对象验证口径。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import pytest

from app.services.finish import all_steps_finished, compute_metrics

pytestmark = pytest.mark.notdb

BASE = datetime(2026, 12, 3, 8, 0, 0, tzinfo=timezone.utc)


@dataclass
class FakeStep:
    """待办替身：只带 metrics 计算需要的字段。"""

    step_id: str
    status: str
    started_at: datetime | None = None
    finished_at: datetime | None = None
    due_at: datetime | None = None
    escalated_at: datetime | None = None


def test_metrics_fields_all_present_and_valued() -> None:
    steps = [
        FakeStep("s1", "done", BASE, BASE + timedelta(seconds=30)),
        FakeStep("s2", "done", BASE + timedelta(seconds=40), BASE + timedelta(seconds=100)),
    ]
    metrics = compute_metrics(started_at=BASE, completed_at=BASE + timedelta(seconds=120), steps=steps)
    assert metrics["total_duration_seconds"] == 120.0
    assert metrics["skipped_count"] == 0
    assert metrics["overdue_count"] == 0
    assert metrics["escalation_count"] == 0
    assert len(metrics["per_step"]) == 2
    assert metrics["per_step"][0] == {"step_id": "s1", "seconds": 30.0, "status": "done"}
    assert metrics["per_step"][1]["seconds"] == 60.0


def test_skipped_step_seconds_is_null() -> None:
    steps = [FakeStep("s1", "skipped", None, None)]
    metrics = compute_metrics(started_at=BASE, completed_at=BASE + timedelta(seconds=10), steps=steps)
    assert metrics["skipped_count"] == 1
    assert metrics["per_step"][0]["seconds"] is None


def test_overdue_count_counts_late_and_unfinished() -> None:
    steps = [
        FakeStep("s1", "done", BASE, BASE + timedelta(seconds=10), due_at=BASE + timedelta(seconds=5)),
        FakeStep("s2", "done", BASE, BASE + timedelta(seconds=20), due_at=BASE + timedelta(seconds=30)),
        FakeStep("s3", "skipped", None, None, due_at=BASE + timedelta(seconds=1)),
    ]
    metrics = compute_metrics(started_at=BASE, completed_at=BASE + timedelta(seconds=60), steps=steps)
    # s1 晚于 due_at -> 逾期；s2 在 due_at 之前完成 -> 不逾期；s3 被跳过且 due_at 已过 -> 逾期
    assert metrics["overdue_count"] == 2


def test_escalation_count_counts_escalated_rows() -> None:
    steps = [
        FakeStep("s1", "done", BASE, BASE + timedelta(seconds=5), escalated_at=BASE + timedelta(seconds=3)),
        FakeStep("s2", "done", BASE, BASE + timedelta(seconds=5)),
    ]
    metrics = compute_metrics(started_at=BASE, completed_at=BASE + timedelta(seconds=10), steps=steps)
    assert metrics["escalation_count"] == 1


def test_all_steps_finished_true_only_for_done_or_skipped() -> None:
    assert all_steps_finished([FakeStep("s1", "done"), FakeStep("s2", "skipped")]) is True
    assert all_steps_finished([FakeStep("s1", "done"), FakeStep("s2", "pending")]) is False
    assert all_steps_finished([FakeStep("s1", "cancelled")]) is False
    assert all_steps_finished([]) is False
