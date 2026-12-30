# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""FastAPI App layer for model management endpoints.

This module exposes HTTP endpoints under the prefix "/model". It follows the App
layer contract:
- Parse and validate inputs using Pydantic models from `contracts.agent.requests` and FastAPI parameters.
- Delegate business logic to services and database layer; do not implement core logic here.
- Map domain/service exceptions to HTTP where necessary; avoid leaking internals.
- Return structured responses consistent with existing patterns for backward compatibility.

Authorization: Mutating endpoints require RBAC permissions (model:create /
model:edit / model:delete) via ``permission.authorization.dependencies.require``; read endpoints
require ``model:view``. Cross-tenant ``/manage/*`` endpoints additionally
require the SU role, or the ADMIN role when the targeted tenant is the
caller's own. Identity is resolved from the bearer token into a
``CurrentUser`` and propagated as ``user_id`` / ``tenant_id`` to services.
"""

import logging
import re
from http import HTTPStatus
from typing import Annotated, Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from contracts.constants.constants import (
    _AUDIT_SAFE_MODEL_KEYS,
    _CATALOG_UNAVAILABLE_MESSAGE,
    _MANAGE_ALLOWED_ROLES,
    MODEL_CREATE_PERMISSION,
    MODEL_DELETE_PERMISSION,
    MODEL_READ_PERMISSION,
    MODEL_UPDATE_PERMISSION,
    MODEL_USE_PERMISSION,
)
from contracts.constants.environment import CAPACITY_SUGGESTION_ENABLED
from contracts.errors.exceptions import (
    DuplicateError,
    ModelOutletConflictError,
    ModelOutletValidationError,
    ModelProviderError,
    TokenExpiredError,
)
from contracts.model.requests import (
    FIXED_INFERENCE_FIELDS_BY_TYPE,
    BackfillDefaultsRequest,
    BatchCreateModelsRequest,
    ManageBatchCreateModelsRequest,
    ManageProviderModelCreateRequest,
    ManageProviderModelListRequest,
    ManageTenantModelCreateRequest,
    ManageTenantModelDeleteRequest,
    ManageTenantModelHealthcheckRequest,
    ManageTenantModelListRequest,
    ManageTenantModelListResponse,
    ManageTenantModelUpdateRequest,
    ModelCapacitySuggestionRequest,
    ModelCapacitySuggestionResponse,
    ModelOutletCreateRequest,
    ModelOutletMigrationReviewRequest,
    ModelOutletPatchRequest,
    ModelOutletValidationRequest,
    ModelProbeRequest,
    ModelProfilePreviewInput,
    ModelRequest,
    ProviderModelRequest,
)
from nexent.core.model_service.profiles.configuration_inputs import ModelOutletPatchRequest as SDKModelOutletPatchRequest
from contracts.model.requests import CapacitySuggestionRequestFields as CapacitySuggestionFields
from contracts.access.roles import has_any_role
from permission.authorization.rbac import has_permission
from permission.authentication.session import authenticate, get_current_user_id
from management.utils.managed_read import managed_read
from management.utils.model_credentials import sanitize_model_credentials as _sanitize_model_credentials
from contracts.errors.exceptions import ManagementReadBusyError
from management.services.model.capacity import (
    _record_capacity_suggestion_accept,
    get_capacity_coverage,
    pop_capacity_accept_signal,
    suggest_capacity,
)
from agentos.errors import RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError
from management.services.model.commands import (
    check_model_connectivity,
    verify_model_config_connectivity,
)
from management.services.model.commands import (batch_create_models_for_tenant, batch_update_models_for_tenant, create_model_for_tenant, create_provider_models_for_tenant, delete_model_for_tenant, list_provider_models_for_tenant, update_single_model_for_tenant)
from permission.authorization.model_grants import ModelGrantValidationError
from management.services.model.management import (_backfill_default_model_slots, _ids_for_created_models, list_llm_models_for_tenant, list_models_for_admin, list_models_for_tenant)
from management.services.model.profiles import (
    confirm_outlet_migration,
    create_model_outlet,
    get_model_outlet,
    list_atomic_profiles,
    list_profile_protocols,
    preview_model_profile,
    preview_outlet_patch,
    update_model_outlet,
    validate_model_outlet,
)
from management.services.model.reasoning import (
    get_model_reasoning_capability,
)
from permission.authorization.dependencies import require
from permission.authorization.models import CurrentUser
from nexent.core.concurrency import run_blocking
from web.server.security_audit import record_security_event
from web.server.app_factory import ModelCredentialRoute
from permission.resources.access import INVENTORY_READ, require_inventory_scope
from permission.authorization.tenant_scope import resolve_tenant_scope

# Permission strings normalized by backend RBAC cache (lower-case type:subtype).
# Roles allowed on the cross-tenant /manage/* endpoints. ADMIN shares the same
# MODEL permission seeds as SU, so permission strings cannot separate the two
# and the role itself must be checked. ADMIN is scoped to its own tenant by
# ``_require_manage_scope``; SU may target any tenant.

from contracts.model.catalog import get_model_profile as _catalog_get_model_profile
from management.services.model.catalog import dump_full_catalog, list_catalog_providers, list_models_by_provider


router = APIRouter(prefix="/model", route_class=ModelCredentialRoute)
logger = logging.getLogger("model_management_app")

# Allowlisted payload keys that are safe to copy into audit entries; anything
# credential-like (api_key, access_token, ...) must never reach the log.


def _audit_safe_model_fields(data: dict) -> dict:
    """Pick the allowlisted, non-credential fields of a model payload for audit details."""
    return {key: data[key] for key in _AUDIT_SAFE_MODEL_KEYS if data.get(key) not in (None, "")}


# Shared response message for every catalog endpoint's failure branch.

# Control characters (including newlines/tabs) that must never reach a log
# line: catalog lookups interpolate user-supplied provider/model names.
_LOG_UNSAFE_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def _log_safe(value: Any) -> str:
    """Strip control characters so user input cannot forge log entries."""
    return _LOG_UNSAFE_CHARS.sub("", str(value))


def _require_admin_manage_scope(current_user: CurrentUser, target_tenant_id: str) -> None:
    """Migration review stays ADMIN/SU-only even when a custom role holds edit."""
    if not has_any_role(current_user.effective_roles, _MANAGE_ALLOWED_ROLES):
        raise HTTPException(
            status_code=HTTPStatus.FORBIDDEN,
            detail="This operation requires SU or tenant ADMIN role",
        )
    resolve_tenant_scope(
        current_user, target_tenant_id,
        denied_detail="Tenant admins may only manage models of their own tenant",
    )


def _require_manage_scope(current_user: CurrentUser, target_tenant_id: str) -> None:
    """Authorize a /manage/* call against the tenant it targets.

    SU may manage any tenant. ADMIN may manage only the tenant its token
    belongs to -- the tenant-resource page always passes the caller's own
    tenant_id, so restricting ADMIN outright would break tenant admins
    managing their own models while blocking no cross-tenant access. Any
    other role, or an ADMIN naming a foreign tenant, is rejected.
    """
    role = current_user.effective_roles
    can_manage_models = any(
        has_permission(role, point)
        for point in ("model:view", "model:create", "model:edit", "model:delete")
    )
    if not can_manage_models:
        raise HTTPException(
            status_code=HTTPStatus.FORBIDDEN,
            detail="This operation requires a role that can access models",
        )
    resolve_tenant_scope(
        current_user, target_tenant_id, denied_detail="Tenant admins may only manage models of their own tenant",
    )


def _provider_discovery_error_response(error: ModelProviderError) -> JSONResponse:
    """Reserve HTTP 401 for failures authenticating to Nexent."""
    if error.upstream_status == HTTPStatus.UNAUTHORIZED:
        return JSONResponse(
            status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            content={
                "code": "MODEL_PROVIDER_AUTH_FAILED",
                "message": "Model provider authentication failed. Check the model API key.",
            },
        )
    raise HTTPException(status_code=error.upstream_status, detail=error.message) from error


def _catalog_unavailable_response(status_code: HTTPStatus, **extra: Any) -> JSONResponse:
    """Uniform failure response shared by every catalog endpoint."""
    content: Dict[str, Any] = {
        "message": _CATALOG_UNAVAILABLE_MESSAGE,
        "catalog_available": False,
    }
    content.update(extra)
    return JSONResponse(status_code=status_code, content=content)


def _capacity_suggestion_response_to_model(
    result,
    reasoning_capability: Optional[dict] = None,
) -> ModelCapacitySuggestionResponse:
    suggestions = None
    if result.suggestions is not None:
        suggestions = CapacitySuggestionFields(
            context_window_tokens=result.suggestions.context_window_tokens,
            max_input_tokens=result.suggestions.max_input_tokens,
            max_output_tokens=result.suggestions.max_output_tokens,
            default_output_reserve_tokens=result.suggestions.default_output_reserve_tokens,
            tokenizer_family=result.suggestions.tokenizer_family,
        )

    return ModelCapacitySuggestionResponse(
        suggestions=suggestions,
        reasoning_capability=reasoning_capability,
        match_kind=result.match_kind.value,
        match_confidence=result.match_confidence.value if result.match_confidence else None,
        match_explanation=result.match_explanation,
        suggested_provider=result.suggested_provider,
        canonical_model_name=result.canonical_model_name,
        capability_profile_version=result.capability_profile_version,
        capacity_source_on_accept=result.capacity_source_on_accept,
    )


def _suggest_capacity_for_request(request: ModelCapacitySuggestionRequest) -> ModelCapacitySuggestionResponse:
    result = suggest_capacity(
        model_name=request.model_name,
        base_url=request.base_url,
        provider_hint=request.provider_hint,
        model_type=request.model_type,
        enabled=CAPACITY_SUGGESTION_ENABLED,
    )
    reasoning_capability = get_model_reasoning_capability(
        model_name=request.model_name,
        base_url=request.base_url,
        provider_hint=request.provider_hint,
    )
    return _capacity_suggestion_response_to_model(result, reasoning_capability)


def _capacity_suggestion_for_model_request(request: ModelRequest):
    if not CAPACITY_SUGGESTION_ENABLED:
        return None

    try:
        suggestion_request = ModelCapacitySuggestionRequest(
            model_name=request.model_name,
            base_url=request.base_url,
            provider_hint=request.model_factory,
            api_key=request.api_key,
            model_type=request.model_type,
        )
        return _suggest_capacity_for_request(suggestion_request).model_dump()
    except ValueError as exc:
        logger.debug("Capacity suggestion unavailable for connectivity request: %s", exc)
        return None
    except Exception as exc:
        logger.warning("Capacity suggestion failed during connectivity request: %s", exc)
        return None


@router.post("/create")
async def create_model(
    request: ModelRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(require(MODEL_CREATE_PERMISSION)),
):
    """Create a single model record for the current tenant.

    Responsibilities (App layer):
    - Validate `ModelRequest` payload.
    - Normalize request fields (e.g., replace localhost in `base_url`).
    - Delegate embedding dimension checks and record creation to services/db.
    - Ensure display name uniqueness at the app boundary; map conflicts accordingly.

    Args:
        request: Model configuration payload.
    """
    try:
        user_id, tenant_id = current_user.user_id, current_user.tenant_id
        model_data = request.model_dump()
        accept_signal = pop_capacity_accept_signal(model_data)
        # Batch-import flow control flag: popped here so it never reaches
        # the service/DB layer (same contract as the accept-signal fields).
        skip_backfill = bool(model_data.pop("skip_default_backfill", None))
        logger.debug(f"Start to create model, user_id: {user_id}, tenant_id: {tenant_id}")
        create_result = await create_model_for_tenant(
            user_id, tenant_id, model_data, skip_default_backfill=skip_backfill
        )
        if accept_signal is not None:
            _record_capacity_suggestion_accept(accept_signal["match_kind"], request.model_factory)
        record_security_event(
            "model_create",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details=_audit_safe_model_fields(model_data),
        )
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "auto_configured_defaults": create_result.get("auto_configured_defaults", []),
                "message": "Model created successfully",
            },
        )
    except ValueError as e:
        logging.error(f"Failed to create model: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.CONFLICT, detail=str(e))
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logging.error(f"Failed to create model: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/backfill_defaults")
async def backfill_default_model_slots(
    request: BackfillDefaultsRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(require(MODEL_CREATE_PERMISSION)),
):
    """Finalize default-model auto-configuration after a batch import.

    The batch dialog creates its rows one HTTP call at a time with
    skip_default_backfill set; this endpoint runs the auto-configuration
    ONCE with the whole batch's models as candidates, so empty slots get
    the best model of the batch instead of whichever row happened to be
    created first. Occupied slots (user- or system-configured) are never
    touched.
    """
    try:
        user_id, tenant_id = current_user.user_id, current_user.tenant_id
        created_ids = _ids_for_created_models(request.display_names, tenant_id)
        auto_configured = _backfill_default_model_slots(user_id, tenant_id, new_model_ids=created_ids)
        record_security_event(
            "model_defaults_backfill",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={"display_names": request.display_names, "auto_configured_defaults": auto_configured},
        )
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={"auto_configured_defaults": auto_configured, "message": "Default model backfill completed"},
        )
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logging.error(f"Failed to backfill default model slots: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/suggest-capacity")
async def suggest_model_capacity(
    request: ModelCapacitySuggestionRequest,
    current_user: CurrentUser = Depends(require(MODEL_READ_PERMISSION)),
):
    """Return a non-mutating capacity suggestion for a model add/edit form.

    Response uses the shared `/model/*` envelope ({message, data}) so the
    frontend service layer can unwrap it the same way as every other
    `/model/*` route. Returning the bare Pydantic model broke the dialog
    and coverage-banner integrations because the frontend reads
    `result.data` unconditionally.
    """
    try:
        result = _suggest_capacity_for_request(request)
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "message": "Successfully suggested model capacity",
                "data": jsonable_encoder(result),
            },
        )
    except ValueError as e:
        logging.error(f"Invalid capacity suggestion request: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(e))
    except HTTPException:
        raise
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logging.error(f"Failed to suggest model capacity: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/capacity-coverage")
@managed_read
def get_model_capacity_coverage(
    current_user: CurrentUser = Depends(require(MODEL_READ_PERMISSION, alternative=INVENTORY_READ)),
):
    """Return bare-capacity LLM/VLM coverage for the current tenant.

    Wrapped in the shared `{message, data}` envelope; see
    `suggest_model_capacity` for the same rationale.
    """
    try:
        tenant_id = current_user.tenant_id
        result = get_capacity_coverage(tenant_id)
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "message": "Successfully retrieved model capacity coverage",
                "data": jsonable_encoder(result),
            },
        )
    except HTTPException:
        raise
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logging.error(f"Failed to get model capacity coverage: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/provider/create")
async def create_provider_model(
    request: ProviderModelRequest,
    current_user: CurrentUser = Depends(require(MODEL_CREATE_PERMISSION)),
):
    """Create or refresh provider models for the current tenant in memory only.

    This endpoint fetches models from the specified provider and merges existing
    attributes (such as `max_tokens`). It does not persist new records; it
    returns the prepared model list for client consumption.

    Args:
        request: Provider and model type information.
    """
    try:
        provider_model_config = request.model_dump()
        tenant_id = current_user.tenant_id
        model_list = await create_provider_models_for_tenant(tenant_id, provider_model_config, user_id=current_user.user_id)
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "message": "Provider model created successfully",
                "data": _sanitize_model_credentials(model_list),
            },
        )
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except ModelProviderError as exc:
        return _provider_discovery_error_response(exc)
    except HTTPException:
        # Surface provider failures (e.g. 502 connection_failed) with the
        # status the service layer classified, instead of flattening every
        # error to 500. HTTPException is an Exception subclass, so it must be
        # caught before the generic handler below.
        raise
    except Exception as e:
        logging.error(f"Failed to create provider model: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/provider/batch_create")
async def batch_create_models(
    request: BatchCreateModelsRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(require(MODEL_CREATE_PERMISSION)),
):
    """Synchronize provider models for a tenant by creating/updating/deleting records.

    The request includes the authoritative list of models for a provider/type.
    Existing models not present in the incoming list are deleted (soft delete),
    and missing ones are created. Existing models may be updated (e.g., `max_tokens`).

    Args:
        request: Batch payload with provider, type, models, and optional API key.

    """
    try:
        user_id, tenant_id = current_user.user_id, current_user.tenant_id
        batch_model_config = request.model_dump()
        # Strip W11 accept-signal fields off every model entry before the
        # batch reaches the service/DB layer. Same audit-only contract as
        # the single-create path: pop now, emit the SLO counter on success.
        accept_signals = [
            signal
            for model in batch_model_config.get("models", [])
            if (signal := pop_capacity_accept_signal(model)) is not None
        ]
        batch_result = await batch_create_models_for_tenant(user_id, tenant_id, batch_model_config)
        provider = batch_model_config.get("provider")
        for signal in accept_signals:
            _record_capacity_suggestion_accept(signal["match_kind"], provider)
        audit_models = [_audit_safe_model_fields(model) for model in batch_model_config.get("models", [])]
        record_security_event(
            "model_batch_import",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={
                "provider": provider,
                "model_type": batch_model_config.get("type"),
                "models_count": len(audit_models),
                "models": audit_models,
            },
        )
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "message": "Batch create models successfully",
                "auto_configured_defaults": batch_result.get("auto_configured_defaults", []),
            },
        )
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except ValueError as e:
        # Malformed batch entries are client errors, not server faults.
        logging.error(f"Failed to batch create models: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.UNPROCESSABLE_ENTITY, detail=str(e))
    except Exception as e:
        logging.error(f"Failed to batch create models: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/provider/list")
async def get_provider_list(
    request: ProviderModelRequest,
    current_user: CurrentUser = Depends(require(MODEL_READ_PERMISSION)),
):
    """List persisted models for a provider and type for the current tenant.

    Args:
        request: Provider and model type to filter.

    """
    try:
        tenant_id = current_user.tenant_id
        model_list = await list_provider_models_for_tenant(tenant_id, request.provider, request.model_type, user_id=current_user.user_id)
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "message": "Successfully retrieved provider list",
                "data": jsonable_encoder(_sanitize_model_credentials(model_list)),
            },
        )
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logging.error(f"Failed to get provider list: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/update")
async def update_single_model(
    request: dict,
    http_request: Request,
    display_name: str = Query(..., description="Current display name of the model to update"),
    current_user: CurrentUser = Depends(require(MODEL_UPDATE_PERMISSION)),
):
    """Update a single model by its current `display_name`.

    The model is looked up using the `display_name` query parameter. The request
    body contains the fields to update, which may include a new `display_name`.

    Args:
        request: Arbitrary model fields to update (may include new display_name).
        display_name: Current display name of the model (query parameter for lookup).

    Raises:
        HTTPException: 404 if model not found, 409 if new `display_name` conflicts,
                       500 for unexpected errors.
    """
    try:
        user_id, tenant_id = current_user.user_id, current_user.tenant_id
        accept_signal = pop_capacity_accept_signal(request)
        await update_single_model_for_tenant(user_id, tenant_id, display_name, request)
        if accept_signal is not None:
            _record_capacity_suggestion_accept(accept_signal["match_kind"], request.get("model_factory"))
        record_security_event(
            "model_update",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={"display_name": display_name, "updated_fields": sorted(request.keys())},
        )
        return JSONResponse(status_code=HTTPStatus.OK, content={"message": "Model updated successfully"})
    except LookupError as e:
        logging.error(f"Failed to update model: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(e))
    except ValueError as e:
        logging.error(f"Failed to update model: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.CONFLICT, detail=str(e))
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logging.error(f"Failed to update model: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/batch_update")
async def batch_update_models(
    request: List[dict],
    http_request: Request,
    current_user: CurrentUser = Depends(require(MODEL_UPDATE_PERMISSION)),
):
    """Batch update multiple models for the current tenant.

    Args:
        request: List of partial model payloads with `model_id` fields.
    """
    try:
        user_id, tenant_id = current_user.user_id, current_user.tenant_id
        await batch_update_models_for_tenant(user_id, tenant_id, request)
        record_security_event(
            "model_batch_update",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={
                "models_count": len(request),
                "model_ids": [item.get("model_id") for item in request if isinstance(item, dict)],
            },
        )
        return JSONResponse(status_code=HTTPStatus.OK, content={"message": "Batch update models successfully"})
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logging.error(f"Failed to batch update models: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/delete")
async def delete_model(
    http_request: Request,
    display_name: str = Query(..., embed=True),
    current_user: CurrentUser = Depends(require(MODEL_DELETE_PERMISSION)),
):
    """Soft delete model(s) by `display_name` for the current tenant.

    Behavior:
    - If the model type is `embedding` or `multi_embedding`, both records with the
      same `display_name` will be deleted to keep them in sync.

    Args:
        display_name: Display name of the model to delete (unique key).
    """
    try:
        user_id, tenant_id = current_user.user_id, current_user.tenant_id
        logger.info(f"Start to delete model, user_id: {user_id}, tenant_id: {tenant_id}")
        model_name = await delete_model_for_tenant(user_id, tenant_id, display_name)
        record_security_event(
            "model_delete",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={"display_name": display_name},
        )
        return JSONResponse(
            status_code=HTTPStatus.OK, content={"message": "Model deleted successfully", "data": model_name}
        )
    except LookupError as e:
        logging.error(f"Failed to delete model: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(e))
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logging.error(f"Failed to delete model: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/list")
async def get_model_list(
    current_user: CurrentUser = Depends(
        require(MODEL_READ_PERMISSION, alternative=MODEL_USE_PERMISSION)
    ),
):
    """Get detailed information for all models for the current tenant.

    Returns each model enriched with repo-qualified `model_name` and a normalized
    `connect_status` value.
    """

    try:
        tenant_id = current_user.tenant_id
        logger.debug(f"Start to list models, user_id: {current_user.user_id}, tenant_id: {tenant_id}")
        model_list = await list_models_for_tenant(tenant_id, user=current_user)
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "message": "Successfully retrieved model list",
                "data": jsonable_encoder(_sanitize_model_credentials(model_list)),
            },
        )
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logging.error(f"Failed to list models: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/llm_list")
async def get_llm_model_list(
    current_user: CurrentUser = Depends(
        require(MODEL_READ_PERMISSION, alternative=MODEL_USE_PERMISSION)
    ),
):
    """Get list of LLM models for the current tenant."""
    try:
        tenant_id = current_user.tenant_id
        llm_list = await list_llm_models_for_tenant(tenant_id, user=current_user)
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "message": "Successfully retrieved LLM list",
                "data": jsonable_encoder(_sanitize_model_credentials(llm_list)),
            },
        )
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logging.error(f"Failed to retrieve LLM list: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


_PROBE_TRANSPORT_ERRORS = (RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError)


def _probe_transport_error(exc):
    if isinstance(exc, RuntimeServiceTimeoutError) or getattr(exc, "status_code", None) == 504:
        return HTTPException(status_code=HTTPStatus.GATEWAY_TIMEOUT, detail="Model probe timed out")
    if isinstance(exc, RuntimeServiceUnavailableError) or getattr(exc, "status_code", None) == 503:
        return HTTPException(status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail="Model runtime unavailable")
    return HTTPException(status_code=HTTPStatus.BAD_GATEWAY, detail="Model probe failed")


@router.post("/healthcheck")
async def check_model_health(
    display_name: Annotated[str, Query(..., description="Display name to check")],
    model_type: Annotated[str, Query(..., description="...")],
    current_user: CurrentUser = Depends(require(MODEL_UPDATE_PERMISSION)),
):
    """Check and update model connectivity, returning the latest status.

    Args:
        display_name: Display name of the model to check.
    """
    try:
        tenant_id = current_user.tenant_id
        result = await check_model_connectivity(display_name, tenant_id, model_type, user_id=current_user.user_id)
        return JSONResponse(
            status_code=HTTPStatus.OK, content={"message": "Successfully checked model connectivity", "data": result}
        )
    except _PROBE_TRANSPORT_ERRORS as exc:
        raise _probe_transport_error(exc) from exc
    except LookupError as e:
        logging.error(f"Failed to check model connectivity: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(e))
    except ValueError as e:
        logging.error(f"Invalid model configuration: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(e))
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logging.error(f"Failed to check model connectivity: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))




@router.post("/temporary_healthcheck")
async def check_temporary_model_health(
    request: ModelProbeRequest,
    current_user: CurrentUser = Depends(authenticate),
):
    """Verify connectivity for the provided model configuration without persisting it.

    Authentication only: any tenant user may verify a candidate model config.

    Args:
        request: Model configuration to verify.
    """
    try:
        result = await verify_model_config_connectivity(request.model_dump(), user_id=current_user.user_id, tenant_id=current_user.tenant_id)
        if result.get("connectivity") is True:
            # Capacity suggestions use the local model catalog after a successful probe.
            result["capacity_suggestion"] = await run_blocking(
                "model-capacity-suggestion",
                _capacity_suggestion_for_model_request,
                request,
            )
        else:
            result["capacity_suggestion"] = None
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={"message": "Successfully verified model connectivity", "data": result},
        )
    except _PROBE_TRANSPORT_ERRORS as exc:
        raise _probe_transport_error(exc) from exc
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except ValueError as exc:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail="Invalid model configuration") from exc
    except Exception as e:
        logging.error(f"Failed to verify model connectivity: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


# Manage Tenant Model CRUD Endpoints
# ---------------------------------------------------------------------------


@router.post("/manage/healthcheck")
async def manage_check_model_health(
    request: ManageTenantModelHealthcheckRequest,
    current_user: CurrentUser = Depends(require(MODEL_UPDATE_PERMISSION, alternative=INVENTORY_READ)),
):
    """Check and update model connectivity for a specified tenant (admin/manage operation).

    This endpoint allows checking connectivity for any tenant's model, typically used by super admins.

    Args:
        request: Query request with target tenant_id and model display_name.

    Returns:
        Connectivity check result with updated status.
    """
    read_only = not has_any_role(current_user.effective_roles, _MANAGE_ALLOWED_ROLES)
    if read_only:
        require_inventory_scope(current_user, request.tenant_id)
    else:
        _require_manage_scope(current_user, request.tenant_id)
    try:
        logger.debug(
            f"Start to check model connectivity for tenant, user_id: {current_user.user_id}, "
            f"target_tenant_id: {request.tenant_id}, display_name: {request.display_name}"
        )

        result = await check_model_connectivity(
            request.display_name, request.tenant_id, request.model_type,
            **({"persist_status": False} if read_only else {}),
         user_id=current_user.user_id)
        if read_only and not result.get("connectivity"):
            result["error"] = "Model connectivity check failed"
        return JSONResponse(
            status_code=HTTPStatus.OK, content={"message": "Successfully checked model connectivity", "data": result}
        )
    except _PROBE_TRANSPORT_ERRORS as exc:
        raise _probe_transport_error(exc) from exc
    except LookupError as e:
        logging.error(f"Failed to check model connectivity for tenant: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(e))
    except ValueError as e:
        logging.error(f"Invalid model configuration: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(e))
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logging.error(f"Failed to check model connectivity for tenant: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/manage/create")
async def manage_create_model(
    request: ManageTenantModelCreateRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(require(MODEL_CREATE_PERMISSION)),
):
    """Create a model in a specified tenant (admin/manage operation).

    This endpoint allows creating models for any tenant, typically used by super admins.

    Args:
        request: Model configuration with target tenant_id.

    Returns:
        Success message on successful creation.
    """
    _require_manage_scope(current_user, request.tenant_id)
    try:
        user_id = current_user.user_id
        logger.debug(f"Start to create model for tenant, user_id: {user_id}, target_tenant_id: {request.tenant_id}")

        model_data = request.model_dump(exclude={"tenant_id"})
        # Strip W11 accept-signal fields before the dict reaches the
        # service (which calls create_model_record -> SQLAlchemy insert).
        # Without the pop, the fields would fall through to .values() and
        # raise "Unconsumed column names"; without the recorder call,
        # operator-accepted suggestions saved by SU/asset-owner via
        # /manage/* would silently miss the accept_total SLO numerator.
        accept_signal = pop_capacity_accept_signal(model_data)
        create_result = await create_model_for_tenant(user_id, request.tenant_id, model_data)
        if accept_signal is not None:
            _record_capacity_suggestion_accept(accept_signal["match_kind"], request.model_factory)
        record_security_event(
            "tenant_model_create",
            request=http_request,
            user_id=user_id,
            tenant_id=current_user.tenant_id,
            details={"target_tenant_id": request.tenant_id, **_audit_safe_model_fields(model_data)},
        )
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "auto_configured_defaults": create_result.get("auto_configured_defaults", []),
                "message": "Model created successfully",
                "data": {"tenant_id": request.tenant_id},
            },
        )
    except ValueError as e:
        logging.error(f"Failed to create model for tenant: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.CONFLICT, detail=str(e))
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logging.error(f"Failed to create model for tenant: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/manage/update")
async def manage_update_model(
    request: ManageTenantModelUpdateRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(require(MODEL_UPDATE_PERMISSION)),
):
    """Update a model in a specified tenant (admin/manage operation).

    This endpoint allows updating models for any tenant, typically used by super admins.

    Args:
        request: Update payload with target tenant_id and current display_name.

    Returns:
        Success message on successful update.
    """
    _require_manage_scope(current_user, request.tenant_id)
    try:
        user_id = current_user.user_id
        logger.debug(
            f"Start to update model for tenant, user_id: {user_id}, target_tenant_id: {request.tenant_id}, "
            f"current_display_name: {request.current_display_name}"
        )

        model_data = request.model_dump(exclude={"tenant_id", "current_display_name"}, exclude_unset=True)
        # Same audit-only contract as /manage/create above: pop before
        # the dict reaches update_model_record, emit after persist.
        accept_signal = pop_capacity_accept_signal(model_data)
        await update_single_model_for_tenant(user_id, request.tenant_id, request.current_display_name, model_data)
        if accept_signal is not None:
            _record_capacity_suggestion_accept(accept_signal["match_kind"], request.model_factory)
        record_security_event(
            "tenant_model_update",
            request=http_request,
            user_id=user_id,
            tenant_id=current_user.tenant_id,
            details={
                "target_tenant_id": request.tenant_id,
                "current_display_name": request.current_display_name,
                **_audit_safe_model_fields(model_data),
            },
        )
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={"message": "Model updated successfully", "data": {"tenant_id": request.tenant_id}},
        )
    except LookupError as e:
        logging.error(f"Failed to update model for tenant: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(e))
    except ValueError as e:
        logging.error(f"Failed to update model for tenant: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.CONFLICT, detail=str(e))
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logging.error(f"Failed to update model for tenant: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/manage/delete")
async def manage_delete_model(
    request: ManageTenantModelDeleteRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(require(MODEL_DELETE_PERMISSION)),
):
    """Delete a model from a specified tenant (admin/manage operation).

    This endpoint allows deleting models from any tenant, typically used by super admins.

    Args:
        request: Delete request with target tenant_id and display_name.

    Returns:
        Success message with deleted model name.
    """
    _require_manage_scope(current_user, request.tenant_id)
    try:
        user_id = current_user.user_id
        logger.debug(
            f"Start to delete model for tenant, user_id: {user_id}, target_tenant_id: {request.tenant_id}, "
            f"display_name: {request.display_name}"
        )

        model_name = await delete_model_for_tenant(user_id, request.tenant_id, request.display_name)
        record_security_event(
            "tenant_model_delete",
            request=http_request,
            user_id=user_id,
            tenant_id=current_user.tenant_id,
            details={"target_tenant_id": request.tenant_id, "display_name": request.display_name},
        )
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "message": "Model deleted successfully",
                "data": {"tenant_id": request.tenant_id, "display_name": model_name},
            },
        )
    except LookupError as e:
        logging.error(f"Failed to delete model for tenant: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(e))
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logging.error(f"Failed to delete model for tenant: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/manage/batch_create")
async def manage_batch_create_models(
    request: ManageBatchCreateModelsRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(require(MODEL_CREATE_PERMISSION)),
):
    """Batch create/update models in a specified tenant (admin/manage operation).

    This endpoint synchronizes provider models for any tenant by creating/updating/deleting records.
    Typically used by super admins to bulk import models.

    Args:
        request: Batch payload with target tenant_id, provider, type, api_key, and models list.

    Returns:
        Success message on completion.
    """
    _require_manage_scope(current_user, request.tenant_id)
    try:
        user_id = current_user.user_id
        logger.debug(
            f"Start to batch create models for tenant, user_id: {user_id}, target_tenant_id: {request.tenant_id}, "
            f"provider: {request.provider}, type: {request.type}, models count: {len(request.models)}"
        )

        batch_model_config = request.model_dump()
        # Mirror /provider/batch_create: pop W11 accept-signal fields per
        # model before the dict reaches the service/DB layer; emit the SLO
        # counter only after the batch persist call succeeds.
        accept_signals = [
            signal
            for model in batch_model_config.get("models", [])
            if (signal := pop_capacity_accept_signal(model)) is not None
        ]
        batch_result = await batch_create_models_for_tenant(user_id, request.tenant_id, batch_model_config)
        for signal in accept_signals:
            _record_capacity_suggestion_accept(signal["match_kind"], request.provider)
        audit_models = [_audit_safe_model_fields(model) for model in batch_model_config.get("models", [])]
        record_security_event(
            "tenant_model_batch_import",
            request=http_request,
            user_id=user_id,
            tenant_id=current_user.tenant_id,
            details={
                "target_tenant_id": request.tenant_id,
                "provider": request.provider,
                "model_type": request.type,
                "models_count": len(audit_models),
                "models": audit_models,
            },
        )
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "message": "Batch create models successfully",
                "auto_configured_defaults": batch_result.get("auto_configured_defaults", []),
                "data": {
                    "tenant_id": request.tenant_id,
                    "provider": request.provider,
                    "type": request.type,
                    "models_count": len(request.models),
                },
            },
        )
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logging.error(f"Failed to batch create models for tenant: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/manage/list", response_model=ManageTenantModelListResponse)
async def manage_list_models(
    request: ManageTenantModelListRequest,
    current_user: CurrentUser = Depends(require(MODEL_READ_PERMISSION, alternative=INVENTORY_READ)),
):
    """List models for a specified tenant (admin/manage operation).

    This endpoint allows querying models for any tenant, typically used by super admins.

    Args:
        request: Query request with target tenant_id and pagination params.

    Returns:
        Paginated model list for the specified tenant.
    """
    if has_any_role(current_user.effective_roles, {"OPS"}) and not has_any_role(
        current_user.effective_roles, _MANAGE_ALLOWED_ROLES
    ):
        require_inventory_scope(current_user, request.tenant_id)
    else:
        _require_manage_scope(current_user, request.tenant_id)
    try:
        logger.debug(
            f"Start to list models for tenant, user_id: {current_user.user_id}, target_tenant_id: {request.tenant_id}, "
            f"page: {request.page}, page_size: {request.page_size}"
        )

        result = await list_models_for_admin(request.tenant_id, request.model_type, request.page, request.page_size)
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "message": "Successfully retrieved model list",
                "data": jsonable_encoder(_sanitize_model_credentials(result)),
            },
        )
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except ManagementReadBusyError:
        raise
    except Exception as e:
        logging.error(f"Failed to list models for tenant: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/manage/provider/list")
async def manage_list_provider_models(
    request: ManageProviderModelListRequest,
    current_user: CurrentUser = Depends(require(MODEL_READ_PERMISSION)),
):
    """List provider models for a specified tenant (admin/manage operation).

    This endpoint fetches persisted models from a provider for any tenant,
    typically used by super admins when bulk importing models.

    Args:
        request: Query request with target tenant_id, provider, model_type.

    Returns:
        List of available provider models for the specified tenant.
    """
    _require_manage_scope(current_user, request.tenant_id)
    try:
        logger.debug(
            f"Start to list provider models for tenant, user_id: {current_user.user_id}, target_tenant_id: {request.tenant_id}, "
            f"provider: {request.provider}, model_type: {request.model_type}"
        )

        model_list = await list_provider_models_for_tenant(request.tenant_id, request.provider, request.model_type, user_id=current_user.user_id)
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "message": "Successfully retrieved provider model list",
                "data": jsonable_encoder(_sanitize_model_credentials(model_list)),
            },
        )
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logging.error(f"Failed to list provider models for tenant: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/manage/provider/create")
async def manage_create_provider_models(
    request: ManageProviderModelCreateRequest,
    current_user: CurrentUser = Depends(require(MODEL_CREATE_PERMISSION)),
):
    """Create/fetch provider models for a specified tenant (admin/manage operation).

    This endpoint fetches available models from a provider and prepares them for
    bulk importing into a specific tenant, typically used by super admins.

    Args:
        request: Query request with target tenant_id, provider, model_type, and optional api_key/base_url.

    Returns:
        List of available provider models for the specified tenant.
    """
    _require_manage_scope(current_user, request.tenant_id)
    try:
        logger.debug(
            f"Start to create provider models for tenant, user_id: {current_user.user_id}, target_tenant_id: {request.tenant_id}, "
            f"provider: {request.provider}, model_type: {request.model_type}"
        )

        # Build provider request dict for the service function
        provider_request = {
            "provider": request.provider,
            "model_type": request.model_type,
            "api_key": request.api_key,
            "base_url": request.base_url,
            "ssl_verify": request.ssl_verify,
            "timeout_seconds": request.timeout_seconds,
            "http_headers": request.http_headers,
        }
        model_list = await create_provider_models_for_tenant(request.tenant_id, provider_request, user_id=current_user.user_id)
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "message": "Successfully created provider models",
                "data": jsonable_encoder(_sanitize_model_credentials(model_list)),
            },
        )
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except ModelProviderError as exc:
        return _provider_discovery_error_response(exc)
    except HTTPException:
        # Same contract as /provider/create: keep the classified provider
        # status (e.g. 502) instead of flattening it to 500.
        raise
    except Exception as e:
        logging.error(f"Failed to create provider models for tenant: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


# =============================================================================
# Model Catalog (预置模型目录) - readonly endpoints for frontend autocompletion
# =============================================================================


@router.get("/catalog/all")
async def get_model_catalog_all(
    authorization: Optional[str] = Header(None),
):
    """Return the entire preset model catalog in a single HTTP call.

    The payload contains every provider (display name + default base URL)
    together with every model's full prefill profile.  The frontend performs
    filtering, model list rendering and single-profile lookup locally without
    issuing additional backend requests.

    Authorization is accepted (for consistency) but not required.  The
    catalog contains only public metadata.
    """
    try:
        try:
            get_current_user_id(authorization)
        except Exception:  # noqa: BLE001
            pass

        data = dump_full_catalog()
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "message": "ok",
                "catalog_available": True,
                "data": data,
            },
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("Dumping full catalog failed: %s", e)
        return _catalog_unavailable_response(
            HTTPStatus.OK,
            data={"version": "0.0.0", "metadata": {}, "providers": []},
        )


@router.get("/catalog/providers")
async def list_model_catalog_providers(
    authorization: Optional[str] = Header(None),
):
    """List all providers declared in the preset model catalog.

    The response includes each provider's display name, default base URL,
    supported model types and how many preset models it contains.  The
    endpoint is intentionally lightweight so the frontend can decide which
    providers to render a "From preset" entry-point for.

    Authorization is accepted (for consistency) but not required.  The
    catalog contains only public metadata.
    """
    try:
        # Validate the caller is still a real user.  Failure here means the
        # frontend is not logged in (rare for model-config page); we still
        # return catalog data since it carries no tenant information.
        try:
            get_current_user_id(authorization)
        except Exception:  # noqa: BLE001
            pass

        providers = list_catalog_providers()
        data = [p.model_dump(mode="json") for p in providers]
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "message": "ok",
                "catalog_available": True,
                "data": data,
            },
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("Listing catalog providers failed: %s", e)
        return _catalog_unavailable_response(HTTPStatus.OK, data=[])


@router.get("/catalog/inference_field_specs")
async def get_inference_field_specs(
    authorization: Optional[str] = Header(None),
):
    """Return fixed inference field specifications grouped by model type.

    v2.6.0: The frontend uses this to dynamically render the advanced-settings
    form for each model type (LLM/Embedding/STT/TTS/...). Defining the field
    set in one place (backend contracts.agent.requests) avoids hardcoding two copies.
    """
    try:
        try:
            get_current_user_id(authorization)
        except Exception:  # noqa: BLE001
            pass

        data = {
            model_type: [spec.model_dump(mode="json") for spec in specs]
            for model_type, specs in FIXED_INFERENCE_FIELDS_BY_TYPE.items()
        }
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "message": "ok",
                "data": data,
            },
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("Returning inference field specs failed: %s", e)
        return JSONResponse(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            content={
                "message": "failed to load inference field specs",
                "data": {},
            },
        )


@router.get("/catalog/{provider}/models")
async def list_model_catalog_models(
    provider: str,
    model_type: Annotated[Optional[str], Query()] = None,
    authorization: Optional[str] = Header(None),
):
    """List preset models inside one specific provider (optionally filtered by type).

    Returns a list of ``{model_name, profile}`` pairs.  ``profile`` contains
    the exact fields the frontend needs to prefill the Add-Model dialog form.
    """
    try:
        try:
            get_current_user_id(authorization)
        except Exception:  # noqa: BLE001
            pass

        models = list_models_by_provider(provider, model_type)
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "message": "ok",
                "catalog_available": True,
                "provider": provider,
                "filter_model_type": model_type,
                "data": models,
            },
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("Listing catalog models for %s failed: %s", _log_safe(provider), e)
        return _catalog_unavailable_response(
            HTTPStatus.OK,
            provider=provider,
            filter_model_type=model_type,
            data=[],
        )


@router.get("/catalog/{provider}/{model_name:path}")
async def get_model_catalog_profile(
    provider: str,
    model_name: str,
    authorization: Optional[str] = Header(None),
):
    """Return the exact preset profile for a single (provider, model_name).

    Used by the Add-Model dialog immediately after the operator selects a
    preset entry from the dropdown -- the returned ``profile`` dict is the
    source of truth for prefilling every field (base_url, context_window,
    chunk sizes, tokenizer, ...).  ``model_name`` uses ``:path`` capture so
    slashed identifiers like ``Qwen/Qwen3-8B`` round-trip correctly.
    """
    try:
        try:
            get_current_user_id(authorization)
        except Exception:  # noqa: BLE001
            pass

        profile = _catalog_get_model_profile(provider, model_name)
        if profile is None:
            return JSONResponse(
                status_code=HTTPStatus.NOT_FOUND,
                content={
                    "message": f"No catalog profile for {provider}/{model_name}",
                    "catalog_available": True,
                    "provider": provider,
                    "model_name": model_name,
                    "data": None,
                },
            )
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "message": "ok",
                "catalog_available": True,
                "provider": provider,
                "model_name": model_name,
                "data": profile.model_dump(mode="json"),
            },
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("Get catalog profile for %s/%s failed: %s", _log_safe(provider), _log_safe(model_name), e)
        return _catalog_unavailable_response(
            HTTPStatus.INTERNAL_SERVER_ERROR,
            provider=provider,
            model_name=model_name,
            data=None,
        )


@router.get("/model_profiles")
async def get_model_profiles(
    query: str = Query("", max_length=200),
    family: Optional[str] = Query(None, max_length=100),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(require(MODEL_READ_PERMISSION)),
):
    """List local model references without claiming provider/model qualification."""

    data = await run_blocking("model-profile-list", list_atomic_profiles, "model",
                              query=query, family=family, page=page, page_size=page_size)
    return JSONResponse(status_code=HTTPStatus.OK, content={"data": data})


@router.get("/provider_profiles")
async def get_provider_profiles(
    query: str = Query("", max_length=200),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(require(MODEL_READ_PERMISSION)),
):
    """List provider references; endpoint hints are suggestions only."""

    data = await run_blocking("provider-profile-list", list_atomic_profiles, "provider",
                              query=query, page=page, page_size=page_size)
    return JSONResponse(status_code=HTTPStatus.OK, content={"data": data})


@router.get("/profile_protocols")
async def get_profile_protocols(current_user: CurrentUser = Depends(require(MODEL_READ_PERMISSION))):
    """List the SDK's registered protocol and authentication choices."""

    return JSONResponse(status_code=HTTPStatus.OK, content={"data": list_profile_protocols()})


@router.post("/profile_previews")
async def create_profile_preview(
    request: ModelProfilePreviewInput,
    current_user: CurrentUser = Depends(require(MODEL_READ_PERMISSION)),
):
    """Compose a draft from trusted catalog selections without saving an outlet."""

    try:
        data = await run_blocking("model-profile-preview", preview_model_profile, request, current_user.tenant_id)
        return JSONResponse(status_code=HTTPStatus.OK, content={"data": data})
    except ModelOutletConflictError:
        raise HTTPException(HTTPStatus.CONFLICT, detail="MODEL_OUTLET_VERSION_CONFLICT") from None
    except ModelOutletValidationError as error:
        raise HTTPException(HTTPStatus.BAD_REQUEST, detail={"code": "MODEL_OUTLET_INVALID",
            "details": {"category": error.category, "field": error.path}}) from None


@router.post("/outlets")
async def create_model_outlet_endpoint(
    request: ModelOutletCreateRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(require(MODEL_CREATE_PERMISSION)),
):
    """Save a fully composed LLM outlet under the authenticated tenant."""

    try:
        data = await run_blocking("model-outlet-create", create_model_outlet, request,
                                  current_user.user_id, current_user.tenant_id)
        record_security_event("model_create", request=http_request,
            user_id=current_user.user_id, tenant_id=current_user.tenant_id,
            details={"model_id": data["model_id"], "model_name": request.request_model_id,
                     "display_name": request.display_name or request.request_model_id})
        return JSONResponse(status_code=HTTPStatus.OK, content={"data": data})
    except DuplicateError:
        raise HTTPException(HTTPStatus.CONFLICT, detail={
            "code": "MODEL_DISPLAY_NAME_CONFLICT",
            "message": "The display name is already in use.",
            "details": {"field": "display_name"},
        }) from None
    except ModelOutletConflictError:
        raise HTTPException(HTTPStatus.CONFLICT, detail="MODEL_OUTLET_VERSION_CONFLICT") from None
    except ModelOutletValidationError as error:
        raise HTTPException(HTTPStatus.BAD_REQUEST, detail={"code": "MODEL_OUTLET_INVALID",
            "details": {"category": error.category, "field": error.path}}) from None
    except ModelGrantValidationError as error:
        raise HTTPException(HTTPStatus.BAD_REQUEST, detail=str(error)) from None


@router.get("/outlets/{model_id}")
async def get_model_outlet_endpoint(
    model_id: int = Path(..., gt=0, lt=2**31),
    current_user: CurrentUser = Depends(require(MODEL_READ_PERMISSION)),
):
    """Return the tenant-owned saved outlet, not a newly composed catalog view."""

    data = await run_blocking("model-outlet-get", get_model_outlet, model_id, current_user.tenant_id)
    if data is None:
        raise HTTPException(HTTPStatus.NOT_FOUND, detail="MODEL_OUTLET_NOT_FOUND")
    return JSONResponse(status_code=HTTPStatus.OK, content={"data": data})


@router.post("/outlets/{model_id}/profile_previews")
async def preview_model_outlet_patch_endpoint(
    request: SDKModelOutletPatchRequest,
    model_id: int = Path(..., gt=0, lt=2**31),
    current_user: CurrentUser = Depends(require(MODEL_READ_PERMISSION)),
):
    """Preview a tenant-owned edit without writing or exposing its credentials."""

    try:
        data = await run_blocking("model-outlet-preview", preview_outlet_patch, model_id, request, current_user.tenant_id)
        return JSONResponse(status_code=HTTPStatus.OK, content={"data": data})
    except LookupError:
        raise HTTPException(HTTPStatus.NOT_FOUND, detail="MODEL_OUTLET_NOT_FOUND") from None
    except ModelOutletConflictError:
        raise HTTPException(HTTPStatus.CONFLICT, detail="MODEL_OUTLET_VERSION_CONFLICT") from None
    except ModelOutletValidationError as error:
        raise HTTPException(HTTPStatus.BAD_REQUEST, detail={"code": "MODEL_OUTLET_INVALID",
            "details": {"category": error.category, "field": error.path}}) from None


@router.patch("/outlets/{model_id}")
async def patch_model_outlet_endpoint(
    request: ModelOutletPatchRequest,
    http_request: Request,
    model_id: int = Path(..., gt=0, lt=2**31),
    current_user: CurrentUser = Depends(require(MODEL_UPDATE_PERMISSION)),
):
    """Apply revision-checked changes using the saved outlet's own rules."""

    try:
        data = await run_blocking("model-outlet-update", update_model_outlet, model_id, request,
                                 current_user.user_id, current_user.tenant_id)
        record_security_event("model_update", request=http_request,
            user_id=current_user.user_id, tenant_id=current_user.tenant_id,
            details={"model_id": model_id, "config_revision": data["config_revision"]})
        return JSONResponse(status_code=HTTPStatus.OK, content={"data": data})
    except LookupError:
        raise HTTPException(HTTPStatus.NOT_FOUND, detail="MODEL_OUTLET_NOT_FOUND") from None
    except ModelOutletConflictError:
        raise HTTPException(HTTPStatus.CONFLICT, detail="MODEL_OUTLET_VERSION_CONFLICT") from None
    except ModelOutletValidationError as error:
        raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY, detail={"code": "MODEL_OUTLET_INVALID",
            "details": {"category": error.category, "field": error.path}}) from None
    except ModelGrantValidationError as error:
        raise HTTPException(HTTPStatus.BAD_REQUEST, detail=str(error)) from None


@router.post("/outlet_validations")
async def validate_model_outlet_endpoint(
    request: ModelOutletValidationRequest,
    http_request: Request,
    current_user: CurrentUser = Depends(require(MODEL_UPDATE_PERMISSION)),
):
    """Check only endpoint/model availability through the common model service."""

    try:
        data = await validate_model_outlet(request, current_user.tenant_id,
            is_disconnected=http_request.is_disconnected, user_id=current_user.user_id)
        return JSONResponse(status_code=HTTPStatus.OK, content={"data": data})
    except LookupError:
        raise HTTPException(HTTPStatus.NOT_FOUND, detail="MODEL_OUTLET_NOT_FOUND") from None
    except ModelOutletConflictError:
        raise HTTPException(HTTPStatus.CONFLICT, detail="MODEL_OUTLET_VERSION_CONFLICT") from None
    except ModelOutletValidationError as error:
        raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY, detail={"code": "MODEL_OUTLET_INVALID",
            "details": {"category": error.category, "field": error.path}}) from None


@router.post("/outlets/{model_id}/migration_reviews")
async def confirm_model_outlet_migration_endpoint(
    request: ModelOutletMigrationReviewRequest,
    http_request: Request,
    model_id: int = Path(..., gt=0, lt=2**31),
    current_user: CurrentUser = Depends(require(MODEL_UPDATE_PERMISSION)),
):
    """Allow tenant administrators to confirm the displayed outlet revision."""

    _require_admin_manage_scope(current_user, current_user.tenant_id)
    try:
        result = await run_blocking("model-migration-review", confirm_outlet_migration,
            model_id, request, current_user.user_id, current_user.tenant_id)
        if result is None:
            raise HTTPException(HTTPStatus.NOT_FOUND, detail="MODEL_OUTLET_NOT_FOUND")
        record_security_event("model_update", request=http_request, user_id=current_user.user_id,
            tenant_id=current_user.tenant_id, details={"model_id": model_id, "migration_review_revision": request.expected_revision})
        return JSONResponse(status_code=HTTPStatus.OK, content={"data": result})
    except ModelOutletConflictError:
        raise HTTPException(HTTPStatus.CONFLICT, detail="MODEL_OUTLET_VERSION_CONFLICT") from None
    except ModelOutletValidationError as error:
        raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY, detail={"code": "MODEL_OUTLET_INVALID",
            "details": {"category": error.category, "field": error.path}}) from None
