# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Make the Docker log-stream cancellation branch independent of scheduling."""

import asyncio
from contextlib import aclosing
from threading import Event
from unittest.mock import MagicMock

from management.services.mcp import containers
from nexent.core.concurrency import LanePolicy, ThreadManager


async def test_closed_mcp_log_consumer_stops_before_forwarding_late_chunk(mocker):
    manager = ThreadManager("mcp-log-test", {
        "control-io": LanePolicy("control-io", 1, 0),
        "background-service": LanePolicy("background-service", 1, 0),
    })
    mocker.patch.object(containers, "IS_DEPLOYED_BY_KUBERNETES", False)
    client = mocker.patch.object(containers, "create_container_client_from_config").return_value
    docker = client.client.containers.get.return_value
    closed = Event()
    late_chunk_ready = Event()
    advanced_after_cancel = Event()

    def chunks():
        yield b"First log\n"
        if closed.wait(timeout=5):
            late_chunk_ready.set()
            yield b"Late log\n"
            advanced_after_cancel.set()

    stream = MagicMock()
    stream.__iter__.side_effect = chunks
    stream.close.side_effect = closed.set
    docker.logs.side_effect = [b"", stream]

    try:
        service = containers.MCPContainerManager(thread_manager=manager)
        async with aclosing(service.stream_container_logs("container-123")) as logs:
            assert await asyncio.wait_for(anext(logs), timeout=5) == "First log"
        stream.close.assert_called_once_with()
        assert late_chunk_ready.is_set()
        assert not advanced_after_cancel.is_set()
    finally:
        closed.set()
        await manager.shutdown(timeout=5)
