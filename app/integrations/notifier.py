"""通知端口（Port）与内存桩。

取消实例后需要通知执行人。本单只关心「有没有通知、通知了谁」，
因此以端口桩实现，默认 InMemoryNotifier，可断言调用过。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class Notification:
    """一条通知。"""

    recipient_id: str
    channel: str
    subject: str
    body: str
    payload: dict[str, Any] = field(default_factory=dict)


class NotifierPort(Protocol):
    """通知端口。"""

    def notify(self, notification: Notification) -> Notification:
        """发送一条通知。"""


@dataclass
class InMemoryNotifier:
    """内存桩：记录每次调用，便于断言通知过执行人。"""

    notifications: list[Notification] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)

    def notify(self, notification: Notification) -> Notification:
        self.notifications.append(notification)
        self.calls.append(
            {
                'recipient_id': notification.recipient_id,
                'channel': notification.channel,
                'subject': notification.subject,
            }
        )
        return notification

    def reset(self) -> None:
        self.notifications.clear()
        self.calls.clear()
