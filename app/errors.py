"""领域异常：HTTP 层只做状态码映射，业务语义由机器码承载。"""
from __future__ import annotations


class DomainError(Exception):
    """所有领域异常的基类。"""

    code = "sop.domain_error"
    status_code = 400

    def __init__(self, message: str = "", *, code: str | None = None):
        super().__init__(message or self.code)
        self.message = message or self.code
        if code:
            self.code = code


class RunNotFound(DomainError):
    code = "sop_run.not_found"
    status_code = 404


class StepNotFound(DomainError):
    code = "sop_step.not_found"
    status_code = 404


class TemplateNotFound(DomainError):
    code = "sop_template.not_found"
    status_code = 404


class RunConflict(DomainError):
    """状态机冲突：终态实例再取消、终态实例的待办再变更等。"""

    code = "sop_run.conflict"
    status_code = 409


class StepConflict(DomainError):
    """待办状态机冲突：非法流转。"""

    code = "sop_step.conflict"
    status_code = 409


class ReasonRequired(DomainError):
    """取消原因缺失或空白。"""

    code = "sop_run.reason_required"
    status_code = 422


class EventSignatureInvalid(DomainError):
    """事件签名缺失或不匹配。"""

    code = "sop_event.signature_invalid"
    status_code = 401


class EventConflict(DomainError):
    """事件导致的取消与实例当前状态冲突。"""

    code = "sop_event.conflict"
    status_code = 409
