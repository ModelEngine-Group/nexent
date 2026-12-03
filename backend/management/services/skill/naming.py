# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Utility helpers for skill import naming conventions."""

from contracts.constants.constants import LANGUAGE
from management.utils.copy_naming import copy_name_candidates

_MAX_SKILL_NAME_LENGTH = 100


def generate_available_copy_skill_name(
    base_name, unavailable_names=None, *, language: str = LANGUAGE["ZH"]
):
    normalized_base = (base_name or "Skill").strip() or "Skill"
    unavailable = unavailable_names or set()
    if normalized_base not in unavailable:
        return normalized_base
    return next(
        name
        for name in copy_name_candidates(
            normalized_base, language=language, max_length=_MAX_SKILL_NAME_LENGTH
        )
        if name not in unavailable
    )


def build_skill_import_conflicts(
    skill_names: list[str],
    existing_skill_names: set[str],
    *,
    language: str = LANGUAGE["ZH"],
) -> list[dict[str, str]]:
    """Suggest unique copies for bundled skills that already exist in the tenant."""
    ordered_skill_names = list(dict.fromkeys(skill_names))
    unavailable_names = existing_skill_names | set(ordered_skill_names)
    conflicts = []

    for skill_name in ordered_skill_names:
        if skill_name not in existing_skill_names:
            continue
        suggested_name = generate_available_copy_skill_name(
            skill_name, unavailable_names, language=language
        )
        unavailable_names.add(suggested_name)
        conflicts.append({"skill_name": skill_name, "suggested_new_name": suggested_name})

    return conflicts
