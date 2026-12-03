# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Signed request and prepared input for the Runtime creator ingress."""

from typing import Annotated, Literal

from pydantic import Field, JsonValue, PositiveInt, TypeAdapter

from contracts.agentos import RUN_ID_PATTERN, PreparedAgentCreatorRun, PreparedSkillCreatorRun, RunSpecModel

PreparedCreator = Annotated[PreparedAgentCreatorRun | PreparedSkillCreatorRun, Field(discriminator="mode")]
PREPARED_CREATOR = TypeAdapter(PreparedCreator)


class CreatorIngressRequest(RunSpecModel):
    bridge_id: Annotated[str, Field(pattern=RUN_ID_PATTERN)]
    kind: Literal["agent", "skill"]
    request: dict[str, JsonValue]
    language: str
    resume: bool = False


class CreatorPromptAction(RunSpecModel):
    run_id: Annotated[str, Field(pattern=RUN_ID_PATTERN)]
    conversation_id: PositiveInt
    agent_id: PositiveInt
    action: JsonValue
    data: JsonValue
    resume_confirmation: bool = False


class CreatorPromptActionResult(RunSpecModel):
    card: dict[str, JsonValue]
    saved: bool
    resume: bool
