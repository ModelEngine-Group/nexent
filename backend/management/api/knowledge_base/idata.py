# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""
iData App Layer
FastAPI endpoints for iData knowledge space operations.

This module provides API endpoints to interact with iData's API,
including fetching knowledge spaces and transforming responses to a format
compatible with the frontend.
"""

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
import logging
from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.responses import JSONResponse

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from management.services.knowledge_base.providers.idata import (
    fetch_idata_knowledge_spaces_impl,
    fetch_idata_datasets_impl,
)

router = APIRouter(prefix="/idata")
logger = logging.getLogger("idata_app")


@router.get("/knowledge-space")
async def fetch_idata_knowledge_spaces_api(
    idata_api_base: str = Query(..., description="iData API base URL"),
    api_key: str | None = Query(None, description="Legacy iData API key"),
    user_id: str = Query(..., description="iData user ID"),
    provider_api_key: Annotated[str | None, Header(alias="X-Provider-API-Key")] = None,
):
    """
    Fetch knowledge spaces from iData API.

    Returns knowledge spaces in a format with id and name for frontend compatibility.
    """
    api_key = provider_api_key or api_key
    if api_key is None:
        raise HTTPException(status_code=422, detail="iData API key is required")
    try:
        # Normalize URL by removing trailing slash
        idata_api_base = idata_api_base.rstrip("/")
    except Exception as e:
        logger.error(f"Invalid iData configuration: {e}")
        raise AppException(ErrorCode.IDATA_CONFIG_INVALID, f"Invalid URL format: {str(e)}")

    try:
        result = fetch_idata_knowledge_spaces_impl(
            idata_api_base=idata_api_base,
            api_key=api_key,
            user_id=user_id,
        )
        return JSONResponse(status_code=HTTPStatus.OK, content=result)
    except AppException:
        # Re-raise AppException to be handled by global middleware
        raise
    except Exception as e:
        logger.error(f"Failed to fetch iData knowledge spaces: {e}")
        raise AppException(ErrorCode.IDATA_SERVICE_ERROR, f"Failed to fetch iData knowledge spaces: {str(e)}")


@router.get("/datasets")
async def fetch_idata_datasets_api(
    idata_api_base: str = Query(..., description="iData API base URL"),
    api_key: str | None = Query(None, description="Legacy iData API key"),
    user_id: str = Query(..., description="iData user ID"),
    knowledge_space_id: str = Query(..., description="Knowledge space ID"),
    provider_api_key: Annotated[str | None, Header(alias="X-Provider-API-Key")] = None,
):
    """
    Fetch datasets (knowledge bases) from iData API.

    Returns knowledge bases in a format consistent with DataMate for frontend compatibility.
    """
    api_key = provider_api_key or api_key
    if api_key is None:
        raise HTTPException(status_code=422, detail="iData API key is required")
    try:
        # Normalize URL by removing trailing slash
        idata_api_base = idata_api_base.rstrip("/")
    except Exception as e:
        logger.error(f"Invalid iData configuration: {e}")
        raise AppException(ErrorCode.IDATA_CONFIG_INVALID, f"Invalid URL format: {str(e)}")

    try:
        result = fetch_idata_datasets_impl(
            idata_api_base=idata_api_base,
            api_key=api_key,
            user_id=user_id,
            knowledge_space_id=knowledge_space_id,
        )
        return JSONResponse(status_code=HTTPStatus.OK, content=result)
    except AppException:
        # Re-raise AppException to be handled by global middleware
        raise
    except Exception as e:
        logger.error(f"Failed to fetch iData datasets: {e}")
        raise AppException(ErrorCode.IDATA_SERVICE_ERROR, f"Failed to fetch iData datasets: {str(e)}")
