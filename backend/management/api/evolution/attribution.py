# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Session-authenticated diagnosis and private report history."""

from fastapi import APIRouter, Query, Response
from fastapi.encoders import jsonable_encoder

from management.api.evolution.tasks import Identity
from management.db.evolution import diagnosis
from management.services.evolution.attribution import Analysis, analyze, authorize_history
from nexent.core.concurrency import run_blocking

router = APIRouter(prefix="/attribution")


@router.post("/analyze")
async def analyze_source(body: Analysis, caller: Identity, response: Response):
    response.headers["Cache-Control"] = "no-store"
    report = await analyze(body, *caller)
    history_id = await run_blocking(
        "save-diagnosis", diagnosis.save, body.model_dump(mode="json"), jsonable_encoder(report), *caller,
        lane="control-io", owner="management",
    )
    return dict(report, history_id=history_id)


@router.get("/history")
def list_history(caller: Identity, response: Response, offset: int = Query(0, ge=0),
                 limit: int = Query(10, ge=1, le=50)):
    response.headers["Cache-Control"] = "no-store"
    return diagnosis.history(*caller, offset, limit)


@router.get("/history/{history_id}")
def get_history(history_id: int, caller: Identity, response: Response):
    response.headers["Cache-Control"] = "no-store"
    snapshot = diagnosis.detail(history_id, *caller)
    authorize_history(snapshot, *caller)
    return snapshot
