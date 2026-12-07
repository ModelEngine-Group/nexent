# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Management imports for shared Agent output presentation."""

from infrastructure.agent_output.nexent_output import (
    NexentOutputAdapter as NexentOutputAdapter,
    NexentSSEAdapter as NexentSSEAdapter,
    adapt_nexent_stream as adapt_nexent_stream,
    logger as logger,
    normalize_nexent_history as normalize_nexent_history,
)
