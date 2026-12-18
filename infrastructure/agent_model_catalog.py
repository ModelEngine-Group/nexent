# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Capture model bindings for Agent preparation in either service."""

from contracts.model_names import get_model_name_from_config
from nexent.core.agents.contracts.config import ModelConfig
from nexent.core.model_service.profiles.outlet_storage import ProfileStorageError
from nexent.core.models.prompt_cache import resolve_prompt_cache_profile

from infrastructure.agent_model_config import (
    _resolved_model_config,
    create_model_config_from_record,
    model_record_revision,
)
from infrastructure.model_adapter import restore_model_snapshot
from infrastructure.rdb.model_bindings import get_bound_model
from infrastructure.rdb.model_records import get_model_records
from infrastructure.system_configuration.runtime import get_config_snapshot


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
