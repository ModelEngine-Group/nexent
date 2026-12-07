# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Validate Agent Creator draft saves and final persisted state."""

import json
import re
import unicodedata

from nexent.core.agent_names import validate_agent_name

from infrastructure.nl2agent_draft_fields import AgentDraftFields

AGENT_DRAFT_FIELD_ORDER = (
    "name",
    "display_name",
    "description",
    "enable_protocol_repair_retry",
    "prompt",
    "greeting_message",
    "example_questions",
)
_WORKBENCH_DRAFT_NAME = re.compile(r"Workbench Draft [a-z0-9]+-[a-z0-9]{6}\Z")


class Nl2AgentDraftSaveError(Exception):
    """Stable service error consumed by the MCP boundary."""

    def __init__(self, code: str, retryable: bool = False):
        super().__init__(code)
        self.code = code
        self.retryable = retryable


class Nl2AgentCompletionError(Exception):
    """Stable persisted-state validation failure at generation completion."""

    def __init__(self, code: str, failed_fields: list[str] | None = None):
        super().__init__(code)
        self.code = code
        self.failed_fields = failed_fields or []


def ordered_updated_fields(fields: AgentDraftFields) -> list[str]:
    return [name for name in AGENT_DRAFT_FIELD_ORDER if name in fields.model_fields_set]


def validate_draft_patch(draft: dict, fields: AgentDraftFields, name_taken) -> dict:
    patch = fields.model_dump(mode="python", exclude_unset=True)
    generated_name = patch.get("name")
    if "display_name" in patch and not (
        generated_name is not None
        and not str(draft.get("name") or "").strip()
        and not str(draft.get("description") or "").strip()
        and _WORKBENCH_DRAFT_NAME.fullmatch(str(draft.get("display_name") or ""))
    ):
        raise Nl2AgentDraftSaveError("agent_display_name_immutable")
    if generated_name is not None:
        if str(draft.get("name") or "").strip():
            raise Nl2AgentDraftSaveError("agent_name_already_set")
        if name_taken(generated_name):
            raise Nl2AgentDraftSaveError("agent_name_duplicate", retryable=True)
    return patch


def validate_draft_completion(draft: dict) -> None:
    name = draft.get("name")
    try:
        validate_agent_name(name)
    except ValueError as exc:
        raise Nl2AgentCompletionError("draft_fields_incomplete", ["name"]) from exc
    description = draft.get("description")
    if not isinstance(description, str) or not description.strip():
        raise Nl2AgentCompletionError("draft_fields_incomplete", ["description"])

    required_prompt_fields = ["prompt", "greeting_message"]
    missing_prompts = [
        field_name
        for field_name in required_prompt_fields
        if not isinstance(draft.get(field_name), str)
        or not draft[field_name].strip()
    ]
    example_questions = draft.get("example_questions")
    if (
        not isinstance(example_questions, list)
        or not example_questions
        or any(not isinstance(item, str) or not item.strip() for item in example_questions)
    ):
        missing_prompts.append("example_questions")
    if missing_prompts:
        raise Nl2AgentCompletionError(
            "prompt_fields_incomplete",
            missing_prompts,
        )


def _parse_nl2agent_card_action_agent_id(query: str) -> int | None:
    """Return the required Agent ID from a structured NL2Agent action."""

    try:
        action = json.loads(query)
    except (TypeError, json.JSONDecodeError):
        return None
    if not isinstance(action, dict) or action.get("type") != "nl2agent_card_action":
        return None
    agent_id = action.get("agent_id")
    if not isinstance(agent_id, int) or isinstance(agent_id, bool) or agent_id <= 0:
        raise Nl2AgentDraftSaveError("agent_context_mismatch")
    return agent_id


def _requires_policy_clarification(query: str) -> bool:
    """Prevent an unspecified retry request from authorizing a policy write."""
    try:
        action = json.loads(query)
    except (TypeError, json.JSONDecodeError):
        action = None
    if isinstance(action, dict) and action.get("type") == "nl2agent_card_action":
        return False
    normalized = unicodedata.normalize("NFKC", query).casefold()
    mentions_retry = "重试" in normalized or "retry" in normalized or "retries" in normalized
    names_policy = any(term in normalized for term in (
        "协议", "protocol", "静默修复", "silent repair", "enable_protocol_repair_retry",
    ))
    return mentions_retry and not names_policy
