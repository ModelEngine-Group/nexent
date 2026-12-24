# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Shared persistence for validated system configuration snapshots."""

from collections import Counter

from contracts.system.configuration import SandboxAllowlist
from contracts.system.settings_catalog import (
    DEFAULT_CATALOG,
    ConfigurationValidationError,
    ConfigValue,
    SystemConfigurationSnapshot,
)
from infrastructure.system_configuration.models import (
    RESOURCE_DENYLIST_KEY,
    SANDBOX_NETWORK_ALLOWLIST_KEY,
    SystemConfiguration,
)
from sqlalchemy import cast, func, select, text, update
from sqlalchemy.dialects.postgresql import JSONPATH
from sqlalchemy.orm import Session

CONFIGURATION_LOCK_NAME = "nexent_system_configuration"
CONFIGURATION_READER_ROLE = "nexent_configuration_reader"


class SystemConfigurationRepository:
    """Hide ORM rows and transaction details from services and consumers."""

    def load_snapshot(
        self,
        session: Session,
        *,
        read_only: bool = False,
    ) -> SystemConfigurationSnapshot:
        if read_only:
            session.execute(text(f"SET LOCAL ROLE {CONFIGURATION_READER_ROLE}"))
        managed_keys = tuple(DEFAULT_CATALOG.defaults)
        rows = session.scalars(
            select(SystemConfiguration).where(
                SystemConfiguration.delete_flag == "N",
                SystemConfiguration.configuration_key.not_in((RESOURCE_DENYLIST_KEY, SANDBOX_NETWORK_ALLOWLIST_KEY)),
                SystemConfiguration.configuration_key.in_(managed_keys),
            )
        ).all()
        counts = Counter(row.configuration_key for row in rows)
        duplicates = sorted(key for key, count in counts.items() if count > 1)
        if duplicates:
            raise ConfigurationValidationError(
                f"Duplicate active configuration keys: {', '.join(duplicates)}"
            )
        values = {row.configuration_key: row.configuration_value for row in rows}
        return DEFAULT_CATALOG.build_snapshot(values)

    def save_changes(
        self,
        session: Session,
        changes: dict[str, ConfigValue],
        *,
        actor: str,
    ) -> SystemConfigurationSnapshot:
        self.lock_configuration(session)
        current = self.load_snapshot(session)
        snapshot = DEFAULT_CATALOG.validate_changes(current.values, changes)
        for key, value in changes.items():
            if current.get(key) == value:
                continue
            session.execute(
                update(SystemConfiguration)
                .where(
                    SystemConfiguration.configuration_key == key,
                    SystemConfiguration.delete_flag == "N",
                )
                .values(
                    configuration_value=value,
                    updated_by=actor[:100] or "unknown",
                    update_time=func.now(),
                )
            )
        return snapshot

    @staticmethod
    def lock_configuration(session: Session) -> None:
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:lock_name))"),
            {"lock_name": CONFIGURATION_LOCK_NAME},
        )

    @staticmethod
    def sandbox_allowlist_row(session: Session) -> SystemConfiguration | None:
        return session.scalars(select(SystemConfiguration).where(
            SystemConfiguration.configuration_key == SANDBOX_NETWORK_ALLOWLIST_KEY,
            SystemConfiguration.delete_flag == "N",
        )).one_or_none()

    @staticmethod
    def load_sandbox_allowlist_page(session: Session, page: int, page_size: int) -> tuple[SandboxAllowlist, int]:
        """Project one ordered slice, revision and count from the same PostgreSQL snapshot."""
        value = SystemConfiguration.configuration_value
        rules = value["rules"]
        start = (page - 1) * page_size
        path = cast(f"$[{start} to {start + page_size - 1}]", JSONPATH)
        result = session.execute(select(
            value["version"].as_integer(),
            func.jsonb_array_length(rules),
            func.jsonb_path_query_array(rules, path),
        ).where(
            SystemConfiguration.configuration_key == SANDBOX_NETWORK_ALLOWLIST_KEY,
            SystemConfiguration.delete_flag == "N",
        )).one_or_none()
        if result is None:
            return SandboxAllowlist(), 0
        version, total, selected = result
        return SandboxAllowlist(version=version, rules=selected), total

    def load_sandbox_allowlist(self, session: Session, *, read_only: bool = False) -> SandboxAllowlist:
        if read_only:
            session.execute(text(f"SET LOCAL ROLE {CONFIGURATION_READER_ROLE}"))
        row = self.sandbox_allowlist_row(session)
        return SandboxAllowlist.model_validate(row.configuration_value) if row is not None else SandboxAllowlist()

    @staticmethod
    def write_sandbox_allowlist(session: Session, row: SystemConfiguration | None, value: dict, actor: str) -> None:
        actor = actor[:100] or "unknown"
        if row is None:
            session.add(SystemConfiguration(
                configuration_key=SANDBOX_NETWORK_ALLOWLIST_KEY, configuration_value=value,
                created_by=actor, updated_by=actor, delete_flag="N",
            ))
        else:
            row.configuration_value = value
            row.updated_by = actor
            row.update_time = func.now()
