# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Bind explicitly supported model administration calls to Runtime."""

import logging

from fastapi import APIRouter, Request
from fastapi.encoders import jsonable_encoder
from pydantic import ValidationError
from starlette.responses import JSONResponse

from contracts.agentos import BODY_KEY, PRINCIPAL_KEY, ModelAdministrationOperation
from contracts.errors.exceptions import ModelProviderError
from contracts.model_administration import (
    ModelBatchUpdate,
    ModelHealthcheck,
    ModelProbe,
    ModelProfileProbe,
    ModelProviderDiscovery,
    ModelProviderImport,
    ModelProviderList,
    ModelRegistration,
    ModelSelection,
    ModelTenantDeactivation,
    ModelUpdate,
)
from infrastructure.rdb.model_records import deactivate_tenant_models, get_model_by_model_id
from nexent.core.concurrency import run_blocking
from nexent.core.model_errors import model_error_diagnostics
from runtime.model import health, registry

logger = logging.getLogger(__name__)


def _safe_result(value):
    if isinstance(value, dict):
        return {
            key: ("Model connectivity check failed" if key == "error" and item else _safe_result(item))
            for key, item in value.items()
            if key != "api_key"
        }
    if isinstance(value, list):
        return [_safe_result(item) for item in value]
    return value


async def _probe(payload: ModelProbe, actor):
    config = payload.model_dump(exclude={"probe_model_id"})
    needs_key = payload.api_key in (None, "", "sk-no-api-key")
    needs_token = payload.model_type in {"stt", "tts"} and not payload.access_token
    if payload.probe_model_id is not None and (needs_key or needs_token):
        stored = get_model_by_model_id(payload.probe_model_id, tenant_id=actor.tenant_id)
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
    return await health.verify_model_config_connectivity(config)


async def _deactivate_tenant(_payload: ModelTenantDeactivation, actor):
    return await run_blocking(
        "agentos-model-deactivate-tenant",
        deactivate_tenant_models,
        actor.user_id,
        actor.tenant_id,
        lane="control-io",
        owner="runtime.model",
    )


async def _profile_probe(payload, actor, request):
    from nexent.core.model_service.profiles.resolved_profile import ResolvedModelProfile
    from runtime.model.profile_probe import probe_until_disconnect

    profile = ResolvedModelProfile.model_validate(payload.profile)
    if profile.identity.tenant_id != actor.tenant_id:
        raise ValueError("Model profile tenant does not match the authenticated actor")
    return await probe_until_disconnect(profile, payload.api_key, payload.http_headers, request.is_disconnected)


def _endpoint(schema, call, *, request_aware=False):
    async def endpoint(request: Request):
        actor = request.scope.get(PRINCIPAL_KEY)
        if actor is None:
            return JSONResponse({"code": "AGENTOS_UNAUTHORIZED"}, status_code=401)
        try:
            payload = schema.model_validate_json(request.scope[BODY_KEY])
        except ValidationError:
            return JSONResponse({"code": "AGENTOS_INVALID_REQUEST"}, status_code=422)
        try:
            result = await call(payload, actor, request) if request_aware else await call(payload, actor)
        except LookupError:
            return JSONResponse({"code": "MODEL_NOT_FOUND"}, status_code=404)
        except ValueError:
            return JSONResponse({"code": "MODEL_INVALID_CONFIGURATION"}, status_code=400)
        except ModelProviderError as exc:
            return JSONResponse({"code": "MODEL_PROVIDER_ERROR"}, status_code=exc.upstream_status)
        except Exception as exc:
            # Provider failures can contain credentials, prompts or connection
            # details; redact recognizable secrets before logging the detail.
            diagnostics = model_error_diagnostics(exc)
            logger.warning(
                "AgentOS model administration failed operation=%s model_id=%s tenant=%s error_type=%s detail=%s",
                request.url.path,
                getattr(payload, "model_id", None),
                getattr(actor, "tenant_id", None),
                type(exc).__name__,
                str(diagnostics.get("error_message", ""))[:500],
            )
            return JSONResponse({"code": "MODEL_REQUEST_FAILED"}, status_code=502)
        return {"result": jsonable_encoder(_safe_result(result))}

    return endpoint


def create_model_administration_router() -> APIRouter:
    router = APIRouter()
    operations = (
        (ModelAdministrationOperation.REGISTER, ModelRegistration,
         lambda p, a: registry.create_model_for_tenant(a.user_id, a.tenant_id, p.definition())),
        (ModelAdministrationOperation.UPDATE, ModelUpdate,
         lambda p, a: registry.update_single_model_for_tenant(a.user_id, a.tenant_id, p.display_name, p.patch)),
        (ModelAdministrationOperation.DEACTIVATE, ModelSelection,
         lambda p, a: registry.delete_model_for_tenant(a.user_id, a.tenant_id, p.display_name)),
        (ModelAdministrationOperation.DEACTIVATE_TENANT, ModelTenantDeactivation, _deactivate_tenant),
        (ModelAdministrationOperation.IMPORT, ModelProviderImport,
         lambda p, a: registry.batch_create_models_for_tenant(a.user_id, a.tenant_id, p.model_dump())),
        (ModelAdministrationOperation.BATCH_UPDATE, ModelBatchUpdate,
         lambda p, a: registry.batch_update_models_for_tenant(a.user_id, a.tenant_id, p.patches)),
        (ModelAdministrationOperation.DISCOVER, ModelProviderDiscovery,
         lambda p, a: registry.create_provider_models_for_tenant(a.tenant_id, p.model_dump())),
        (ModelAdministrationOperation.LIST_PROVIDER, ModelProviderList,
         lambda p, a: registry.list_provider_models_for_tenant(a.tenant_id, p.provider, p.model_type)),
        (ModelAdministrationOperation.HEALTHCHECK, ModelHealthcheck,
         lambda p, a: health.check_model_connectivity(p.display_name, a.tenant_id, p.model_type, persist_status=p.persist_status)),
        (ModelAdministrationOperation.PROBE, ModelProbe, _probe),
    )
    for operation, schema, call in operations:
        router.add_api_route(
            operation.value, _endpoint(schema, call), methods=["POST"],
            include_in_schema=False, name=f"model_{operation.name.lower()}",
        )
    router.add_api_route(
        ModelAdministrationOperation.PROFILE_PROBE.value,
        _endpoint(ModelProfileProbe, _profile_probe, request_aware=True),
        methods=["POST"], include_in_schema=False, name="model_profile_probe",
    )
    return router
