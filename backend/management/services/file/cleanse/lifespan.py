# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Management lifespan owns one separate root; an exited root stays unhealthy."""

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from functools import partial

from contracts.constants import environment
from nexent.storage.errors import InvalidInput

from management.services.file.processing.root_process import CleanseProcess

logger = logging.getLogger(__name__)
create_cleanse_process = partial(CleanseProcess, entry_module="management.services.file.cleanse.root")


class CleanseRootExited(RuntimeError):
    def __init__(self, exit_code):
        self.exit_code = exit_code
        super().__init__(f"Cleansing root exited with status {exit_code}")


async def _watch(process):
    raise CleanseRootExited(await process.wait())


def _finished(task, pid):
    if not task.cancelled():
        error = task.exception()
        logger.warning(
            "cleanse_root_exited phase=watch pid=%s exception_type=%s exit_code=%s",
            pid,
            type(error).__name__,
            getattr(error, "exit_code", "-"),
        )


@asynccontextmanager
async def cleanse_lifespan(app, *, enabled=None, factory=create_cleanse_process):
    enabled = (
        environment.MANAGEMENT_FILE_CLEANSE_ENABLED if enabled is None else enabled
    )
    if type(enabled) is not bool:
        raise InvalidInput()
    if not enabled:
        yield
        return
    process = factory()
    await process.start()
    pid = getattr(getattr(process, "process", None), "pid", None)
    pid = pid if type(pid) is int else None
    logger.info("cleanse_root_ready pid=%s", pid)
    app.state.cleanse_root = process
    task = asyncio.create_task(_watch(process), name="management-file-cleanse-root")
    task.add_done_callback(lambda finished: _finished(finished, pid))
    app.state.required_background_tasks = (
        *getattr(app.state, "required_background_tasks", ()),
        task,
    )
    try:
        yield
    finally:
        task.cancel()
        try:
            with suppress(asyncio.CancelledError, RuntimeError):
                await task
        finally:
            await process.stop()
            app.state.required_background_tasks = tuple(
                item for item in app.state.required_background_tasks if item is not task
            )
            app.state.cleanse_root = None
