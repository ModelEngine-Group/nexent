# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Management owns tenant selection and status changes. Runtime owns provider I/O."""

import asyncio

from agentos.errors import RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError
from agentos.model_probe import ConnectionProbe
from contracts.model.requests import ModelConnectStatusEnum
from infrastructure.rdb.model_records import get_model_by_display_name, update_model_record
from management.services.model import probe
from nexent.core.concurrency import run_blocking


async def _connection(model, *, user_id, tenant_id, saved=False):
    name = model.get("model_name", "")
    if saved and model.get("model_repo"):
        name = f"{model['model_repo']}/{name}"
    factory = model.get("model_factory")
    if not saved:
        factory = probe._infer_model_factory(model["model_type"], model.get("base_url", ""), factory)
    check = ConnectionProbe(
        model_name=name, model_type=model["model_type"], model_base_url=model.get("base_url") or "",
        model_api_key=model.get("api_key"), ssl_verify=model.get("ssl_verify", True),
        model_factory=factory, model_appid=model.get("model_appid"), access_token=model.get("access_token"),
        display_name=model.get("display_name") if saved else None, timeout_seconds=model.get("timeout_seconds"),
        temperature=model.get("temperature"), top_p=model.get("top_p"), extra_params=model.get("extra_params"),
    )
    result, fallback = await probe.check_endpoint(check, user_id=user_id, tenant_id=tenant_id)
    return {"connectivity": result.ok, "model_name": name}, fallback


async def check_model_connectivity(display_name, tenant_id, model_type=None, *, user_id, persist_status=True):
    model = await run_blocking(
        "management-model-connectivity-load", get_model_by_display_name, display_name,
        tenant_id=tenant_id, model_type=model_type, lane="control-io", owner="management.model",
    )
    if not model:
        raise LookupError("MODEL_CONFIGURATION_NOT_FOUND")
    if model.get("model_type") in {"llm", "chat"}:
        from infrastructure.rdb.outlets import update_model_outlet_connectivity
        from nexent.core.model_service.profiles.outlet_storage import decode_resolved_model_profile
        from nexent.core.model_service.registry import model_service_references

        profile = decode_resolved_model_profile(model, registered_references=model_service_references())
        if profile.identity.tenant_id != tenant_id or profile.outlet_id != model["model_id"]:
            raise ValueError("MODEL_OUTLET_NOT_AVAILABLE")
        result = await probe.probe_model_profile(
            profile, model.get("api_key"), http_headers=model.get("http_headers") or {},
            user_id=user_id, tenant_id=tenant_id,
        )
        if persist_status:
            await run_blocking("management-outlet-connectivity-status", update_model_outlet_connectivity,
                model["model_id"], tenant_id, profile.config_revision,
                "available" if result["ok"] else "unavailable", lane="control-io", owner="management.model")
        return {"connectivity": result["ok"], "model_name": model["model_name"],
                **({"error": result["error"]["category"]} if result["error"] else {})}

    if not persist_status:
        return await verify_model_config_connectivity(model, user_id=user_id, tenant_id=tenant_id)

    async def save(status, **changes):
        await run_blocking(
            "management-model-connectivity-status", update_model_record, model["model_id"],
            {"connect_status": status, **changes}, tenant_id=tenant_id, lane="control-io", owner="management.model",
        )

    await save(ModelConnectStatusEnum.DETECTING.value)
    try:
        result, fallback = await _connection({**model, "display_name": display_name},
                                             user_id=user_id, tenant_id=tenant_id, saved=True)
    except (asyncio.CancelledError, RuntimeServiceUnavailableError, RuntimeServiceTimeoutError, RuntimeUpstreamError):
        # No conclusive provider result. Do not disable a model on a transport failure.
        await save(model.get("connect_status") or ModelConnectStatusEnum.NOT_DETECTED.value)
        raise
    except Exception:
        await save(ModelConnectStatusEnum.UNAVAILABLE.value)
        raise
    status = ModelConnectStatusEnum.AVAILABLE if result["connectivity"] else ModelConnectStatusEnum.UNAVAILABLE
    await save(status.value, **({"ssl_verify": False} if fallback else {}))
    return result


async def verify_model_config_connectivity(model_config, *, user_id, tenant_id):
    """Check drafts without persisting connection settings or status."""
    if model_config.get("model_type") in {"llm", "chat"}:
        from datetime import datetime, timezone

        from contracts.model.catalog import resolve_reasoning_capability
        from nexent.core.model_service.compatibility.legacy_outlet import build_legacy_outlet_snapshot

        name = model_config.get("model_name", "")
        profile = build_legacy_outlet_snapshot({**model_config, "model_id": 1, "tenant_id": tenant_id},
            legacy_capability=resolve_reasoning_capability(name, model_config.get("base_url"), model_config.get("model_factory")),
            migrated_at=datetime.now(timezone.utc).isoformat())
        result = await probe.probe_model_profile(
            profile, model_config.get("api_key"), http_headers=model_config.get("http_headers") or {},
            user_id=user_id, tenant_id=tenant_id,
        )
        return {"connectivity": result["ok"], "model_name": name,
                **({"error": result["error"]["category"]} if result["error"] else {})}
    result, _ = await _connection(model_config, user_id=user_id, tenant_id=tenant_id)
    if not result["connectivity"]:
        result["error"] = "Model connectivity check failed"
    return result
