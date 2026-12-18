# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve persisted tenant policy and Agent policy layers for local run preparation."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from nexent.core.models.capacity_budget import CapacityReservePolicy


CONTEXT_COMPACTION_TRIGGER_RATIO_KEY = "context.compaction_trigger_ratio"
LEGACY_CONTEXT_SOFT_LIMIT_RATIO_KEY = "context.soft_limit_ratio"
CONTEXT_POLICY_KEY = "context.policy"


_RESERVE_FIELDS = {
    "context.remaining_window_ratio": "remaining_window_ratio",
    "context.remaining_window_max_tokens": "remaining_window_max_tokens",
    "context.maintenance_target_multiplier": "maintenance_target_multiplier",
}

CONTEXT_POLICY_KEYS = (
    CONTEXT_POLICY_KEY, *_RESERVE_FIELDS, CONTEXT_COMPACTION_TRIGGER_RATIO_KEY, LEGACY_CONTEXT_SOFT_LIMIT_RATIO_KEY,
)


def decode_capacity_reserve_policy(tenant_config: Mapping) -> CapacityReservePolicy:
    """Validate current reserve policy and use the legacy trigger key when needed."""
    from nexent.core.models.capacity_budget import CapacityReservePolicy, InvalidReservePolicy
    from pydantic import ValidationError

    policy_values = {}
    for key, field in _RESERVE_FIELDS.items():
        value = tenant_config.get(key)
        if value not in (None, ""):
            policy_values[field] = value
    try:
        base_policy = CapacityReservePolicy(**policy_values)
    except (TypeError, ValueError, ValidationError) as exc:
        raise InvalidReservePolicy("Invalid remaining-context maintenance policy") from exc
    if "remaining_window_ratio" in policy_values:
        return base_policy
    raw_ratio = tenant_config.get(CONTEXT_COMPACTION_TRIGGER_RATIO_KEY)
    ratio_source = "tenant_config"
    if raw_ratio in (None, ""):
        raw_ratio = tenant_config.get(LEGACY_CONTEXT_SOFT_LIMIT_RATIO_KEY)
        if raw_ratio not in (None, ""):
            ratio_source = "legacy_payload"
    if raw_ratio in (None, ""):
        return base_policy

    try:
        ratio = float(str(raw_ratio).strip())
        return CapacityReservePolicy(
            **policy_values,
            compaction_trigger_ratio=ratio,
            compaction_trigger_ratio_source=ratio_source,
        )
    except (TypeError, ValueError, ValidationError) as exc:
        raise InvalidReservePolicy(
            f"{CONTEXT_COMPACTION_TRIGGER_RATIO_KEY} must be a decimal in (0, 1], "
            f"got {raw_ratio!r}"
        ) from exc


def decode_context_policy(tenant_config: Mapping) -> dict[str, Any] | None:
    """Read the optional context policy from its persisted JSON value."""
    raw_policy = tenant_config.get(CONTEXT_POLICY_KEY)
    if raw_policy in (None, ""):
        return None
    if isinstance(raw_policy, dict):
        return raw_policy
    try:
        parsed = json.loads(raw_policy)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{CONTEXT_POLICY_KEY} must be a JSON object") from exc
    if not isinstance(parsed, dict):
        raise ValueError(f"{CONTEXT_POLICY_KEY} must be a JSON object")
    return parsed


def _read_policy_values(tenant_id: str, keys: tuple[str, ...]) -> dict[str, str]:
    if not tenant_id:
        return {}
    from sqlalchemy import select

    from infrastructure.rdb.client import get_db_session
    from infrastructure.rdb.tenant_config_record import TenantConfig

    with get_db_session() as session:
        rows = session.execute(select(TenantConfig.config_key, TenantConfig.config_value).where(
            TenantConfig.tenant_id == tenant_id,
            TenantConfig.config_key.in_(keys),
            TenantConfig.delete_flag == "N",
        )).all()
        return dict(rows)


def read_tenant_context_policy(tenant_id: str) -> dict[str, Any] | None:
    return decode_context_policy(_read_policy_values(tenant_id, (CONTEXT_POLICY_KEY,)))


def read_tenant_capacity_reserve_policy(tenant_id: str) -> CapacityReservePolicy:
    return decode_capacity_reserve_policy(_read_policy_values(
        tenant_id, (*_RESERVE_FIELDS, CONTEXT_COMPACTION_TRIGGER_RATIO_KEY, LEGACY_CONTEXT_SOFT_LIMIT_RATIO_KEY),
    ))


def build_agent_context_policy(enable_context_manager, tenant_policy=None, agent_policy=None, request_policy=None):
    """Apply the saved CM switch at Agent precedence, retaining explicit request overrides."""
    from nexent.core.agents.context import PolicyLayers

    mode = "adaptive_compact" if enable_context_manager else "passthrough"
    return PolicyLayers.model_validate({
        "platform": {"processing_mode": mode}, "tenant": tenant_policy,
        "agent": {**(agent_policy or {}), "processing_mode": mode}, "request": request_policy,
    })
