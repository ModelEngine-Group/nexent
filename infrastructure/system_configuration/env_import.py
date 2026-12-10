# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""One-time upgrade import of managed values that the environment already changed."""

import logging
import os
from collections.abc import Iterable

from infrastructure.system_configuration.catalog import (
    DEFAULT_CATALOG,
    ConfigurationValidationError,
    ConfigValue,
)
from infrastructure.system_configuration.models import (
    RESOURCE_DENYLIST_KEY,
    SystemConfiguration,
)
from infrastructure.system_configuration.repository import CONFIGURATION_LOCK_NAME
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

MIGRATED = "Y"
UNMIGRATED = "N"
SEED_ACTOR = "system"


def _parse_environment_value(key: str, raw_value: str) -> ConfigValue:
    """Parse one environment value with the kind and range declared by the catalog."""
    kind = DEFAULT_CATALOG.definition(key).kind
    if kind == "boolean":
        # Mirror the historical environment read: only 'true' enables the flag,
        # every other spelling already meant false before the upgrade.
        return raw_value.lower() == "true"
    try:
        parsed = int(raw_value) if kind == "integer" else float(raw_value)
    except ValueError as error:
        raise ConfigurationValidationError(
            f"{key} must be a positive integer"
            if kind == "integer"
            else f"{key} must be a finite positive number"
        ) from error
    return DEFAULT_CATALOG.validate_value(key, parsed)


def collect_environment_changes(keys: Iterable[str]) -> dict[str, ConfigValue]:
    """Read the explicitly set values of the keys that are in scope.

    Only in-scope keys may be read, so a migrated key or a key this table does
    not hold can never be judged against a stale environment value. An invalid
    value skips its own key and never holds back the rest of the batch.
    """
    changes = {}
    for key in keys:
        raw_value = os.environ.get(key)
        if raw_value is None or not raw_value.strip():
            continue
        try:
            changes[key] = _parse_environment_value(key, raw_value)
        except ConfigurationValidationError as error:
            logger.warning(
                "Skipping the environment import of %s: %s; the stored value stays "
                "in effect and this key is now owned by the system configuration page",
                key,
                error,
            )
    return changes


def import_environment_values(session: Session) -> dict[str, ConfigValue]:
    """Evaluate each unmigrated managed key once and mark it migrated.

    A stored value is replaced only while it still equals the catalog default.
    Keys already migrated, keys unset in the environment, keys already changed
    in the page and keys whose environment value is invalid keep their stored
    value and are only marked migrated. Returns the values this run wrote.
    """
    # Share the writer lock with save_changes so racing starts cannot both
    # read an unmigrated key and write it twice.
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:lock_name))"),
        {"lock_name": CONFIGURATION_LOCK_NAME},
    )
    stored = session.scalars(
        select(SystemConfiguration).where(
            SystemConfiguration.delete_flag == "N",
            SystemConfiguration.configuration_key != RESOURCE_DENYLIST_KEY,
            SystemConfiguration.env_import_migrated == UNMIGRATED,
        )
    ).all()
    # Only the intersection with the catalog is in scope. A key this image does
    # not manage belongs to another change and must neither fail nor be marked.
    stored = [
        row for row in stored if row.configuration_key in DEFAULT_CATALOG.defaults
    ]
    if not stored:
        return {}

    current = {row.configuration_key: row.configuration_value for row in stored}
    # Only a row the page never saved may be overwritten. The SQL seed writes
    # 'system' and leaves both timestamps equal; any page save bumps update_time,
    # even when the operator id happens to be 'system' or the value is restored.
    candidates = [
        row.configuration_key
        for row in stored
        if (row.updated_by or SEED_ACTOR) == SEED_ACTOR
        and row.update_time == row.create_time
        and row.configuration_value == DEFAULT_CATALOG.defaults[row.configuration_key]
    ]
    changes = collect_environment_changes(candidates)
    DEFAULT_CATALOG.build_snapshot({**DEFAULT_CATALOG.defaults, **current, **changes})

    for row in stored:
        values = {"env_import_migrated": MIGRATED}
        if row.configuration_key in changes:
            values["configuration_value"] = changes[row.configuration_key]
            values["updated_by"] = SEED_ACTOR
            values["update_time"] = func.now()
        session.execute(
            update(SystemConfiguration)
            .where(SystemConfiguration.configuration_id == row.configuration_id)
            .values(**values)
        )

    if changes:
        logger.info("Imported %d system configuration values from the environment", len(changes))
    return changes
