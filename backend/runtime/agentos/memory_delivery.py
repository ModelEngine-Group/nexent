# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Deliver authorized Memory events to the configured external providers."""

import logging
from functools import cache

from contracts.agentos import AgentMemoryStored
from contracts.constants.environment import MEMORY_PROVIDER_PLUGINS_DIR
from nexent.core.concurrency import run_blocking
from nexent.memory.models import MemoryIngestUnit

from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.memory.ingestion import MemoryIngestionEventService
from infrastructure.memory.plugins import PluginLoader
from infrastructure.memory.provider import MemoryExternalProviderService
from infrastructure.rdb.memory_external_ingest_event_log import insert_event_log
from infrastructure.rdb.memory_provider_config import (
    disable_provider_config,
    get_provider_config,
    list_provider_configs,
)
from infrastructure.rdb.memory_provider_config_param import get_params
from infrastructure.rdb.memory_store import read_owned_stored_memory

logger = logging.getLogger(__name__)


class _IngestSettings:
    get_provider = staticmethod(get_provider_config)

    @staticmethod
    def get_enabled_providers(tenant_id):
        return list_provider_configs(tenant_id, enabled_only=True)


@cache
def external_memory_provider():
    loader = PluginLoader(MEMORY_PROVIDER_PLUGINS_DIR, include_builtin_plugins=True)
    loader.load_all()
    settings = _IngestSettings()
    return MemoryExternalProviderService(loader, settings, disable_provider_config)


@cache
def ingestion_service():
    return MemoryIngestionEventService(_IngestSettings(), external_memory_provider(), get_params, insert_event_log)


async def notify_memory_stored(notice: AgentMemoryStored, actor: ServicePrincipal) -> None:
    """Dispatch after the primary Memory write without making provider availability a write condition."""
    try:
        record = await run_blocking(
            "agentos-read-stored-memory", read_owned_stored_memory,
            actor.tenant_id, actor.user_id, notice.agent_id, notice.conversation_id, notice.memory_id,
            agent_version_no=notice.agent_version_no, lane="control-io", owner="runtime",
        )
        if record is None:
            return
        event_id = str(notice.memory_id)
        await ingestion_service().send_ingest_all_enabled(
            tenant_id=actor.tenant_id, user_id=actor.user_id, agent_id=str(notice.agent_id),
            conversation_id=str(notice.conversation_id), event_type="memory_stored", event_id=event_id,
            units=[MemoryIngestUnit(
                event_id=event_id, event_type="memory_stored", unit_type=record["layer"], unit_content=record["content"],
            )],
        )
    except Exception as exc:
        logger.warning("External Memory delivery failed memory_id=%s error=%s", notice.memory_id, type(exc).__name__)
