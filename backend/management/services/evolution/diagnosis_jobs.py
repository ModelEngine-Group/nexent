# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Run manual diagnosis independently of the submitting HTTP request."""

import asyncio
import logging

from fastapi.encoders import jsonable_encoder

from management.db.evolution import diagnosis
from management.services.evolution import attribution
from management.thread_management import config_thread_manager
from nexent.core.concurrency import ManagedTaskSpec, run_blocking

logger = logging.getLogger(__name__)


def submit(body, user, tenant):
    request = body.model_dump(mode="json")
    items = [
        dict(source=source.model_dump(mode="json"), source_type=attribution.source_type(source),
             method="jiuwen_rsi" if isinstance(source, attribution.Evaluation) else "trace_agent",
             status="running", findings=[], missing=[], segments=[])
        for source in body.sources
    ]
    report = dict(attribution._report(items), job_status="queued", processed=0)
    attribution.authorize_history(dict(request=request, report=report), user, tenant, submitting=True)
    history_id, created = diagnosis.save(request, report, user, tenant)

    def finished(future):
        if future.cancelled() or future.exception() is not None:
            logger.warning("Background diagnosis %s did not complete", history_id)
            diagnosis.advance(history_id, user, tenant)

    try:
        execution = config_thread_manager.submit(
            "evaluation", ManagedTaskSpec(task_name="diagnosis", owner="config", run_id=f"diagnosis-{history_id}"),
            _run, history_id, body, user, tenant,
        )
        execution.future.add_done_callback(finished)
    except Exception as exc:
        logger.warning("Diagnosis %s could not be scheduled (%s)", history_id, type(exc).__name__)
        diagnosis.advance(history_id, user, tenant)
        return diagnosis.detail(history_id, user, tenant)["report"]
    return dict(report, history_id=history_id, create_time=created)


def _run(history_id, body, user, tenant):
    if not diagnosis.advance(history_id, user, tenant, processed=0):
        return

    async def checkpoint(count):
        active = await run_blocking(
            "diagnosis-progress", diagnosis.advance, history_id, user, tenant,
            processed=count, lane="control-io", owner="management",
        )
        if not active:
            raise RuntimeError("Diagnosis is no longer active")

    report = asyncio.run(attribution.analyze(body, user, tenant, progress=checkpoint))
    diagnosis.advance(history_id, user, tenant, report=jsonable_encoder(report))
