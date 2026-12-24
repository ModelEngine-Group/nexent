# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Compose naming, NL2Agent and NL2Skill resources."""

from collections.abc import Mapping, Sequence
import logging
from typing import Any

from jinja2 import Template

from ...prompts import load_prompt, render_prompt_text
from .auxiliary import AuxiliaryPrompt

logger = logging.getLogger(__name__)


def load_generation_template(language: str) -> dict[str, Any]:
    """Load the packaged Agent name-regeneration templates."""
    return load_prompt(language, "meta/name_regeneration")


def compose_nl2agent_system(language: str, values: Mapping[str, Any]) -> str:
    return render_prompt_text(load_prompt(language, "meta/nl2agent")["system_prompt"], values)


def compose_nl2skill(
    language: str, *, existing_skill: Mapping[str, Any] | None,
    user_request: str, target_files: Sequence[str],
) -> dict[str, str]:
    template = load_prompt(language, "meta/nl2skill")
    context = {
        "existing_skill": existing_skill,
        "has_existing_skill_content": bool(
            str(existing_skill.get("content") or "").strip()
        ) if isinstance(existing_skill, Mapping) else False,
        "user_request": user_request,
        "target_files": target_files,
    }
    result = {}
    for key in ("system_prompt", "user_prompt"):
        source = template.get(key, "")
        try:
            result[key] = render_prompt_text(source, context) if source else ""
        except Exception as exc:
            logger.warning("Failed to render %s template: %s, using raw content", key, exc)
            result[key] = source
    return result


def compose_name_regeneration(
    language: str, template: Mapping[str, Any], *, field_key: str,
    task_description: str, original_value: str, existing_values: str,
) -> AuxiliaryPrompt:
    """Render optional naming overrides using the canonical default for missing fields."""
    prefix = {"name": "agent_name_regenerate", "display_name": "agent_display_name_regenerate"}[field_key]
    defaults = load_generation_template(language)
    system_key = f"{prefix}_system_prompt"
    user_key = f"{prefix}_user_prompt"
    context = {
        "task_description": task_description,
        "original_value": original_value,
        "existing_values": existing_values,
    }

    system = render_name_template(
        template.get(system_key, ""), original_value=original_value
    )
    user = render_name_template(template.get(user_key, ""), **context)
    return AuxiliaryPrompt(
        system=system or render_name_template(defaults[system_key.upper()], original_value=original_value),
        user=user or render_name_template(defaults[user_key.upper()], **context),
    )


def render_name_template(template_str: str | None, **context: Any) -> str:
    """Preserve the editable naming template's lenient render fallback."""
    if not template_str:
        return ""
    try:
        return Template(template_str).render(**context).strip()
    except Exception as exc:
        logger.warning("Failed to render prompt template: %s", exc)
        return template_str
