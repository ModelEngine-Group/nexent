# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Utility helpers for skill import naming conventions."""

from contracts.constants.constants import LANGUAGE

_MAX_SKILL_NAME_LENGTH = 100


def _truncate_skill_copy_base_name(base_name, suffix):
    max_base_length = max(_MAX_SKILL_NAME_LENGTH - len(suffix), 1)
    if len(base_name) <= max_base_length:
        return base_name
    return base_name[:max_base_length].rstrip() or base_name[:max_base_length]


def generate_available_copy_skill_name(
    base_name, unavailable_names=None, *, language: str = LANGUAGE["ZH"]
):
    normalized_base = (base_name or "Skill").strip() or "Skill"
    unavailable = unavailable_names or set()
    if normalized_base not in unavailable:
        return normalized_base
    copy_suffix = " Copy" if language == LANGUAGE["EN"] else " 副本"
    index = 1
    while True:
        suffix = copy_suffix if index == 1 else f"{copy_suffix} {index}"
        candidate = f"{_truncate_skill_copy_base_name(normalized_base, suffix)}{suffix}"
        if candidate not in unavailable:
            return candidate
        index += 1
