# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Shared NL2Agent draft field and save result contracts."""

import json
from typing import Annotated, Any, Literal

from nexent.core.agent_names import validate_agent_name
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    field_validator,
    model_validator,
)

NL2AGENT_PROMPT_FIELDS = frozenset(
    {
        "prompt",
        "greeting_message",
        "example_questions",
    }
)
_NL2AGENT_DRAFT_SYNC_FIELDS = frozenset(
    {"name", "display_name", "description", "enable_protocol_repair_retry", *NL2AGENT_PROMPT_FIELDS}
)


class AgentDraftFields(BaseModel):
    """Whitelisted partial fields accepted by the database draft tool."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: Annotated[str, StringConstraints(strip_whitespace=False)] | None = Field(
        default=None,
        min_length=1,
        max_length=100,
        description="A valid Python identifier, not a Python keyword; no fixed suffix is required.",
    )
    display_name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = None
    enable_protocol_repair_retry: StrictBool | None = None
    prompt: Annotated[str, StringConstraints(strip_whitespace=False)] | None = Field(
        default=None,
        description="Complete Agent instructions: responsibilities, constraints, tool-use rules and necessary few-shot.",
    )
    greeting_message: str | None = None
    example_questions: list[str] | None = Field(
        default=None, max_length=6, description="Array of suggested question strings; not a newline-delimited string."
    )

    @field_validator("name")
    @classmethod
    def validate_name_as_runtime_identifier(cls, value: str) -> str:
        """Match backend import and runtime identifier rules without trimming names."""
        return validate_agent_name(value)

    @model_validator(mode="before")
    @classmethod
    def reject_explicit_null(cls, value: Any) -> Any:
        if isinstance(value, dict):
            null_fields = [key for key, item in value.items() if item is None]
            if null_fields:
                raise ValueError("agent draft fields cannot be null")
        return value

    @model_validator(mode="after")
    def reject_empty_patch(self) -> "AgentDraftFields":
        if not self.model_fields_set:
            raise ValueError("agent draft fields cannot be empty")
        return self


class SaveAgentDraftFieldsInput(BaseModel):
    """Frozen input model for existing-draft persistence."""

    model_config = ConfigDict(extra="forbid")
    agent_id: int = Field(gt=0)
    fields: AgentDraftFields


class SaveAgentDraftFieldsSuccess(BaseModel):
    """Stable success result returned by save_agent_draft_fields."""

    model_config = ConfigDict(extra="forbid")
    status: Literal["success"] = "success"
    agent_id: int = Field(gt=0)
    created: Literal[False] = False
    updated_fields: list[str]

    @model_validator(mode="after")
    def validate_updated_fields(self) -> "SaveAgentDraftFieldsSuccess":
        if (
            not self.updated_fields
            or len(self.updated_fields) != len(set(self.updated_fields))
            or any(
                field_name not in _NL2AGENT_DRAFT_SYNC_FIELDS
                for field_name in self.updated_fields
            )
        ):
            raise ValueError("updated_fields must be non-empty, unique draft fields")
        return self


class SaveAgentDraftFieldsError(BaseModel):
    """Stable non-sensitive error returned by save_agent_draft_fields."""

    model_config = ConfigDict(extra="forbid")
    status: Literal["error"] = "error"
    agent_id: int | None = None
    created: Literal[False] = False
    updated_fields: list[str] = Field(default_factory=list)
    code: Literal[
        "invalid_agent_fields",
        "policy_clarification_required",
        "resource_confirmation_required",
        "agent_not_found",
        "agent_not_draft",
        "agent_deleted",
        "agent_read_only",
        "agent_context_mismatch",
        "draft_save_failed",
        "agent_name_already_set",
        "agent_name_duplicate",
        "agent_display_name_immutable",
        "draft_fields_incomplete",
        "prompt_fields_incomplete",
        "unauthorized",
    ]
    retryable: bool


def serialize_agent_draft_save_result(
    result: SaveAgentDraftFieldsSuccess | SaveAgentDraftFieldsError,
    attempted_fields: list[str] | None = None,
) -> str:
    payload = result.model_dump(mode="json")
    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if isinstance(result, SaveAgentDraftFieldsSuccess):
        state_payload = {
            "event": "agent_draft_fields_saved",
            "agent_id": result.agent_id,
            "updated_fields": payload["updated_fields"],
        }
        state = json.dumps(
            state_payload,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return f"{serialized}\n<nl2a_state>{state}</nl2a_state>"

    prompt_fields = sorted(
        set(attempted_fields or [])
        & NL2AGENT_PROMPT_FIELDS
    )
    if (
        isinstance(result, SaveAgentDraftFieldsError)
        and isinstance(result.agent_id, int)
        and result.agent_id > 0
        and prompt_fields
    ):
        state = json.dumps(
            {
                "event": "prompt_generation_failed",
                "agent_id": result.agent_id,
                "failed_fields": prompt_fields,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return f"{serialized}\n<nl2a_state>{state}</nl2a_state>"
    return serialized
