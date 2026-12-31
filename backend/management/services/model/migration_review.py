# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""One-time automatic review of unchanged legacy LLM snapshots."""

import asyncio
import logging

import httpx

from contracts.constants.constants import SYSTEM_USER_ID
from agentos.errors import RuntimeServiceUnavailableError
from contracts.model.requests import ModelOutletValidationRequest
from infrastructure.rdb import outlets
from management.services.model.profiles import get_model_profile_catalog, validate_model_outlet
from nexent.core.concurrency import run_blocking
from nexent.core.model_service.compatibility.legacy_outlet import MIGRATION_VERSION
from nexent.core.model_service.profiles.configuration import _select_profile
from nexent.core.model_service.profiles.configuration_inputs import ModelProfilePreviewRequest
from nexent.core.model_service.registry import model_service_references

logger = logging.getLogger(__name__)


def migration_candidates(profile):
    """Check current catalog uniqueness without recomposing the saved snapshot."""
    request = ModelProfilePreviewRequest(
        request_model_id=profile.identity.request_model_id,
        provider_info={"base_url": profile.connection.base_url, "provider_id": profile.identity.provider_id},
    )
    catalog = get_model_profile_catalog()
    return _select_profile(catalog, request, "model")[1], _select_profile(catalog, request, "provider")[1]


def review_method(profile):
    migration = profile.provenance.provider_metadata.get("migration")
    if (profile.identity.model_type != "llm" or not isinstance(migration, dict)
            or migration.get("origin") != "legacy_model_record"
            or migration.get("version") != MIGRATION_VERSION or migration.get("reviewed_revision") is not None
            or migration.get("migrated_revision", 1) != profile.config_revision
            or migration.get("defaulted_fields") != [] or migration.get("unbound_legacy_parameters") != []
            or not profile.model_profile_key):
        return None
    models, providers = migration_candidates(profile)
    if models != [profile.model_profile_key]:
        return None
    if (profile.provider_key and providers == [profile.provider_key]
            and migration.get("unmatched_atoms") == []):
        return "catalog"
    if (not providers and profile.provider_key is None and migration.get("unmatched_atoms") == ["provider"]
            and profile.identity.provider_id.casefold() in {"custom", "openai-api-compatible"}):
        return "gateway_probe"
    return None


async def _verify_gateway(model_id, tenant_id, revision):
    request = ModelOutletValidationRequest(outlet_id=model_id, expected_revision=revision)
    # Management and Runtime can start in either order. Retry only pre-connection failures.
    async with asyncio.timeout(90):
        while True:
            try:
                result = await validate_model_outlet(request, tenant_id, persist_status=False, user_id=SYSTEM_USER_ID)
                return (result["ok"] is True and result.get("error") is None
                        and result["model_id"] == model_id and result["config_revision"] == revision)
            except RuntimeServiceUnavailableError as error:
                if not isinstance(error.__cause__, httpx.ConnectError):
                    raise
                await asyncio.sleep(3)


async def review_migration(model_id, tenant_id, revision):
    """Release database locks before any inference and reject stale completion."""
    profile = await run_blocking("migration-review-load", outlets.get_resolved_model_record,
                                 model_id, tenant_id, registered_references=model_service_references())
    if (profile is None or profile.config_revision != revision or profile.outlet_id != model_id
            or profile.identity.tenant_id != tenant_id):
        return
    method = await run_blocking("migration-review-match", review_method, profile)
    if not method:
        return
    claim = await run_blocking("migration-review-claim", outlets.claim_migration_review,
                               model_id, tenant_id, revision, method)
    if not claim:
        return
    passed = method == "catalog"
    if method == "gateway_probe":
        try:
            passed = await _verify_gateway(model_id, tenant_id, revision)
        except Exception as exc:
            logger.warning("Migration probe failed for model %s (%s)", model_id, type(exc).__name__)
    await run_blocking("migration-review-finish", outlets.finish_migration_review,
                       model_id, tenant_id, revision, claim, passed=passed)


async def review_pending_migrations():
    """Run independently of readiness. One bad snapshot must not suppress subsequent checks."""
    try:
        pending = await run_blocking("migration-review-list", outlets.pending_migration_reviews)
    except Exception as exc:
        logger.warning("Cannot list migrated models for review (%s)", type(exc).__name__)
        return
    for model_id, tenant_id, revision in pending:
        try:
            await review_migration(model_id, tenant_id, revision)
        except Exception as exc:
            logger.warning("Migration review skipped for model %s (%s)", model_id, type(exc).__name__)
