# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Bounded dispatch across knowledge bases while preserving order within each base."""

import asyncio

from contracts.constants.constants import DATA_PROCESS_CONCURRENCY


async def dispatch_knowledge_batch(rows, process, *, stop):
    groups = {}
    for row in rows:
        groups.setdefault(row["knowledge_id"], []).append(row)
    pending = iter(groups.values())

    async def consume():
        completed = 0
        for group in pending:
            for row in group:
                if stop.is_set():
                    return completed
                completed += await process(row)
        return completed

    tasks = [
        asyncio.create_task(consume())
        for _ in range(min(DATA_PROCESS_CONCURRENCY, len(groups)))
    ]
    try:
        return sum(await asyncio.gather(*tasks))
    finally:
        remaining = [task for task in tasks if not task.done()]
        for task in remaining:
            task.cancel()
        if remaining:
            await asyncio.gather(*remaining, return_exceptions=True)
