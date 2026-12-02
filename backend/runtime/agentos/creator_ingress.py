# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Execute the authorized creator snapshot within the ingress Runtime."""

import asyncio
import logging
from contextlib import aclosing

from infrastructure.agent_output.agentos_events import iter_sse_frames
from infrastructure.redis.creator_ingress import creator_stream_bus
from runtime.agentos.ephemeral import open_ephemeral_run
from runtime.thread_management import agent_stream_producer_tasks

logger = logging.getLogger(__name__)
_ERROR_FRAME = (
    b'event: agentos_execution_error\ndata: {"type":"error","content":"Creator execution failed."}'
)


async def _run_creator(bus, actor):
    snapshot = await asyncio.wait_for(bus.wait_for_plan(), timeout=180)
    if snapshot is None:
        return
    response = await open_ephemeral_run(None, snapshot, actor, watch_disconnect=False)
    if response.status_code != 200:
        raise RuntimeError("Runtime rejected creator admission")
    async with response.consume(), aclosing(iter_sse_frames(response)) as frames:
        async for frame in frames:
            await bus.publish(frame + b"\n\n")
    await bus.publish(b"")


async def _observe_creator(bridge_id, actor):
    try:
        async with creator_stream_bus(bridge_id, actor) as bus:
            async def wait_for_close():
                loop = asyncio.get_running_loop()
                renew_at = 0.0
                while not await bus.is_closed():
                    if loop.time() >= renew_at:
                        await bus.mark_writer()
                        renew_at = loop.time() + 10.0
                    await asyncio.sleep(0.25)

            producer = asyncio.create_task(_run_creator(bus, actor))
            watcher = asyncio.create_task(wait_for_close())
            try:
                finished, _ = await asyncio.wait({producer, watcher}, return_when=asyncio.FIRST_COMPLETED)
                if producer in finished:
                    producer.result()
                if watcher in finished:
                    watcher.result()
            except Exception:
                logger.exception("Runtime creator execution failed bridge_id=%s", bridge_id)
                if not await bus.is_closed():
                    await bus.publish(_ERROR_FRAME + b"\n\n")
                    await bus.publish(b"")
            finally:
                watcher.cancel()
                if not producer.done():
                    producer.cancel()
                await asyncio.gather(producer, watcher, return_exceptions=True)
    except Exception:
        logger.exception("Creator observer transport unavailable bridge_id=%s", bridge_id)


def start_creator_observation(bridge_id, actor):
    task = asyncio.create_task(_observe_creator(bridge_id, actor), name=f"creator-ingress:{bridge_id}")
    agent_stream_producer_tasks.add(task)
    task.add_done_callback(agent_stream_producer_tasks.discard)
    return task
