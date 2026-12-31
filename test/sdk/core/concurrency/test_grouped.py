# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import asyncio

import pytest

from nexent.core.concurrency.grouped import dispatch_grouped


@pytest.mark.asyncio
async def test_groups_overlap_but_each_key_runs_in_order():
    started = []
    ready = asyncio.Event()

    async def process(row):
        started.append(row)
        if row == "a1":
            await asyncio.wait_for(ready.wait(), timeout=2)
        if row == "b1":
            ready.set()
        return 1

    count = await dispatch_grouped(
        ["a1", "a2", "b1"], process, key=lambda row: row[0], concurrency=2, stop=asyncio.Event()
    )
    assert started == ["a1", "b1", "a2"]
    assert count == 3


@pytest.mark.asyncio
async def test_worker_failure_joins_cancelled_siblings():
    stopped = asyncio.Event()

    async def process(row):
        if row == 2:
            raise ValueError("failed")
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    with pytest.raises(ValueError, match="failed"):
        await dispatch_grouped([1, 2], process, key=int, concurrency=2, stop=asyncio.Event())
    assert stopped.is_set()


@pytest.mark.asyncio
async def test_stop_skips_remaining_rows():
    stop = asyncio.Event()

    async def process(row):
        stop.set()
        return 1

    assert await dispatch_grouped([1, 1, 2], process, key=int, concurrency=1, stop=stop) == 1
    with pytest.raises(ValueError, match="concurrency"):
        await dispatch_grouped([], process, key=int, concurrency=0, stop=stop)
