# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import SQLAlchemyError

from agentos.protocol import AgentMemoryStored
from infrastructure.agentos_identity import ServicePrincipal
from runtime.agentos.memory import delivery as memory_delivery

_ACTOR = ServicePrincipal("actor", "tenant")
_NOTICE = AgentMemoryStored(memory_id=19, agent_id=7, agent_version_no=2, conversation_id=42)


@pytest.mark.asyncio
@pytest.mark.parametrize("authorized", [False, True])
async def test_provider_delivery_uses_only_the_scoped_memory_record(mocker, authorized):
    read = mocker.patch.object(
        memory_delivery, "run_blocking", return_value={"layer": "agent", "content": "committed"} if authorized else None,
    )
    send = AsyncMock()
    service = mocker.patch.object(memory_delivery, "ingestion_service", return_value=SimpleNamespace(send_ingest_all_enabled=send))

    await memory_delivery.notify_memory_stored(_NOTICE, _ACTOR)

    read.assert_awaited_once_with(
        "agentos-read-stored-memory", memory_delivery.read_owned_stored_memory,
        "tenant", "actor", 7, 42, 19, agent_version_no=2, lane="control-io", owner="runtime",
    )
    if not authorized:
        service.assert_not_called()
        return
    send.assert_awaited_once()
    payload = send.await_args.kwargs
    assert (payload["tenant_id"], payload["user_id"], payload["conversation_id"]) == ("tenant", "actor", "42")
    assert (payload["agent_id"], payload["event_id"], payload["event_type"]) == ("7", "19", "memory_stored")
    assert payload["units"][0].unit_content == "committed"


@pytest.mark.asyncio
async def test_provider_delivery_failure_keeps_the_primary_write_successful(mocker, caplog):
    mocker.patch.object(memory_delivery, "run_blocking", side_effect=SQLAlchemyError("sensitive connection detail"))
    service = mocker.patch.object(memory_delivery, "ingestion_service")

    await memory_delivery.notify_memory_stored(_NOTICE, _ACTOR)

    service.assert_not_called()
    assert "External Memory delivery failed memory_id=19 error=SQLAlchemyError" in caplog.text
    assert "sensitive connection detail" not in caplog.text
