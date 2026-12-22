# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Revision and selection rules for tenant model records."""

from datetime import datetime, timezone
from typing import Any

from contracts.errors.exceptions import RunModelControlsError


def normalize_model_revision(value: datetime | str | None) -> str:
    """Compare catalog timestamps independent of the query's serialization format."""
    if isinstance(value, str) and ("T" in value or " " in value):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return value
    if isinstance(value, datetime):
        timestamp = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
        return timestamp.isoformat().replace("+00:00", "Z")
    return value or "legacy"


def model_record_revision(record: dict) -> str:
    return normalize_model_revision(record.get("update_time") or record.get("create_time"))


def validate_selected_record(record: dict | None) -> dict[str, Any]:
    """Apply identical preflight policy to records resolved by existing callers."""
    if not record or record.get("delete_flag") == "Y":
        raise RunModelControlsError("model_not_available")
    if record.get("model_type", "llm") not in {"llm", "chat"}:
        raise RunModelControlsError("model_type_invalid")
    return record
