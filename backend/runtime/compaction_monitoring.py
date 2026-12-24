# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Runtime worker for reliable delivery of confirmed chat compaction."""

import logging
from contextlib import asynccontextmanager
from zoneinfo import ZoneInfo

from contracts.constants.environment import OPS_MONITORING_ENABLED, OPS_MONITORING_TIMEZONE
from web.server.monitoring.producer import start_worker
from infrastructure.rdb.monitoring_store import BatchStore, monitoring_engine
from infrastructure.rdb.compaction_outbox import dispatch_compaction


logger = logging.getLogger(__name__)


@asynccontextmanager
async def compaction_outbox_lifespan():
    if not OPS_MONITORING_ENABLED:
        yield
        return
    engine = monitoring_engine()
    manager = None
    try:
        store = BatchStore(engine)
        zone = ZoneInfo(OPS_MONITORING_TIMEZONE)

        def run(cancelled):
            while not cancelled.wait(1):
                try:
                    for _ in range(32):
                        if cancelled.is_set() or not dispatch_compaction(store, zone):
                            break
                except Exception as error:
                    logger.warning("Compaction outbox handoff failed error=%s", type(error).__name__)

        manager = start_worker("monitoring-compaction-outbox", run)
        yield
    finally:
        if manager is not None:
            await manager.shutdown(timeout=8)
        engine.dispose()
