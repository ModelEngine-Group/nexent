# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Translate an already authorized model record into SDK configuration."""

from typing import Any

from contracts.constants.environment import MODEL_RESPONSE_DIAGNOSTIC_CHUNKS
from contracts.model.names import get_model_name_from_config
from contracts.model.selection import model_record_revision
from infrastructure.rdb.model_bindings import get_bound_model
from infrastructure.rdb.execution_models import get_model_records
from infrastructure.system_configuration.runtime import get_config_snapshot
from nexent.core.agents.contracts.config import ModelConfig
from nexent.core.model_service.adapters.factory import restore_model_snapshot
from nexent.core.model_service.compatibility.legacy_config import (
    legacy_extra_body,
    legacy_reasoning_budget,
    legacy_reasoning_effort,
    legacy_thinking_enabled,
)
from nexent.core.model_service.compatibility.model_names import add_repo_to_name
from nexent.core.models.prompt_cache import resolve_prompt_cache_profile


def create_tenant_default_model_config(record: dict, alias: str, *, include_logprobs: bool) -> ModelConfig:
    """Build the SDK profile used by legacy main_model and sub_model aliases."""
    snapshot = restore_model_snapshot(record, record.get("tenant_id"))
    return _default_config(record, snapshot, alias, include_logprobs)


def _default_config(record, snapshot, alias, include_logprobs):
    if snapshot is not None:
        return _resolved_model_config(
            record, snapshot, cite_name=alias,
            extra_body={"logprobs": True} if include_logprobs else None,
        )
    provider = record.get("model_factory")
    return ModelConfig(
        cite_name=alias,
        api_key=record.get("api_key", ""),
        model_name=get_model_name_from_config(record) if record.get("model_name") else "",
        url=record.get("base_url", ""),
        ssl_verify=record.get("ssl_verify", True),
        model_factory=provider,
        timeout_seconds=record.get("timeout_seconds"),
        concurrency_limit=record.get("concurrency_limit"),
        prompt_cache=resolve_prompt_cache_profile(provider),
        extra_body={"logprobs": True} if include_logprobs else None,
    )


def _resolve_reasoning_capability(
    model_name: str,
    base_url: str | None,
    provider_hint: str | None,
) -> dict[str, Any] | None:
    """Resolve catalog reasoning metadata without coupling import-time setup."""
    from contracts.model.catalog import resolve_reasoning_capability

    return resolve_reasoning_capability(
        model_name=model_name,
        base_url=base_url,
        provider_hint=provider_hint,
    )


def create_model_config_from_record(record):
    """Build a complete provider binding from one exact tenant model record."""
    snapshot = restore_model_snapshot(record, record.get("tenant_id"))
    if snapshot is not None:
        return _resolved_model_config(record, snapshot)
    model_name = add_repo_to_name(
        model_repo=record["model_repo"],
        model_name=record["model_name"],
    )
    reasoning_capability = _resolve_reasoning_capability(
        model_name=model_name,
        base_url=record.get("base_url"),
        provider_hint=record.get("model_factory"),
    )
    return ModelConfig(cite_name=record["display_name"],
                        diagnostic_chunks_enabled=MODEL_RESPONSE_DIAGNOSTIC_CHUNKS,
                        api_key=record.get("api_key", ""),
                        model_name=model_name,
                        url=record["base_url"],
                        ssl_verify=record.get("ssl_verify", True),
                        model_factory=record.get("model_factory"),
                        timeout_seconds=record.get("timeout_seconds"),
                        concurrency_limit=record.get("concurrency_limit"),
                        prompt_cache=resolve_prompt_cache_profile(
                            record.get("model_factory")),
                        # W1 step 6: pass capacity columns through so SDK can
                        # honor operator-configured values end to end.
                        max_output_tokens=record.get("max_output_tokens"),
                        max_tokens=record.get("max_tokens"),
                        context_window_tokens=record.get("context_window_tokens"),
                        tokenizer_family=record.get("tokenizer_family"),
                        capacity_source=record.get("capacity_source"),
                        capability_profile_version=record.get("capability_profile_version"),
                        # v2.6.0: pass inference params so model-level
                        # temperature/top_p/extra_params flow into SDK.
                        temperature=record.get("temperature"),
                        top_p=record.get("top_p"),
                        enable_thinking=legacy_thinking_enabled(record.get("extra_params")),
                        reasoning_capability=reasoning_capability,
                        reasoning_effort=legacy_reasoning_effort(
                            record.get("extra_params"), reasoning_capability
                        ),
                        reasoning_budget_tokens=legacy_reasoning_budget(
                            record.get("extra_params"), reasoning_capability
                        ),
                        extra_body=legacy_extra_body(record.get("extra_params")))


def _resolved_model_config(record, snapshot, cite_name=None, *, extra_body=None):
    """Map one frozen outlet into the existing Agent configuration contract."""
    from nexent.core.model_service.adapters.factory import reasoning_capability_from_profile

    return ModelConfig(
        cite_name=cite_name if cite_name is not None else record["display_name"], api_key=record.get("api_key") or "",
        model_name=snapshot.identity.request_model_id, url=snapshot.connection.base_url,
        http_headers=record.get("http_headers") or {},
        resolved_profile=snapshot, model_factory=snapshot.identity.provider_id,
        reasoning_capability=reasoning_capability_from_profile(snapshot),
        temperature=snapshot.parameter_values.get("temperature"), top_p=snapshot.parameter_values.get("top_p"),
        enable_thinking=snapshot.parameter_values.get("enable_thinking") is True,
        reasoning_effort=(snapshot.parameter_values.get("reasoning_effort")
                          if snapshot.parameter_values.get("reasoning_effort") in
                          {"auto", "none", "minimal", "low", "medium", "high", "xhigh", "max"} else None),
        reasoning_budget_tokens=snapshot.parameter_values.get("reasoning_budget_tokens"),
        context_window_tokens=snapshot.capabilities.context.combined_window,
        max_output_tokens=snapshot.capabilities.context.output_limit,
        tokenizer_family=snapshot.context_configuration.tokenizer_family,
        capacity_source=snapshot.context_configuration.capacity_source,
        capability_profile_version=snapshot.context_configuration.capability_profile_version,
        extra_body=extra_body,
    )


from nexent.core.model_service.profiles.outlet_storage import ProfileStorageError


def load_agent_model_catalog(
    tenant_id: str, *, versions: dict[str, tuple[int | None, str]] | None = None,
) -> list[ModelConfig]:
    """Capture the tenant's LLM records, default aliases, and revision pins for one run."""
    if not tenant_id:
        raise ValueError("A tenant is required for Agent model preparation")
    records = get_model_records({"model_type": "llm"}, tenant_id)
    return build_agent_model_catalog(tenant_id, records, get_bound_model(tenant_id, "llm") or {}, versions=versions)


def build_agent_model_catalog(
    tenant_id: str, records: list[dict], main_model_config: dict, *,
    versions: dict[str, tuple[int | None, str]] | None = None,
) -> list[ModelConfig]:
    """Build run-local aliases from the captured records, decoding each saved outlet once."""
    if not tenant_id or main_model_config.get("tenant_id", tenant_id) != tenant_id:
        raise ProfileStorageError()
    model_list = []
    main_snapshot = None
    for record in records:
        if record.get("tenant_id", tenant_id) != tenant_id:
            raise ProfileStorageError()
        is_default = (main_model_config.get("profile_schema_version") is not None
                      and record.get("model_id") == main_model_config.get("model_id"))
        if is_default:
            main_model_config = record
        if record.get("model_id") is not None and record.get("profile_schema_version") is None:
            continue
        model = create_model_config_from_record(record)
        model_list.append(model)
        if is_default and record.get("tenant_id") == tenant_id:
            main_snapshot = getattr(model, "resolved_profile", None)

    extra_body = {"logprobs": True} if get_config_snapshot().get("LLM_INCLUDE_LOGPROBS") else None
    # Alias configs are only executable when a persisted default has a valid profile.
    if main_model_config.get("model_id") is not None and main_model_config.get("profile_schema_version") is None:
        _capture_model_versions(versions, model_list, records, main_model_config)
        return model_list

    if main_snapshot is None:
        main_snapshot = restore_model_snapshot(main_model_config, tenant_id)
    if main_snapshot is not None:
        model_list.extend(
            _resolved_model_config(
                main_model_config,
                main_snapshot,
                cite_name=alias,
                extra_body=extra_body,
            )
            for alias in ("main_model", "sub_model")
        )
    else:
        main_prompt_cache = resolve_prompt_cache_profile(main_model_config.get("model_factory"))
        for alias in ("main_model", "sub_model"):
            model_list.append(ModelConfig(
                cite_name=alias, api_key=main_model_config.get("api_key", ""),
                model_name=get_model_name_from_config(main_model_config) if main_model_config.get("model_name") else "",
                url=main_model_config.get("base_url", ""), ssl_verify=main_model_config.get("ssl_verify", True),
                model_factory=main_model_config.get("model_factory"),
                timeout_seconds=main_model_config.get("timeout_seconds"),
                concurrency_limit=main_model_config.get("concurrency_limit"),
                prompt_cache=main_prompt_cache, extra_body=extra_body,
            ))

    _capture_model_versions(versions, model_list, records, main_model_config)
    return model_list


def _capture_model_versions(versions, model_list, records, default_record):
    if versions is None:
        return
    records_by_alias = {row.get("display_name"): row for row in reversed(records)}
    for config in model_list:
        row = records_by_alias.get(config.cite_name, default_record)
        versions.setdefault(config.cite_name, (row.get("model_id"), model_record_revision(row)))
