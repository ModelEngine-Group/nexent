# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import logging

from infrastructure.evaluation_scoring import (
    ALLOWED_BUILTINS as ALLOWED_BUILTINS,
    _EVALUATOR_FILENAME as _EVALUATOR_FILENAME,
    _EVENT_LABELS as _EVENT_LABELS,
    _SKIP_TYPES as _SKIP_TYPES,
    _TRIMMABLE_TYPES as _TRIMMABLE_TYPES,
)

_QUERY_FORMAT_ERR_MSG = "AI returned invalid format for test queries"

logger = logging.getLogger(__name__)

agent_run_manager = None
