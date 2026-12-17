# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Management bindings for the shared provider ingestion pipeline."""

from infrastructure.memory.ingestion import MemoryIngestionEventService as SharedIngestionService
from infrastructure.rdb import memory_external_ingest_event_log as memory_external_ingest_event_log_db
from infrastructure.rdb import memory_provider_config_param as memory_provider_config_param_db


class MemoryIngestionEventService(SharedIngestionService):
    def __init__(self, config_service, provider_service):
        super().__init__(
            config_service, provider_service,
            lambda config_id: memory_provider_config_param_db.get_params(config_id),
            lambda data: memory_external_ingest_event_log_db.insert_event_log(data),
        )
