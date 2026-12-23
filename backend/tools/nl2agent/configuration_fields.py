# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Shared projections and patches for fields stored on an Agent draft."""

from nexent.core.agents.contracts.config import AgentVerificationConfig, GuardrailConfig

from permission.authorization.grants import GrantScope


class ConfigurationError(ValueError):
    pass


DIRECT_SECTIONS = frozenset({"model", "permissions", "guardrails", "advanced"})


def read_direct_section(section, draft, *, models, groups, grants) -> dict:
    if section == "model":
        return {"model_ids": draft.get("model_ids") or [], "options": models()}
    if section == "permissions":
        # Grants come from the grant table; the group columns are only a summary.
        items = grants()
        return {
            "grant": {"scope": "all", "items": []} if items is GrantScope.ALL else {"scope": "groups", "items": items},
            "is_main_agent": draft.get("is_main_agent"), "is_a2a": draft.get("is_a2a"),
            "groups": groups(),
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


def permission_grant_items(patch, *, groups) -> list[tuple[int, str]] | GrantScope | None:
    """Return the validated ``(group_id, action)`` pairs a permissions patch asks for.

    ``None`` means the patch carries no ``grant``, so the grants stay untouched.
    """
    grant = patch.get("grant")
    if grant is None:
        return None
    if grant.get("scope") == "all":
        return GrantScope.ALL
    known = {row["group_id"] for row in groups()}
    items = [(item["group_id"], item["action"]) for item in grant.get("items") or []]
    if any(group_id not in known for group_id, _ in items):
        raise ConfigurationError("invalid_permission_groups")
    return items


def prepare_direct_patch(section, patch, draft, *, models, groups) -> dict:
    """Return the draft-row fields of a patch; grants are written elsewhere."""
    patch = dict(patch)
    if section == "model":
        ids = patch["model_ids"]
        if len(ids) != len(set(ids)) or not set(ids) <= {row["model_id"] for row in models()}:
            raise ConfigurationError("invalid_model_selection")
    if section == "permissions":
        # ``grant`` is saved through permission_grant_items, never on the row.
        patch.pop("grant", None)
    if section == "guardrails":
        patch = _guardrail_changes(draft, patch)
    if section == "advanced" and "self_verification_enabled" in patch:
        patch["verification_config"] = {
            **(draft.get("verification_config") or {}),
            "enabled": patch.pop("self_verification_enabled"),
        }
    return patch
