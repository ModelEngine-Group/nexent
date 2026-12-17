# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read-only diagnosis with the same session identity as evolution tasks."""

from fastapi import APIRouter, Response

from management.api.evolution.tasks import Identity
from management.services.evolution.attribution import Analysis, analyze

router = APIRouter(prefix="/attribution")


@router.post("/analyze")
async def analyze_source(body: Analysis, caller: Identity, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return await analyze(body, *caller)
