# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Shared projections and patches for fields stored on an Agent draft."""

from nexent.core.agents.contracts.config import AgentVerificationConfig, GuardrailConfig


class ConfigurationError(ValueError):
    pass


DIRECT_SECTIONS = frozenset({"model", "permissions", "guardrails", "advanced"})


def read_direct_section(section, draft, *, models, groups) -> dict:
    if section == "model":
        return {"model_ids": draft.get("model_ids") or [], "options": models()}
    if section == "permissions":
        return {
            "group_ids": group_ids(draft.get("group_ids")),
            "ingroup_permission": draft.get("ingroup_permission"),
            "is_main_agent": draft.get("is_main_agent"), "is_a2a": draft.get("is_a2a"),
            "groups": groups(), "permission_options": ["PRIVATE", "READ_ONLY", "EDIT"],
        }
    verification_config = draft.get("verification_config") or {}
    if section == "guardrails":
        verification = AgentVerificationConfig.model_validate(verification_config)
        return (verification.guardrail_config or GuardrailConfig()).model_dump(mode="json")
    verification = AgentVerificationConfig.model_validate(
        {"enabled": verification_config["enabled"]} if "enabled" in verification_config else {},
    )
    return {
        **{key: draft.get(key) for key in (
            "max_steps", "provide_run_summary", "allow_chat_metadata", "enable_protocol_repair_retry",
        )},
        "self_verification_enabled": verification.enabled,
    }


def _guardrail_changes(draft: dict, patch: dict) -> dict:
    verification = dict(draft.get("verification_config") or {})
    guardrail = dict(verification.get("guardrail_config") or {})
    existing_rules = guardrail.get("rules", [])
    upserts = patch.get("upsert_rules", [])
    by_name = {rule["name"]: rule for rule in upserts}
    removed = set(patch.get("remove_rules", []))
    if len(by_name) != len(upserts) or removed & by_name.keys():
        raise ConfigurationError("invalid_guardrails")
    rules = {rule["name"]: rule for rule in existing_rules if rule["name"] not in removed}
    rules.update(by_name)
    guardrail.update({"rules": list(rules.values())})
    if "enabled" in patch:
        guardrail["enabled"] = patch["enabled"]
    GuardrailConfig.model_validate(guardrail)
    verification["guardrail_config"] = guardrail
    return {"verification_config": verification}




def group_ids(value: str | None) -> list[int]:
    return [int(part.strip()) for part in (value or "").split(",") if part.strip().isdigit()]


def prepare_direct_patch(section, patch, draft, *, models, groups) -> dict:
    patch = dict(patch)
    if section == "model":
        ids = patch["model_ids"]
        if len(ids) != len(set(ids)) or not set(ids) <= {row["model_id"] for row in models()}:
            raise ConfigurationError("invalid_model_selection")
    if section == "permissions":
        if "group_ids" in patch:
            ids = patch["group_ids"]
            if len(ids) != len(set(ids)) or not set(ids) <= {row["group_id"] for row in groups()}:
                raise ConfigurationError("invalid_permission_groups")
            patch["group_ids"] = ",".join(map(str, ids))
        if patch.get("ingroup_permission") == "PRIVATE":
            patch["group_ids"] = ""
    if section == "guardrails":
        patch = _guardrail_changes(draft, patch)
    if section == "advanced" and "self_verification_enabled" in patch:
        patch["verification_config"] = {
            **(draft.get("verification_config") or {}),
            "enabled": patch.pop("self_verification_enabled"),
        }
    return patch
