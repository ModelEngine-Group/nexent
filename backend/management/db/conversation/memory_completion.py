# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Compatibility imports for the original completion queue."""

from infrastructure.rdb.conversation_memory_completion import (
    MemoryCompletion as MemoryCompletion,
    MemoryJob as MemoryJob,
    MemorySource as MemorySource,
    checkpoint as checkpoint,
    claim as claim,
    enqueue as enqueue,
    read_omitted_memory_query as read_omitted_memory_query,
    read_source as read_source,
    settle as settle,
)
