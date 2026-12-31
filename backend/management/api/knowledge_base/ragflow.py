# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""
RAGFlow App Layer
FastAPI endpoints for RAGFlow knowledge base operations.
"""

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
import logging
from http import HTTPStatus
from typing import Annotated, Optional

from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.responses import JSONResponse

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from management.services.knowledge_base.providers.ragflow import fetch_ragflow_datasets_impl

router = APIRouter(prefix="/ragflow")
logger = logging.getLogger("ragflow_app")


@router.get("/datasets")
async def fetch_ragflow_datasets_api(
    ragflow_api_base: Annotated[str, Query(description="RAGFlow API base URL")],
    api_key: Annotated[Optional[str], Query(description="Legacy RAGFlow API key")] = None,
    authorization: Annotated[Optional[str], Header()] = None,
    provider_api_key: Annotated[Optional[str], Header(alias="X-Provider-API-Key")] = None,
):
    """
    Fetch datasets (knowledge bases) from RAGFlow API.
    """
    api_key = provider_api_key or api_key
    if api_key is None:
        raise HTTPException(status_code=422, detail="RAGFlow API key is required")
    ragflow_api_base = ragflow_api_base.rstrip("/")

    try:
        result = fetch_ragflow_datasets_impl(
            ragflow_api_base=ragflow_api_base,
            api_key=api_key,
        )
        return JSONResponse(status_code=HTTPStatus.OK, content=result)
    except AppException:
        raise
    except Exception as e:
        logger.exception("Failed to fetch RAGFlow datasets")
        raise AppException(ErrorCode.RAGFLOW_SERVICE_ERROR, f"Failed to fetch RAGFlow datasets: {str(e)}")
