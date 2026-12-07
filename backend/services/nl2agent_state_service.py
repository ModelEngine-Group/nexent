# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Compatibility imports for shared Creator card state."""

from infrastructure.redis.nl2agent_state import (
    ResourceScope as ResourceScope,
    ResourceState as ResourceState,
    ResourceStateError as ResourceStateError,
    issue_card as issue_card,
    read_resource_state as read_resource_state,
    require_current_card as require_current_card,
    require_current_run as require_current_run,
    update_resource_state as update_resource_state,
)
