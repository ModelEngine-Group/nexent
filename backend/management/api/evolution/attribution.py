# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Session-authenticated diagnosis and private report history."""

from typing import Literal

from fastapi import APIRouter, Query, Response
from fastapi.encoders import jsonable_encoder

from pydantic import AwareDatetime

from management.api.evolution.tasks import Identity
from management.db.evolution import diagnosis
from management.services.evolution import diagnosis_history, diagnosis_jobs
from management.services.evolution.attribution import Analysis, analyze
from nexent.core.concurrency import run_blocking

router = APIRouter(prefix="/attribution")


@router.post("/analyze")
async def analyze_source(body: Analysis, caller: Identity, response: Response, background: bool = False):
    response.headers["Cache-Control"] = "no-store"
    if background:
        response.status_code = 202
        return await run_blocking("submit-diagnosis", diagnosis_jobs.submit, body, *caller,
                                  lane="control-io", owner="management")
    report = await analyze(body, *caller)

    def save():
        request = body.model_dump(mode="json")
        history_id, created = diagnosis.save(request, jsonable_encoder(report), *caller)
        saved = dict(request=request, report=dict(report, history_id=history_id, create_time=created))
        return diagnosis_history.decorate(saved, *caller, progress=False)["report"]

    return await run_blocking("save-diagnosis", save, lane="control-io", owner="management")


@router.get("/history")
def list_history(caller: Identity, response: Response, offset: int = Query(0, ge=0),
                 limit: int = Query(10, ge=1, le=50), since: AwareDatetime | None = None,
                 until: AwareDatetime | None = None, agent: str = Query("", max_length=100),
                 keyword: str = Query("", max_length=200),
                 source: Literal["reply", "execution", "evaluation"] | None = None,
                 result: Literal["running", "findings", "no_findings", "failed", "insufficient_evidence"] | None = None):
    response.headers["Cache-Control"] = "no-store"
    return diagnosis_history.history(*caller, offset, limit, since=since, until=until, agent=agent.strip(),
                                     keyword=keyword.strip(), source=source, result=result)


@router.get("/history/{history_id}")
def get_history(history_id: int, caller: Identity, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return diagnosis_history.detail(history_id, *caller)
