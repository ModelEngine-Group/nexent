# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from typing import Any, Dict, List

from management.services.automation.agent_identity import resolve_agent_display_names
from contracts.automation import CapabilityResolution
from infrastructure.automation_capabilities import _flatten_bindings, assess_capabilities


async def resolve_agent_capabilities(
    agent_id: int,
    tenant_id: str,
    user_id: str,
    instruction: str,
    version_no: int = 0,
    *,
    model_id: int | None = None,
) -> CapabilityResolution:
    """Resolve capabilities from the same assembly path used by normal agent runs."""
    from management.services.agent.preparation.compiler import create_agent_config
    from management.services.skill.service import SkillService

    agent_config = await create_agent_config(
        agent_id=agent_id,
        tenant_id=tenant_id,
        user_id=user_id,
        last_user_query=instruction,
        version_no=version_no,
        allow_memory_search=False,
        override_model_id=model_id,
    )

    try:
        enabled_skills = SkillService().get_enabled_skills_for_agent(
            agent_id=agent_id,
            tenant_id=tenant_id,
            version_no=version_no,
        )
    except Exception:
        enabled_skills = []

    agent_display_name = resolve_agent_display_names(
        [(agent_id, version_no)],
        tenant_id,
    ).get((agent_id, version_no))

    return assess_capabilities(
        agent_config, enabled_skills, instruction, agent_id=agent_id,
        version_no=version_no, agent_display_name=agent_display_name,
    )


async def validate_bindings_available(
    agent_id: int,
    tenant_id: str,
    user_id: str,
    instruction: str,
    bindings: List[Dict[str, Any]],
    version_no: int = 0,
    *,
    model_id: int | None = None,
) -> Dict[str, Any]:
    resolution = await resolve_agent_capabilities(
        agent_id, tenant_id, user_id, instruction, version_no, model_id=model_id,
    )
    available = _flatten_bindings(resolution.matched_capabilities)
    unavailable = []
    for binding in bindings or []:
        ref = binding.get("binding_ref")
        if ref and ref not in available:
            unavailable.append(binding)
    return {
        "available": not unavailable and resolution.executable,
        "unavailable_bindings": unavailable,
        "resolution": resolution.model_dump(mode="json"),
    }
