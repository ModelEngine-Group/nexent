# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Compatibility entry points for shared Agent model preparation."""

from infrastructure.agent_model_catalog import load_agent_model_catalog
from infrastructure.agent_model_config import (
    _build_extra_body as _build_extra_body,
    _is_thinking_enabled as _is_thinking_enabled,
    _resolve_model_reasoning_budget as _resolve_model_reasoning_budget,
    _resolve_model_reasoning_effort as _resolve_model_reasoning_effort,
    _resolve_reasoning_capability as _resolve_reasoning_capability,
    create_model_config_from_record as create_model_config_from_record,
)
from infrastructure.agent_model_config import create_tenant_default_model_config as create_tenant_default_model_config


async def create_model_config_list(tenant_id, *, versions=None):
    return load_agent_model_catalog(tenant_id, versions=versions)
