# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Bounded dispatch across independent groups while preserving order within each group."""

import asyncio


async def dispatch_grouped(rows, process, *, key, concurrency: int, stop):
    if concurrency < 1:
        raise ValueError("concurrency must be positive")
    groups = {}
    for row in rows:
        groups.setdefault(key(row), []).append(row)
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
        for _ in range(min(concurrency, len(groups)))
    ]
    try:
        return sum(await asyncio.gather(*tasks))
    finally:
        remaining = [task for task in tasks if not task.done()]
        for task in remaining:
            task.cancel()
        if remaining:
            await asyncio.gather(*remaining, return_exceptions=True)
