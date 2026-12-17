# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Compile a tenant-owned model outlet and its parameters into a portable binding."""

from collections.abc import Callable

from fastapi import HTTPException

from agentos.protocol import RunModelBinding, RunModelOverrides, model_binding_owner
from agent_execution.preparation.model_config import (
    create_model_config_from_record, create_tenant_default_model_config, model_record_revision, normalize_model_revision,
)
from agent_execution.preparation.model_overrides import (
    apply_run_model_generation, get_provider_body_patch, merge_provider_body, provider_body_revision,
)
from infrastructure.rdb.agent_model_overrides import read_agent_model_overrides
from infrastructure.rdb.model_bindings import get_bound_model
from infrastructure.rdb.execution_models import get_model_by_model_id, get_model_records
from nexent.core.model_service.profiles.resolved_profile import ResolvedModelProfile
from nexent.core.model_service.profiles.runtime_parameters import merge_agent_parameters, merge_runtime_parameters


def export_resolved_model(alias, selected, tenant_id, resource, preferences, catalog_versions):
    captured = selected.resolved_profile
    record = get_model_by_model_id(captured.outlet_id, tenant_id)
    if not record or record.get("tenant_id") != tenant_id or record.get("delete_flag") != "N":
        raise ValueError("Model outlet is unavailable")
    revision = model_record_revision(record)
    pinned = [value for value in (catalog_versions or {}).values() if value[0] == captured.outlet_id]
    if pinned and any(normalize_model_revision(value[1]) != revision for value in pinned):
        raise HTTPException(status_code=409, detail={"code": "MODEL_REVISION_MISMATCH"})
    base = create_model_config_from_record(record)
    owner = model_binding_owner(resource, alias)
    if owner is None:
        raise ValueError("Model binding has no Agent owner")
    overrides = read_agent_model_overrides(owner.agent_id, owner.version_no, tenant_id) or {}
    entry = overrides.get(str(captured.outlet_id))
    parameters = (preferences or {}).get(str(captured.outlet_id))
    resolved = base.resolved_profile
    if parameters is not None:
        resolved = merge_runtime_parameters(resolved, entry or {}, parameters)
    elif entry:
        resolved = merge_agent_parameters(resolved, entry)
    if resolved != captured:
        raise ValueError("Model parameters changed during resource preparation")
    default_profile = None
    if alias in {"main_model", "sub_model"} and selected.extra_body == {"logprobs": True}:
        base = base.model_copy(update={"extra_body": {"logprobs": True}})
        default_profile = "logprobs"
    changes = {key: getattr(selected, key) for key in RunModelOverrides.model_fields
               if getattr(selected, key) != getattr(base, key)}
    if selected != base.model_copy(update={"cite_name": alias, "resolved_profile": resolved, **changes}):
        raise ValueError("Unsupported model outlet override")
    return RunModelBinding(
        model_id=captured.outlet_id, alias=alias, revision=revision,
        overrides=RunModelOverrides(**changes) if changes else None,
        agent_parameters=entry or None, conversation_parameters=parameters,
        tenant_default_profile=default_profile,
    )


def _load_default_llm(tenant_id: str) -> dict | None:
    return get_bound_model(tenant_id, "llm")


def export_model_binding(
    alias, models, tenant_id, resource, agent_model_overrides, *, root_generation=None, turn_generation=None,
    source_alias=None, catalog_model_versions=None, model_parameter_preferences=None,
    load_default_llm: Callable[[str], dict | None] = _load_default_llm,
):
    selected = next((model for model in models if model.cite_name == alias), None)
    if (selected is not None and isinstance(selected.resolved_profile, ResolvedModelProfile)
            and root_generation is None and turn_generation is None):
        return export_resolved_model(alias, selected, tenant_id, resource,
                                     model_parameter_preferences, catalog_model_versions)
    record_alias = source_alias if root_generation is not None or turn_generation is not None else alias
    candidates = get_model_records({"display_name": record_alias, "model_type": "llm"}, tenant_id)
    effective = [model for model in models if model.cite_name == record_alias]
    reserved = record_alias in {"main_model", "sub_model"}
    profile = None
    pinned = (catalog_model_versions or {}).get(record_alias)
    if pinned is not None:
        model_id, revision = pinned
        record = next((row for row in candidates if row["model_id"] == model_id), None)
        if record is None or not effective or model_record_revision(record) != normalize_model_revision(revision):
            raise HTTPException(status_code=409, detail={"code": "MODEL_REVISION_MISMATCH"})
        selected = effective[0]
        base = create_model_config_from_record(record)
    elif candidates and (len(effective) == len(candidates) or (reserved and len(effective) == len(candidates) + 1)):
        # Both catalog reads use the same order. The SDK selects the first matching alias.
        # Full configuration comparison below rejects a binding that changed between reads.
        record = candidates[0]
        selected = effective[0]
        base = create_model_config_from_record(record)
    elif reserved and not candidates and len(effective) == 1:
        record = load_default_llm(tenant_id)
        if (not record or record.get("tenant_id") != tenant_id or record.get("model_type") != "llm"
                or record.get("delete_flag") != "N"):
            raise ValueError("Tenant default LLM is unavailable")
        selected = effective[0]
        include_logprobs = selected.extra_body == {"logprobs": True}
        base = create_tenant_default_model_config(record, record_alias, include_logprobs=include_logprobs)
        profile = "logprobs" if include_logprobs else "standard"
    else:
        raise ValueError("Evaluation requires an unambiguous model binding")
    if root_generation is not None or turn_generation is not None:
        overlay = apply_run_model_generation(selected, alias, root_generation, turn_generation)
        if [model for model in models if model.cite_name == alias] != [overlay]:
            raise ValueError("Unsupported root model overlay")
    changes = {
        name: getattr(selected, name) for name in RunModelOverrides.model_fields
        if getattr(selected, name) != getattr(base, name)
    }
    model_id = record["model_id"]
    body_revision = None
    if base.extra_body != selected.extra_body:
        patch = get_provider_body_patch(agent_model_overrides, model_id)
        if profile is not None or patch is None or merge_provider_body(base.extra_body, patch) != selected.extra_body:
            raise ValueError("Unsupported evaluation provider body")
        body_revision = provider_body_revision(
            (tenant_id, resource.agent_id, resource.version_no, model_id), selected.extra_body,
        )
    if base.model_copy(update={**changes, "extra_body": selected.extra_body}) != selected:
        raise ValueError("Unsupported evaluation model override")
    return RunModelBinding(
        model_id=model_id, alias=alias, revision=model_record_revision(record),
        overrides=RunModelOverrides(**changes) if changes else None, provider_body_revision=body_revision,
        tenant_default_profile=profile, root_generation=root_generation, turn_generation=turn_generation,
    )
