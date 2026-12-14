# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Public response mapping for automation endpoints."""

from http import HTTPStatus

from fastapi import HTTPException

from contracts.errors.exceptions import AgentAutomationError, AutomationConversationAlreadyBoundError, AutomationNotFoundError


def automation_http_error(exc: AgentAutomationError) -> HTTPException:
    if isinstance(exc, AutomationNotFoundError):
        status = HTTPStatus.NOT_FOUND
    elif isinstance(exc, AutomationConversationAlreadyBoundError):
        status = HTTPStatus.CONFLICT
    else:
        status = HTTPStatus.BAD_REQUEST
    return HTTPException(
        status_code=status,
        detail={
            "code": exc.error_code,
            "message": exc.message,
            "details": exc.details,
        },
    )


def public_automation_run(run: dict) -> dict:
    return {key: value for key, value in run.items() if key not in {"projection_message_index", "_lease_owner"}}
