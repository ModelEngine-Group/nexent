# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Signed request and prepared input for the Runtime creator ingress."""

from typing import Annotated, Literal

from pydantic import Field, JsonValue, PositiveInt, TypeAdapter, model_validator

from nexent_agentos.protocol import NL2AgentToolCall, RUN_ID_PATTERN, PreparedAgentCreatorRun, PreparedSkillCreatorRun, RunSpecModel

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


DRAFT_ARGUMENTS = {
    "save_agent_draft_fields": {"fields"},
    "read_agent_configuration": {"section"},
    "save_agent_configuration": {"section", "changes"},
    "validate_agent_generation_complete": set(),
}


class CreatorDraftCommand(NL2AgentToolCall):
    """Accept only the declared command fields, never caller-supplied ownership."""

    @model_validator(mode="after")
    def exact_arguments(self):
        if self.tool not in DRAFT_ARGUMENTS or self.arguments.keys() != DRAFT_ARGUMENTS[self.tool]:
            raise ValueError("Invalid draft command")
        return self


class CreatorDraftResult(RunSpecModel):
    output: str | dict[str, JsonValue]
