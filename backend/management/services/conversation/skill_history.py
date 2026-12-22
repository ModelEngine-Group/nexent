# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from typing import Any

from nexent.core.agents.output.skill_stream_parser import _business_event


def _project_skill_history_unit(unit: dict[str, Any]) -> dict[str, Any]:
    kind = unit.get("unit_type")
    if kind not in {"skill_body", "file_content"}:
        return unit
    try:
        event = json.loads(unit.get("unit_content", ""))
    except (ValueError, TypeError):
        return unit
    if not isinstance(event, dict) or event.get("type") != kind or not isinstance(event.get("content"), str):
        return unit
    business = _business_event(event)
    if business is event:
        return unit
    return {**unit, "unit_content": json.dumps(business, ensure_ascii=False)}


def project_skill_history_units(units: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Read old creator artifact wrappers without changing their saved contents."""
    return [_project_skill_history_unit(unit) for unit in units]
