# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Build the AIDP FusionSearch ``metadata_condition`` from the conversation filter.

The advanced filter combines file names and authorized ontology fields in one list of
conditions. AIDP applies ``metadata_condition`` before recall, so an invalid
stored filter must fail loudly instead of silently searching everything.
"""

from __future__ import annotations

import math
import re
from datetime import date
from typing import Any, Dict, Optional


FILE_NAME_METADATA_FIELD = "original_file_name"

FILTER_VALUE_MAX_LENGTH = 256
FILTER_CONDITIONS_MAX = 20

STRING_OPERATORS = {
    "contains": "contains", "not_contains": "not contains", "is": "is", "is_not": "is not",
    "starts_with": "start with", "ends_with": "end with", "in": "in", "not_in": "not in",
}
FIELD_OPERATORS = {
    "string": STRING_OPERATORS,
    "number": {op: op for op in ("=", "!=", ">", "<", ">=", "<=")},
    "date": {"before": "before", "after": "after"},
}
EMPTY_OPERATORS = {"empty": "empty", "not_empty": "not empty"}


def _text(value: Any) -> str:
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= FILTER_VALUE_MAX_LENGTH:
        raise ValueError("Expected a 1-256 character value")
    return value.strip()


def _normalize_condition(item: Any) -> Dict[str, Any]:
    if not isinstance(item, dict) or item.keys() - {"field_name", "field_type", "operator", "value"}:
        raise ValueError("Expected a flat metadata condition")
    kind = item.get("field_type", "string")
    condition = {}
    if "field_name" in item or "field_type" in item:
        name = item.get("field_name")
        if (not isinstance(name, str) or not name.strip() or name != name.strip() or len(name) > 63
                or name in {FILE_NAME_METADATA_FIELD, "uploader", "source", "upload_time", "last_update_time"}
                or item.get("field_type") not in ("string", "number", "date")):
            raise ValueError("Invalid ontology field")
        condition["field_name"] = name

    op = item.get("operator")
    raw = item.get("value")
    if not isinstance(op, str):
        raise ValueError("Expected a comparison operator")
    if op in EMPTY_OPERATORS:
        if raw is not None:
            raise ValueError("Empty checks do not take a value")
        return {**condition, "operator": EMPTY_OPERATORS[op]}
    if op not in FIELD_OPERATORS[kind]:
        raise ValueError("Unsupported operator for metadata field type")
    condition["operator"] = FIELD_OPERATORS[kind][op]
    if op in ("in", "not_in"):
        if not isinstance(raw, list) or not raw:
            raise ValueError("Expected a non-empty list of strings")
        return {**condition, "value": [_text(v) for v in raw]}
    text = _text(raw)
    if kind == "number":
        decimal = r"-?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
        if not re.fullmatch(decimal, text) or not math.isfinite(float(text)):
            raise ValueError("Expected a finite number")
        return {**condition, "value": int(text) if re.fullmatch(r"-?[0-9]+", text) else float(text)}
    if kind == "date" and date.fromisoformat(text).isoformat() != text:
        raise ValueError("Expected YYYY-MM-DD")
    return {**condition, "value": text}


def normalize_metadata_filter(value: Any) -> Dict[str, Any]:
    """Validate and normalize the stored ``{enabled, match, conditions}`` filter.

    Disabled or absent filters become ``{"enabled": False}``. An enabled filter
    must be a dict with a valid match policy and 1-20 usable conditions; invalid
    stored state raises ``ValueError`` instead of degrading to an unfiltered run.
    """
    if not value:
        return {"enabled": False}
    if not isinstance(value, dict):
        raise ValueError("metadata_filter must be an object")
    if not value.get("enabled"):
        return {"enabled": False}
    match = value.get("match") or "all"
    if match not in ("all", "any"):
        raise ValueError("metadata_filter.match must be 'all' or 'any'")
    conditions = value.get("conditions")
    if not isinstance(conditions, list) or not 1 <= len(conditions) <= FILTER_CONDITIONS_MAX:
        raise ValueError("metadata_filter requires 1-20 conditions when enabled")
    if value.keys() - {"enabled", "match", "conditions"}:
        raise ValueError("Unsupported metadata filter keys")
    normalized = [_normalize_condition(item) for item in conditions]
    return {"enabled": True, "match": match, "conditions": normalized}


def build_metadata_condition(
    metadata_filter: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Return the FusionSearch ``metadata_condition`` value, or ``None``."""
    if not metadata_filter.get("enabled"):
        return None
    return {
        "logical_operator": "and" if metadata_filter["match"] == "all" else "or",
        "conditions": [
            {
                "name": condition.get("field_name", FILE_NAME_METADATA_FIELD),
                "comparison_operator": condition["operator"],
                **({"value": condition["value"]} if "value" in condition else {}),
            }
            for condition in metadata_filter["conditions"]
        ],
    }
