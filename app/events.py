"""事件取消分发：模板配置 cancel_on 命中的事件到达即取消实例。

幂等约定：同一事件（org_id + event_id）重复投递只生效一次。
第一次投递写入 sop_event_receipt（唯一约束 uq_sop_event_receipt_org_event），
第二次投递命中唯一约束即被识别为重复，不再改实例状态、不再写时间线、不再通知。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Mapping

from .integrations.crm import TimelinePort
from .integrations.notifier import NotifierPort
from .models import SopEventReceipt, SopRun, SopTemplate
from .services.cancel import SOURCE_EVENT, cancel_run

#: 事件默认取消原因前缀。
DEFAULT_CANCEL_REASON = "事件触发取消：{event_type}"


def sign_payload(payload: Mapping[str, Any], signing_key: str) -> str:
    """对事件负载计算 HMAC-SHA256 签名（十六进制）。"""
    body = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hmac.new(signing_key.encode("utf-8"), body.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_signature(payload: Mapping[str, Any], signing_key: str, signature: str | None) -> bool:
    """校验事件签名；缺失或不匹配返回 False。"""
    if not signature:
        return False
    expected = sign_payload(payload, signing_key)
    return hmac.compare_digest(expected, signature)


def template_cancels_on(template: SopTemplate, event_type: str) -> bool:
    """模板的 cancel_on 列表是否包含该事件类型。"""
    return event_type in (template.cancel_on or [])


def dispatch_event(
    *,
    session,
    template: SopTemplate,
    run: SopRun,
    event_id: str,
    event_type: str,
    timeline: TimelinePort,
    notifier: NotifierPort,
    actor_id: uuid.UUID,
    reason: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """分发一个事件：命中 cancel_on 则取消实例。

    返回处理结果字典：
      {"outcome": "cancelled" | "duplicate" | "ignored", "cancelled_steps": [...]}
    """
    from sqlalchemy.exc import IntegrityError

    if not template_cancels_on(template, event_type):
        return {"outcome": "ignored", "reason": "event_not_in_cancel_on", "cancelled_steps": []}

    # 幂等闸门：先查回执，命中即判定重复投递。
    existing = (
        session.query(SopEventReceipt)
        .filter(
            SopEventReceipt.org_id == run.org_id,
            SopEventReceipt.event_id == event_id,
        )
        .one_or_none()
    )
    if existing is not None:
        return {
            "outcome": "duplicate",
            "reason": "event_already_processed",
            "cancelled_steps": list((existing.outcome or {}).get("cancelled_step_ids", [])),
        }

    receipt = SopEventReceipt(
        org_id=run.org_id,
        site_id=run.site_id,
        created_by=actor_id,
        event_id=event_id,
        event_type=event_type,
        run_id=run.id,
        outcome={},
    )
    session.add(receipt)
    try:
        session.flush()
    except IntegrityError:
        # 并发重复投递：唯一约束挡住第二次，回滚后按重复处理。
        session.rollback()
        return {"outcome": "duplicate", "reason": "event_already_processed", "cancelled_steps": []}

    cancel_reason = reason or DEFAULT_CANCEL_REASON.format(event_type=event_type)
    cancelled_steps: list[str] = []
    outcome = "cancelled"
    if run.status in ("completed", "cancelled"):
        # 终态实例不再改状态，也不写第二条时间线。
        outcome = "ignored"
    else:
        cancel_run(
            session=session,
            run=run,
            reason=cancel_reason,
            source=SOURCE_EVENT,
            timeline=timeline,
            notifier=notifier,
            actor_id=actor_id,
            now=now,
        )
        cancelled_steps = [
            step.step_id for step in run.step_states if step.status == "cancelled"
        ]

    receipt.outcome = {"outcome": outcome, "cancelled_step_ids": cancelled_steps}
    session.flush()
    return {"outcome": outcome, "reason": cancel_reason, "cancelled_steps": cancelled_steps}
