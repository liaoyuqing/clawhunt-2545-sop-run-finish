"""CRM 时间线端口（Port）与其实现。

依赖说明：本单依赖 S2-CRM（CRM 核心对象）。按统一技术约定「依赖其他工单的接口时，
用接口桩或 mock 先行」，这里把 CRM 时间线抽象为 TimelinePort 协议。
实现有两层：
  * InMemoryTimelinePort  纯内存桩，记录每次调用，便于 AC4 断言条数与类型；
  * DatabaseTimelinePort  落库实现（timeline_entry 表），联调时使用。
两者都实现同一协议，调用方只依赖协议。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol

#: 时间线互动类型取值（三个时点各一种）。
INTERACTION_TYPES = ("sop_run.started", "sop_run.completed", "sop_run.cancelled")


@dataclass(frozen=True)
class TimelineRecord:
    """一条时间线互动记录。"""

    object_type: str
    object_id: uuid.UUID
    interaction_type: str
    payload: dict[str, Any]
    occurred_at: datetime


class TimelinePort(Protocol):
    """CRM 时间线端口：写入互动记录并可回读。"""

    def write_interaction(
        self,
        *,
        object_type: str,
        object_id: uuid.UUID,
        interaction_type: str,
        payload: dict[str, Any] | None = None,
        occurred_at: datetime | None = None,
    ) -> TimelineRecord:
        """写一条互动记录，返回落库后的记录。"""

    def list_interactions(
        self, *, object_type: str, object_id: uuid.UUID
    ) -> list[TimelineRecord]:
        """按业务对象回读互动记录（时间正序）。"""


@dataclass
class InMemoryTimelinePort:
    """内存桩：记录每次调用，便于 AC4 断言条数与类型。"""

    records: list[TimelineRecord] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)

    def write_interaction(
        self,
        *,
        object_type: str,
        object_id: uuid.UUID,
        interaction_type: str,
        payload: dict[str, Any] | None = None,
        occurred_at: datetime | None = None,
    ) -> TimelineRecord:
        if interaction_type not in INTERACTION_TYPES:
            raise ValueError(f"未定义的互动类型: {interaction_type}")
        record = TimelineRecord(
            object_type=object_type,
            object_id=object_id,
            interaction_type=interaction_type,
            payload=dict(payload or {}),
            occurred_at=occurred_at or datetime.now(timezone.utc),
        )
        self.records.append(record)
        self.calls.append(
            {
                "object_type": object_type,
                "object_id": str(object_id),
                "interaction_type": interaction_type,
                "payload": record.payload,
            }
        )
        return record

    def list_interactions(
        self, *, object_type: str, object_id: uuid.UUID
    ) -> list[TimelineRecord]:
        return [
            r
            for r in self.records
            if r.object_type == object_type and r.object_id == object_id
        ]

    def reset(self) -> None:
        self.records.clear()
        self.calls.clear()


class DatabaseTimelinePort:
    """落库实现：把互动记录写入 timeline_entry 表。"""

    def __init__(self, session, *, org_id: uuid.UUID, site_id: uuid.UUID, actor_id: uuid.UUID):
        self._session = session
        self._org_id = org_id
        self._site_id = site_id
        self._actor_id = actor_id

    def write_interaction(
        self,
        *,
        object_type: str,
        object_id: uuid.UUID,
        interaction_type: str,
        payload: dict[str, Any] | None = None,
        occurred_at: datetime | None = None,
    ) -> TimelineRecord:
        from ..models import TimelineEntry

        entry = TimelineEntry(
            org_id=self._org_id,
            site_id=self._site_id,
            created_by=self._actor_id,
            object_type=object_type,
            object_id=object_id,
            interaction_type=interaction_type,
            payload=dict(payload or {}),
            occurred_at=occurred_at or datetime.now(timezone.utc),
        )
        self._session.add(entry)
        self._session.flush()
        return TimelineRecord(
            object_type=object_type,
            object_id=object_id,
            interaction_type=interaction_type,
            payload=entry.payload,
            occurred_at=entry.occurred_at,
        )

    def list_interactions(
        self, *, object_type: str, object_id: uuid.UUID
    ) -> list[TimelineRecord]:
        from ..models import TimelineEntry

        rows = (
            self._session.query(TimelineEntry)
            .filter(
                TimelineEntry.object_type == object_type,
                TimelineEntry.object_id == object_id,
                TimelineEntry.deleted_at.is_(None),
            )
            .order_by(TimelineEntry.occurred_at, TimelineEntry.created_at)
            .all()
        )
        return [
            TimelineRecord(
                object_type=r.object_type,
                object_id=r.object_id,
                interaction_type=r.interaction_type,
                payload=r.payload,
                occurred_at=r.occurred_at,
            )
            for r in rows
        ]


class RecordingTimelinePort:
    """记录型装饰器：把每次调用记到内存，同时透传给真实端口。

    用于「落库 + 断言」双需要：数据进 timeline_entry 表，调用序列留在内存里便于断言。
    """

    def __init__(self, inner: Any):
        self._inner = inner
        self.calls: list[dict[str, Any]] = []

    def write_interaction(self, **kwargs: Any) -> TimelineRecord:
        record = self._inner.write_interaction(**kwargs)
        self.calls.append(
            {
                "object_type": record.object_type,
                "object_id": str(record.object_id),
                "interaction_type": record.interaction_type,
                "payload": record.payload,
            }
        )
        return record

    def list_interactions(self, **kwargs: Any) -> list[TimelineRecord]:
        return self._inner.list_interactions(**kwargs)

    def reset(self) -> None:
        self.calls.clear()
