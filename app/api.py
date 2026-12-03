"""HTTP 接口层。

入口：
  POST /api/sop/runs/{run_id}/cancel                        主管手动取消（body {"reason"}）
  POST /api/sop/runs/{run_id}/steps/{step_id}/transition    待办状态流转
  POST /api/sop/runs/{run_id}/steps/{step_id}/escalate     标记升级
  POST /api/sop/events                                     事件分发（cancel_on 命中即取消）
  GET  /api/sop/runs/{run_id}                              查看实例与 metrics
"""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .errors import DomainError, RunNotFound, StepNotFound, TemplateNotFound
from .events import dispatch_event, verify_signature
from .models import SopRun, SopStepState, SopTemplate
from .services.cancel import cancel_run_manual
from .services.finish import all_steps_finished
from .services.runs import escalate_step, transition_step

router = APIRouter(prefix="/api/sop")


class CancelRequest(BaseModel):
    """手动取消请求体。reason 由服务层校验（空白 -> 422）。"""

    reason: Any = Field(default=None, description="取消原因，必填且不能为空白")


class StepTransitionRequest(BaseModel):
    """待办流转请求体。"""

    status: str = Field(description="目标状态：in_progress / done / skipped")


class EventRequest(BaseModel):
    """外部事件负载。"""

    event_id: str = Field(min_length=1)
    event_type: str = Field(min_length=1)
    template_id: str | None = None
    run_id: str | None = None
    reason: str | None = None
    signature: str | None = None


def _as_uuid(value: str, label: str) -> uuid.UUID:
    """把字符串转 UUID；非法值按 404 处理，不泄露内部异常。"""
    try:
        return uuid.UUID(value)
    except (ValueError, AttributeError, TypeError) as exc:
        raise RunNotFound(f"{label} {value} 不是合法标识") from exc


def _run_payload(run: SopRun) -> dict[str, Any]:
    return {
        "id": str(run.id),
        "template_id": str(run.template_id),
        "status": run.status,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        "cancelled_at": run.cancelled_at.isoformat() if run.cancelled_at else None,
        "cancel_reason": run.cancel_reason,
        "cancel_source": run.cancel_source,
        "metrics": run.metrics,
        "steps": [
            {
                "step_id": step.step_id,
                "title": step.title,
                "status": step.status,
                "started_at": step.started_at.isoformat() if step.started_at else None,
                "finished_at": step.finished_at.isoformat() if step.finished_at else None,
                "due_at": step.due_at.isoformat() if step.due_at else None,
                "escalated_at": step.escalated_at.isoformat() if step.escalated_at else None,
            }
            for step in run.step_states
        ],
    }


@router.post("/runs/{run_id}/cancel")
def cancel_run_endpoint(run_id: uuid.UUID, body: CancelRequest, request: Request) -> dict[str, Any]:
    """主管手动取消实例：reason 缺失或空白 -> 422。"""
    session: Session = request.app.state.session_factory()
    try:
        run = session.get(SopRun, run_id)
        if run is None or run.deleted_at is not None:
            raise RunNotFound(f"实例 {run_id} 不存在")
        cancel_run_manual(
            session=session,
            run=run,
            reason=body.reason,
            timeline=request.app.state.timeline,
            notifier=request.app.state.notifier,
            actor_id=run.created_by,
        )
        session.commit()
        return {"run": _run_payload(run)}
    except DomainError as exc:
        session.rollback()
        raise exc
    finally:
        session.close()


@router.post("/runs/{run_id}/steps/{step_id}/transition")
def transition_step_endpoint(
    run_id: uuid.UUID,
    step_id: str,
    body: StepTransitionRequest,
    request: Request,
) -> dict[str, Any]:
    """流转待办状态；最后一个待办完成时实例自动收尾。"""
    session: Session = request.app.state.session_factory()
    try:
        run = session.get(SopRun, run_id)
        if run is None or run.deleted_at is not None:
            raise RunNotFound(f"实例 {run_id} 不存在")
        step = (
            session.query(SopStepState)
            .filter(SopStepState.run_id == run_id, SopStepState.step_id == step_id)
            .one_or_none()
        )
        if step is None:
            raise StepNotFound(f"待办 {step_id} 不存在")
        _, completed = transition_step(
            session=session,
            run=run,
            step=step,
            target_status=body.status,
            timeline=request.app.state.timeline,
            actor_id=run.created_by,
        )
        session.commit()
        return {"run": _run_payload(run), "completed": completed}
    except DomainError as exc:
        session.rollback()
        raise exc
    finally:
        session.close()


@router.post("/runs/{run_id}/steps/{step_id}/escalate")
def escalate_step_endpoint(run_id: uuid.UUID, step_id: str, request: Request) -> dict[str, Any]:
    """标记一次升级。"""
    session: Session = request.app.state.session_factory()
    try:
        run = session.get(SopRun, run_id)
        if run is None or run.deleted_at is not None:
            raise RunNotFound(f"实例 {run_id} 不存在")
        step = (
            session.query(SopStepState)
            .filter(SopStepState.run_id == run_id, SopStepState.step_id == step_id)
            .one_or_none()
        )
        if step is None:
            raise StepNotFound(f"待办 {step_id} 不存在")
        escalate_step(session=session, run=run, step=step)
        session.commit()
        return {"run": _run_payload(run)}
    except DomainError as exc:
        session.rollback()
        raise exc
    finally:
        session.close()


@router.post("/events")
def event_endpoint(body: EventRequest, request: Request) -> dict[str, Any]:
    """事件分发：模板 cancel_on 命中即取消实例。"""
    session: Session = request.app.state.session_factory()
    try:
        signing_key = request.app.state.settings.sop_signing_key
        payload = body.model_dump(exclude_none=True)
        payload.pop("signature", None)
        if not verify_signature(payload, signing_key, body.signature):
            from .errors import EventSignatureInvalid

            raise EventSignatureInvalid("事件签名校验失败")

        template = None
        if body.template_id:
            template = session.get(SopTemplate, _as_uuid(body.template_id, "模板"))
        elif body.run_id:
            run = session.get(SopRun, _as_uuid(body.run_id, "实例"))
            if run is None or run.deleted_at is not None:
                raise RunNotFound(f"实例 {body.run_id} 不存在")
            template = run.template
        else:
            raise TemplateNotFound("事件负载缺少 template_id 或 run_id")
        if template is None or template.deleted_at is not None:
            raise TemplateNotFound("模板不存在")

        run = None
        if body.run_id:
            run = session.get(SopRun, _as_uuid(body.run_id, "实例"))
            if run is None or run.deleted_at is not None:
                raise RunNotFound(f"实例 {body.run_id} 不存在")
        else:
            run = (
                session.query(SopRun)
                .filter(SopRun.template_id == template.id, SopRun.deleted_at.is_(None))
                .order_by(SopRun.created_at.desc())
                .first()
            )
        if run is None:
            raise RunNotFound("没有可处理的 SOP 实例")

        result = dispatch_event(
            session=session,
            template=template,
            run=run,
            event_id=body.event_id,
            event_type=body.event_type,
            timeline=request.app.state.timeline,
            notifier=request.app.state.notifier,
            actor_id=run.created_by,
            reason=body.reason,
        )
        session.commit()
        return {"event": result, "run": _run_payload(run)}
    except DomainError as exc:
        session.rollback()
        raise exc
    finally:
        session.close()


@router.get("/runs/{run_id}")
def get_run_endpoint(run_id: uuid.UUID, request: Request) -> dict[str, Any]:
    """查看实例、待办与 metrics。"""
    session: Session = request.app.state.session_factory()
    try:
        run = session.get(SopRun, run_id)
        if run is None or run.deleted_at is not None:
            raise RunNotFound(f"实例 {run_id} 不存在")
        payload = _run_payload(run)
        payload["all_steps_finished"] = all_steps_finished(run.step_states)
        return {"run": payload}
    finally:
        session.close()
