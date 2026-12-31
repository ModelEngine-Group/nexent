# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import logging
from http import HTTPStatus

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

from management.api.configuration.resource_denylist import router as resource_denylist_router

from contracts.constants.environment import APP_VERSION, DEPLOYMENT_VERSION, ENABLE_AIDP_KNOWLEDGE, ENABLE_AGENT_WORKBENCH, ENABLE_INVITATION
from contracts.constants.environment import NEXENT_AGENT_CORE
from infrastructure.system_configuration.runtime import get_config_snapshot

logger = logging.getLogger("tenant_config_app")
router = APIRouter(prefix="/tenant_config")


router.include_router(resource_denylist_router)


@router.get("/deployment_version")
def get_deployment_version():
    """
    Get current deployment version (speed or full)
    """
    try:
        hide_home_page = bool(
            get_config_snapshot().get("HIDE_HOME_PAGE")
        )
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={
                "deployment_version": DEPLOYMENT_VERSION,
                "app_version": APP_VERSION,
                "agent_core": NEXENT_AGENT_CORE,
                "enable_aidp_knowledge": ENABLE_AIDP_KNOWLEDGE,
                "enable_agent_workbench": ENABLE_AGENT_WORKBENCH,
                "enable_invitation": ENABLE_INVITATION,
                "hide_home_page": hide_home_page,
                "status": "success",
            },
        )
    except Exception as e:
        logger.error(f"Failed to get deployment version, error: {e}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to get deployment version")
