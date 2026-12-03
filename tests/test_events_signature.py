"""事件签名校验：缺失或不匹配一律拒绝。"""
from __future__ import annotations

import pytest

from app.events import sign_payload, verify_signature

pytestmark = pytest.mark.notdb


def test_valid_signature_passes() -> None:
    payload = {"event_id": "e-1", "event_type": "event.cancelled"}
    sig = sign_payload(payload, "key-2545")
    assert verify_signature(payload, "key-2545", sig) is True


def test_wrong_key_fails() -> None:
    payload = {"event_id": "e-1", "event_type": "event.cancelled"}
    sig = sign_payload(payload, "key-2545")
    assert verify_signature(payload, "other-key", sig) is False


def test_missing_signature_fails() -> None:
    assert verify_signature({"a": 1}, "key-2545", None) is False
    assert verify_signature({"a": 1}, "key-2545", "") is False
