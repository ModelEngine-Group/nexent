# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Permission catalog endpoint used by the role editor."""

from fastapi import APIRouter, Depends

from contracts.constants.environment import ENABLE_AIDP_KNOWLEDGE
from management.services.permission.identity.session import authenticate
from permissions.catalog import permission_catalog_payload
from permissions.models import CurrentUser


router = APIRouter(prefix="/permission", tags=["permission catalog"])


@router.get("/catalog")
def catalog(user: CurrentUser = Depends(authenticate)):  # noqa: ARG001 - authentication only
    """Return the full permission catalog for all signed-in users."""
    return permission_catalog_payload(aidp_enabled=ENABLE_AIDP_KNOWLEDGE)
