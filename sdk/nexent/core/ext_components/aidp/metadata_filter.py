# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Build the AIDP FusionSearch ``metadata_condition`` from the conversation filter.

Nexent checks knowledge base access and validates the filter structure and values.
FusionSearch checks field registration and type consistency across the effective
knowledge bases at retrieval time, avoiding a separate ontology lookup per run.
Invalid filters must fail rather than silently searching everything.
"""

from __future__ import annotations

import math
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Dict, Literal, Optional

from pydantic import BaseModel, Field, StringConstraints, TypeAdapter, field_validator, model_validator


FILE_NAME_METADATA_FIELD = "original_file_name"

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


AidpMetadataFilterOperator = Literal[
    "contains", "not_contains", "is", "is_not", "starts_with", "ends_with", "in", "not_in",
    "=", "!=", ">", "<", ">=", "<=", "before", "after", "empty", "not_empty",
]
AIDP_FILTER_VALUE_MAX_LENGTH = 256
FilterText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=AIDP_FILTER_VALUE_MAX_LENGTH)
]


_INTEGER = re.compile(r"[+-]?[0-9]+")
_AIDP_UTC8 = timezone(timedelta(hours=8))


def _date_epoch_seconds(value: str) -> int:
    """Interpret a UI wall-clock date as UTC+8 Unix seconds for FusionSearch."""
    return int(datetime.fromisoformat(value).replace(tzinfo=_AIDP_UTC8).timestamp())


def _validate_number(text: str) -> None:
    """Accept exact integers and decimals that survive JSON float serialization."""
    if _INTEGER.fullmatch(text):
        return
    if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", text):
        raise ValueError("Expected a finite number")
    number = float(text)
    try:
        if not math.isfinite(number) or Decimal(str(number)) != Decimal(text):
            raise ValueError("Expected a finite number without precision loss")
    except InvalidOperation as error:
        raise ValueError("Invalid decimal number") from error


class _Comparison(BaseModel):
    """Shared, strict value rules for both filter entry points."""

    model_config = {"extra": "forbid", "strict": True}

    operator: AidpMetadataFilterOperator = "contains"
    value: FilterText | list[FilterText] | None = None

    @model_validator(mode="after")
    def validate_comparison(self):
        kind = self.field_type if isinstance(self, AidpOntologyCondition) else "string"
        if self.operator in EMPTY_OPERATORS:
            if self.value is not None:
                raise ValueError("Empty checks do not take a value")
            return self
        if self.operator not in FIELD_OPERATORS[kind]:
            raise ValueError("Unsupported operator for metadata field type")
        if self.operator in ("in", "not_in"):
            if not isinstance(self.value, list) or not self.value:
                raise ValueError("Expected a non-empty list of strings")
            return self
        if not isinstance(self.value, str):
            raise ValueError("Expected a single comparison value")
        if kind == "number":
            _validate_number(self.value)
        if kind == "date":
            parsed = datetime.fromisoformat(self.value)
            if parsed.tzinfo is not None or self.value not in (
                parsed.date().isoformat(), parsed.isoformat(" ", timespec="seconds")
            ):
                raise ValueError("Expected YYYY-MM-DD or YYYY-MM-DD HH:mm:ss")
        return self


class AidpFileNameCondition(_Comparison):
    """File name is the only built-in field exposed to conversations."""


class AidpOntologyCondition(_Comparison):
    """A registered metadata field from the selected knowledge bases."""

    field_name: str = Field(min_length=1, max_length=64)
    field_type: Literal["string", "number", "date"]

    @field_validator("field_name")
    @classmethod
    def validate_name(cls, name: str) -> str:
        if len(name.encode("utf-8")) > 64 or name != name.strip() or name in {
            "original_file_name", "uploader", "source", "upload_time", "last_update_time"
        }:
            raise ValueError("Invalid ontology field name")
        return name


AidpMetadataCondition = AidpOntologyCondition | AidpFileNameCondition
AIDP_FILTER_CONDITIONS_MAX = 20
AidpMetadataFilterMatch = Literal["all", "any"]


_CONDITION = TypeAdapter(AidpMetadataCondition)


def _normalize_condition(item: Any) -> dict:
    """Validate SDK inputs and translate UI operators, numbers and dates for AIDP."""
    if not isinstance(item, dict) or "operator" not in item:
        raise ValueError("Expected a flat metadata comparison")
    condition = _CONDITION.validate_python(item)
    result = {}
    kind = "string"
    if isinstance(condition, AidpOntologyCondition):
        result["field_name"] = condition.field_name
        kind = condition.field_type
    op = condition.operator
    if op in EMPTY_OPERATORS:
        return {**result, "operator": EMPTY_OPERATORS[op]}
    value = condition.value
    if kind == "number":
        value = int(value) if _INTEGER.fullmatch(value) else float(value)
    elif kind == "date":
        value = _date_epoch_seconds(value)
    return {**result, "operator": FIELD_OPERATORS[kind][op], "value": value}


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
    if not isinstance(conditions, list) or not 1 <= len(conditions) <= AIDP_FILTER_CONDITIONS_MAX:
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
