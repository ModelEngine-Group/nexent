# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Tenant-scoped model administration. Only model execution crosses the AgentOS boundary."""

from contracts.errors.exceptions import ModelProviderError
from agentos.errors import RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError
from contracts.model.administration import (
    ModelBatchUpdate, ModelHealthcheck, ModelProbe, ModelProviderDiscovery, ModelProviderImport,
    ModelProviderList, ModelRegistration, ModelSelection, ModelUpdate,
)
from agentos.identity import ServicePrincipal
from infrastructure.rdb.model_records import deactivate_tenant_models as retire_models, get_model_by_model_id
from management.services.model import health, registry
from management.services.model.management import _backfill_default_model_slots
from nexent.core.concurrency import run_blocking


async def _execute(operation, *args, propagate_probe_errors=False, **kwargs):
    """Keep provider details and credentials out of public errors and results."""
    try:
        result = await operation(*args, **kwargs)
    except ModelProviderError as exc:
        raise ModelProviderError(exc.upstream_status, "Provider model request failed") from exc
    except LookupError as exc:
        raise LookupError("Model configuration not found") from exc
    except ValueError as exc:
        raise ValueError("Invalid or conflicting model configuration") from exc
    except Exception as exc:
        if propagate_probe_errors and isinstance(
            exc, (RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError)
        ):
            raise
        raise RuntimeError("Model request failed") from exc
    return _safe_result(result)


def _safe_result(value):
    if isinstance(value, dict):
        return {
            key: ("Model connectivity check failed" if key == "error" and item else _safe_result(item))
            for key, item in value.items()
            if key not in {"api_key", "access_token", "http_headers"}
        }
    if isinstance(value, list):
        return [_safe_result(item) for item in value]
    return value


async def _probe(payload: ModelProbe, actor):
    config = payload.model_dump(exclude={"probe_model_id", "grant"})
    needs_key = payload.api_key in (None, "", "sk-no-api-key")
    needs_token = payload.model_type in {"stt", "tts"} and not payload.access_token
    if payload.probe_model_id is not None and (needs_key or needs_token):
        stored = await run_blocking(
            "model-probe-credentials", get_model_by_model_id, payload.probe_model_id,
            tenant_id=actor.tenant_id, lane="control-io", owner="management.model",
        )
        if (
            stored
            and (payload.base_url or "").rstrip("/") == (stored.get("base_url") or "").rstrip("/")
            and stored.get("model_type") == payload.model_type
        ):
            if needs_key and stored.get("api_key"):
                config.update(
                    api_key=stored["api_key"],
                    model_factory=stored.get("model_factory"),
                    base_url=stored["base_url"],
                )
            if needs_token and payload.model_factory == stored.get("model_factory"):
                config["access_token"] = stored.get("access_token") or ""
    return await health.verify_model_config_connectivity(config, user_id=actor.user_id, tenant_id=actor.tenant_id)


async def _default_bindings(user_id, tenant_id, created_ids):
    return await run_blocking(
        "model-default-bindings",
        _backfill_default_model_slots,
        user_id,
        tenant_id,
        new_model_ids=set(created_ids),
        lane="control-io",
        owner="management",
    )


async def create_model_for_tenant(user_id, tenant_id, model_data, skip_default_backfill=False):
    definition = ModelRegistration(**model_data).definition()
    created_ids = await _execute(registry.create_model_for_tenant, user_id, tenant_id, definition)
    bindings = [] if skip_default_backfill else await _default_bindings(user_id, tenant_id, created_ids)
    return {"auto_configured_defaults": bindings}


async def batch_create_models_for_tenant(user_id, tenant_id, batch):
    payload = ModelProviderImport(**batch)
    created_ids = await _execute(registry.batch_create_models_for_tenant, user_id, tenant_id, payload.model_dump())
    return {"auto_configured_defaults": await _default_bindings(user_id, tenant_id, created_ids)}


async def update_single_model_for_tenant(user_id, tenant_id, display_name, model_data):
    payload = ModelUpdate(display_name=display_name, patch=model_data)
    await _execute(registry.update_single_model_for_tenant, user_id, tenant_id, payload.display_name, payload.patch)


async def batch_update_models_for_tenant(user_id, tenant_id, model_list):
    payload = ModelBatchUpdate(patches=model_list)
    await _execute(registry.batch_update_models_for_tenant, user_id, tenant_id, payload.patches)


async def delete_model_for_tenant(user_id, tenant_id, display_name):
    payload = ModelSelection(display_name=display_name)
    return await _execute(registry.delete_model_for_tenant, user_id, tenant_id, payload.display_name)


async def deactivate_tenant_models(user_id: str, tenant_id: str) -> int:
    count = await run_blocking("model-deactivate-tenant", retire_models, user_id, tenant_id,
                               lane="control-io", owner="management.model")
    if type(count) is not int or count < 0:
        raise RuntimeServiceUnavailableError("Invalid model cleanup result")
    return count


async def create_provider_models_for_tenant(tenant_id, provider_request, *, user_id):
    payload = ModelProviderDiscovery(**provider_request)
    return await _execute(registry.create_provider_models_for_tenant, tenant_id, payload.model_dump())


async def list_provider_models_for_tenant(tenant_id, provider, model_type, *, user_id):
    payload = ModelProviderList(provider=provider, model_type=model_type)
    return await _execute(registry.list_provider_models_for_tenant, tenant_id, payload.provider, payload.model_type)


async def check_model_connectivity(display_name, tenant_id, model_type=None, *, user_id, persist_status=True):
    payload = ModelHealthcheck(display_name=display_name, model_type=model_type, persist_status=persist_status)
    return await _execute(health.check_model_connectivity, payload.display_name, tenant_id, payload.model_type,
                          persist_status=payload.persist_status, user_id=user_id, propagate_probe_errors=True)


async def verify_model_config_connectivity(model_config, *, user_id, tenant_id):
    return await _execute(
        _probe, ModelProbe(**model_config), ServicePrincipal(user_id, tenant_id), propagate_probe_errors=True,
    )
