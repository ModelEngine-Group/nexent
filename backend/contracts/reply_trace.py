# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Reviewable business reply references, independent of deployment/tenant credentials."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, StrictBool, StringConstraints, model_validator

from contracts.constants.constants import (
    CASE_ANSWER_MAX_LEN, CASE_QUERY_MAX_LEN, MAX_CASES_PER_SET, SET_NAME_MAX_LEN, SET_NAME_MIN_LEN,
)


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OnlineSwitch(StrictBody):
    enabled: StrictBool
    expected_epoch: int = Field(ge=0, strict=True)


class ReplySource(StrictBody):
    conversation_id: PositiveInt
    assistant_message_id: PositiveInt
    reply_revision: PositiveInt
    feedback_revision: int = Field(ge=0)


class TraceExecutionSource(StrictBody):
    conversation_id: PositiveInt
    trajectory_id: UUID


class TracePreview(StrictBody):
    purpose: Literal["shared", "task"] = "shared"
    sources: list[ReplySource | TraceExecutionSource] = Field(min_length=1, max_length=MAX_CASES_PER_SET)
    evaluation_set_id: PositiveInt | None = None

    @model_validator(mode="after")
    def check_destination(self):
        if self.purpose == "task" and self.evaluation_set_id is not None:
            raise ValueError("Task material cannot target a shared set")
        if self.purpose == "shared" and any(isinstance(item, TraceExecutionSource) for item in self.sources):
            raise ValueError("Shared sets require a verified reply")
        return self


class TraceInputs(StrictBody):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=CASE_QUERY_MAX_LEN)]
    attachment_refs: list[str] = Field(default_factory=list)


class SharedTraceInputs(TraceInputs):
    context: str = Field(default="", max_length=12000)


class TraceLabel(StrictBody):
    answer: Annotated[str, StringConstraints(strip_whitespace=True, max_length=CASE_ANSWER_MAX_LEN)] = ""
    requirements: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def normalize(self):
        self.requirements = [text.strip() for text in self.requirements if text.strip()]
        if len("\n".join(self.requirements)) > CASE_ANSWER_MAX_LEN:
            raise ValueError("Scoring requirements too long")
        return self


class ReviewedCase(StrictBody):
    source: ReplySource
    inputs: SharedTraceInputs
    label: TraceLabel
    review: Literal["human_verified"]
    session_id: str | None = Field(None, min_length=1, max_length=128)
    turn_order: PositiveInt | None = None

    @model_validator(mode="after")
    def check_session(self):
        if (self.session_id is None) != (self.turn_order is None):
            raise ValueError("Provide session_id and turn_order together")
        return self


class TraceImport(StrictBody):
    evaluation_set_id: PositiveInt | None = None
    new_set_name: Annotated[str, StringConstraints(
        strip_whitespace=True, min_length=SET_NAME_MIN_LEN, max_length=SET_NAME_MAX_LEN
    )] | None = None
    cases: list[ReviewedCase] = Field(min_length=1, max_length=MAX_CASES_PER_SET)

    @model_validator(mode="after")
    def check_target(self):
        if bool(self.evaluation_set_id) == bool(self.new_set_name):
            raise ValueError("Choose exactly one evaluation set")
        return self
