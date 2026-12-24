# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Session-authenticated task, review and release endpoints."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import Field, PositiveInt, StrictBool, model_validator

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from contracts.evolution_skill import SkillDraft
from contracts.reply_trace import ReplySource, StrictBody
from management.services.evolution import context, mutations, runner, views
from management.services.evolution.preflight import StartInput, TaskCase, TaskInput, TraceInput, TraceStart, TrialInput
from permission.authentication.session import get_current_user_info

router = APIRouter(prefix="/evolution")


async def identity(request: Request, authorization: str | None = Header(None)):
    user, tenant, _ = get_current_user_info(authorization, request)
    return user, tenant


Identity = Annotated[tuple[str, str], Depends(identity)]


class SingleReply(StrictBody):
    sources: list[ReplySource] = Field(min_length=1)


class DraftOptions(StrictBody):
    include_script: StrictBool = False


class OnlineRequest(DraftOptions):
    model_config = {"str_strip_whitespace": True}
    source: ReplySource
    request_id: str = Field(min_length=1, max_length=128)
    objective: str = Field(min_length=1, max_length=2000)
    action: Literal["suggest", "draft_skill"]

    @model_validator(mode="after")
    def check_confirmation(self):
        if self.include_script and self.action != "draft_skill":
            raise ValueError("draft_confirmation_required")
        return self


@router.post("/online-requests", status_code=202)
def online_request(body: OnlineRequest, caller: Identity):
    from management.services.evolution.online import request_once

    return request_once(body.source.model_dump(), body.model_dump(exclude={"source"}), *caller)


class Retry(StrictBody):
    attempt_id: PositiveInt


class CandidateInput(StrictBody):
    content_digest: str


class Revision(CandidateInput):
    model_config = {"strict": True}
    value: str | int | float | SkillDraft = Field(union_mode="smart")


class Destination(CandidateInput):
    target: dict


class Validation(Destination):
    matched_cases: list[TaskCase] | None = Field(default=None, min_length=1)
    cases: list[TaskCase] | None = Field(default=None, min_length=1)
    evaluation_set_id: PositiveInt | None = None
    primary_evaluator_id: PositiveInt | None = None
    required_evaluator_ids: list[PositiveInt] | None = None
    target_case_ids: list[PositiveInt] | None = None
    case_groups: dict[str, list[PositiveInt]] | None = None


class Approval(Destination):
    release_note: str | None = None


class Rejection(CandidateInput):
    reason: str | None = None


@router.post("/tasks/preview")
async def preview(body: TaskInput | TraceInput, caller: Identity):
    result, _ = await context.resolve(body, *caller)
    return result


@router.post("/tasks", status_code=202)
async def start(body: StartInput | TraceStart, caller: Identity):
    return await runner.start(body, *caller)


@router.post("/tasks/from-trace", status_code=422, deprecated=True,
             response_description="Manual online analysis has been retired.")
async def analyze(body: SingleReply, caller: Identity):
    """Convert replies to evaluation cases and confirm offline evaluation settings before starting a task."""
    raise AppException(
        ErrorCode.AGENT_EVOLUTION_INVALID,
        "Manual online analysis is no longer available. Convert replies to evaluation cases and start offline evolution.",
        details={"reason": "manual_online_retired"},
    )


@router.get("/tasks")
def list_tasks(
    caller: Identity,
    conversation_id: PositiveInt | None = None,
    agent_id: PositiveInt | None = None,
    kind: Literal["online", "offline"] | None = None,
    status: str | None = None,
    display_status: str | None = None,
    keyword: str | None = None,
    pending_only: bool = False,
    page: PositiveInt = 1,
    page_size: int = Query(default=20, gt=0, le=100),
):
    return views.list_tasks(
        *caller,
        conversation_id=conversation_id,
        agent_id=agent_id,
        kind=kind,
        status=status,
        display_status=display_status,
        keyword=keyword,
        pending_only=pending_only,
        page=page,
        page_size=page_size,
    )


@router.get("/tasks/{task_id}")
def detail(task_id: PositiveInt, caller: Identity):
    return views.get_task(task_id, *caller)


@router.post("/tasks/{task_id}/cancel")
async def cancel(task_id: PositiveInt, caller: Identity):
    return await mutations.task_action(task_id, "cancel", *caller)


@router.post("/tasks/{task_id}/retry", status_code=202)
async def retry(task_id: PositiveInt, body: Retry, caller: Identity):
    return await mutations.task_action(task_id, "retry", *caller, attempt_id=body.attempt_id)


@router.post("/tasks/{task_id}/draft", status_code=202)
async def draft(task_id: PositiveInt, caller: Identity, body: DraftOptions | None = None):
    return await mutations.task_action(task_id, "draft", *caller, include_script=bool(body and body.include_script))


@router.post("/tasks/{task_id}/dismiss")
async def dismiss(task_id: PositiveInt, caller: Identity):
    return await mutations.task_action(task_id, "dismiss", *caller)


@router.get("/candidates/{candidate_id}")
def candidate(candidate_id: PositiveInt, caller: Identity):
    return views.get_candidate(candidate_id, *caller)


@router.post("/candidates/{candidate_id}/revisions")
async def revise(candidate_id: PositiveInt, body: Revision, caller: Identity):
    return await mutations.mutate(candidate_id, "revise", body.model_dump(exclude_none=True), *caller)


@router.post("/candidates/{candidate_id}/trial")
async def trial(candidate_id: PositiveInt, body: TrialInput, caller: Identity):
    return await mutations.trial(candidate_id, body, *caller)


@router.post("/candidates/{candidate_id}/validate", status_code=202)
async def validate(candidate_id: PositiveInt, body: Validation, caller: Identity):
    return await mutations.mutate(candidate_id, "validate", body.model_dump(mode="json", exclude_none=True), *caller)


@router.post("/candidates/{candidate_id}/approve")
async def approve(candidate_id: PositiveInt, body: Approval, caller: Identity):
    return await mutations.mutate(candidate_id, "approve", body.model_dump(exclude_none=True), *caller)


@router.post("/candidates/{candidate_id}/reject")
async def reject(candidate_id: PositiveInt, body: Rejection, caller: Identity):
    return await mutations.mutate(candidate_id, "reject", body.model_dump(exclude_none=True), *caller)


@router.post("/candidates/{candidate_id}/publish")
async def publish(candidate_id: PositiveInt, body: Destination, caller: Identity):
    return await mutations.mutate(candidate_id, "publish", body.model_dump(), *caller)
