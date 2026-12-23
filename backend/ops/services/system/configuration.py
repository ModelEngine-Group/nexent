# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Operations management for database-backed system configuration."""

import json
import logging

import redis
from contracts.system.configuration import SandboxAllowlist, SandboxAllowlistChange, SandboxAllowlistUpdate
from contracts.constants.environment import NEXENT_SANDBOX_NETWORK_MODE, REDIS_URL
from contracts.system.settings_catalog import (
    DEFAULT_CATALOG,
    ConfigValue,
    SystemConfigurationSnapshot,
)
from infrastructure.system_configuration.database import configuration_database
from infrastructure.system_configuration.models import SANDBOX_NETWORK_ALLOWLIST_KEY
from infrastructure.system_configuration.repository import SystemConfigurationRepository
from infrastructure.system_configuration.sandbox_proxy_status import effective_proxy_policy
from infrastructure.system_configuration.runtime import (
    CONFIGURATION_CHANGED,
    CONFIGURATION_CHANNEL,
)
from nexent.core.concurrency import ManagedTaskSpec

logger = logging.getLogger(__name__)
repository = SystemConfigurationRepository()


class SandboxAllowlistConflict(ValueError):
    """The desired policy changed while this administrator edited it."""


class SandboxAllowlistInvalid(ValueError):
    """The requested operation violates a constraint on the current list."""


def _allowlist_status(value: SandboxAllowlist, *, applied: int | None = None, compact: bool = False) -> dict:
    return {
        **({"total": len(value.rules)} if compact else {"rules": [rule.model_dump() for rule in value.rules]}),
        "network_mode": NEXENT_SANDBOX_NETWORK_MODE,
        "desired_version": value.version,
        "applied_version": applied,
        "status": ("applied" if applied is not None else "pending")
        if NEXENT_SANDBOX_NETWORK_MODE == "restricted" else "inactive",
    }


def _read_allowlist_row(row) -> SandboxAllowlist:
    return SandboxAllowlist.model_validate(row.configuration_value) if row is not None else SandboxAllowlist()


def read_sandbox_allowlist(*, page: int | None = None, page_size: int = 10) -> dict:
    with configuration_database.session() as session:
        metadata = {}
        if page is None:
            desired = repository.load_sandbox_allowlist(session)
        else:
            desired, total = repository.load_sandbox_allowlist_page(session, page, page_size)
            metadata = {"page": page, "page_size": page_size, "total": total}
        applied = effective_proxy_policy(session, desired.version) if NEXENT_SANDBOX_NETWORK_MODE == "restricted" else None
        return {**_allowlist_status(desired, applied=applied), **metadata}


def _apply_change(current: SandboxAllowlist, change: SandboxAllowlistChange):
    rules = current.rules.copy()
    if change.action == "clear":
        return []
    if change.index is not None and change.index >= len(rules):
        raise SandboxAllowlistInvalid("ALLOWLIST_INVALID_INDEX")
    rule = change.rule
    if rule is not None and any(
        i != change.index and (other.address, other.port) == (rule.address, rule.port)
        for i, other in enumerate(rules)
    ):
        raise SandboxAllowlistInvalid("ALLOWLIST_DUPLICATE")
    if change.action == "add":
        if len(rules) >= 1000:
            raise SandboxAllowlistInvalid("ALLOWLIST_LIMIT")
        rules.append(rule)
    elif change.action == "delete":
        rules.pop(change.index)
    else:
        rules[change.index] = rule
    return rules


def save_sandbox_allowlist(payload: SandboxAllowlistUpdate | SandboxAllowlistChange, *, actor: str) -> dict:
    with configuration_database.session() as session:
        repository.lock_configuration(session)
        row = repository.sandbox_allowlist_row(session)
        current = _read_allowlist_row(row)
        if payload.expected_version != current.version:
            raise SandboxAllowlistConflict("The sandbox allowlist changed. Reload before saving.")
        compact = isinstance(payload, SandboxAllowlistChange)
        rules = _apply_change(current, payload) if compact else payload.rules
        if rules == current.rules:
            return _allowlist_status(current, compact=compact)
        desired = SandboxAllowlist(version=current.version + 1, rules=rules)
        repository.write_sandbox_allowlist(session, row, desired.model_dump(), actor)
    response = _allowlist_status(desired, compact=compact)
    try:
        publish_configuration_change([SANDBOX_NETWORK_ALLOWLIST_KEY])
        response["notification"] = "published"
    except Exception:  # noqa: BLE001 - persistence is already committed
        response["notification"] = "degraded"
        logger.error("Sandbox allowlist was saved but notification failed, desired_version=%s", desired.version)
    return response


async def run_system_configuration_io(manager, fn, *args, **kwargs):
    """Run every configuration database/Redis operation through the OPS I/O lane."""
    return await manager.run(
        "control-io",
        ManagedTaskSpec(
            task_name="system-configuration-io",
            owner="ops.api.system_configurations",
        ),
        fn,
        *args,
        **kwargs,
    )


def _catalog_items(snapshot: SystemConfigurationSnapshot, keys=None) -> list[dict]:
    selected = set(keys) if keys is not None else None
    return [
        {
            "key": item.key,
            "value": snapshot.get(item.key),
            "default_value": item.default,
            "kind": item.kind,
            "group": item.group,
            "label_key": item.label_key,
            "description_key": item.description_key,
            "unit_key": item.unit_key,
            "effect_key": item.effect_key,
            "minimum": item.minimum,
            "maximum": item.maximum,
            "recommendation_available": item.recommendation_rule is not None,
        }
        for item in DEFAULT_CATALOG.definitions
        if selected is None or item.key in selected
    ]


def list_system_configurations() -> list[dict]:
    with configuration_database.session() as session:
        snapshot = repository.load_snapshot(session)
    return _catalog_items(snapshot)


def save_system_configurations(changes: dict[str, ConfigValue], *, actor: str) -> dict:
    with configuration_database.session() as session:
        snapshot = repository.save_changes(session, changes, actor=actor)
    notification = "published"
    try:
        publish_configuration_change(sorted(changes))
    except Exception:  # noqa: BLE001 - commit and notification are independent
        notification = "degraded"
        logger.error("System configuration was saved but Redis notification failed")
    return {
        "items": _catalog_items(snapshot, changes.keys()),
        "notification": notification,
    }


def publish_configuration_change(changed_keys: list[str]) -> None:
    client = redis.Redis.from_url(
        REDIS_URL,
        decode_responses=True,
        socket_connect_timeout=2,
        socket_timeout=2,
    )
    try:
        client.publish(
            CONFIGURATION_CHANNEL,
            json.dumps({"event": CONFIGURATION_CHANGED, "changed_keys": changed_keys}),
        )
    finally:
        client.close()
