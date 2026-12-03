# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve a Creator prompt basis from Runtime's tenant-scoped storage."""

import logging
from functools import partial

from contracts.constants import environment
from nexent.core.concurrency import run_blocking
from nexent.skills import SkillManager

from infrastructure.local_tool_catalog import (
    get_local_tools_description_zh,
    project_catalog_tool,
)
from infrastructure.nl2agent_binding_facts import verified_binding_facts
from infrastructure.nl2agent_catalog import build_creator_catalog
from infrastructure.nl2agent_draft_validation import AGENT_DRAFT_FIELD_ORDER
from infrastructure.nl2agent_prompt_workflow import (
    apply_prompt_action,
    binding_revision,
    propose_prompt,
    read_pending_prompt,
    read_prompt_continuation,
    refresh_prompt_basis,
    save_approved_prompt,
    serialize_prompt_action,
)
from infrastructure.rdb.nl2agent_binding_records import read_creator_binding_records
from infrastructure.rdb.nl2agent_drafts import (
    agent_draft_operation_lock,
    authorize_creator_draft,
    write_creator_prompt,
)
from infrastructure.redis.nl2agent_state import (
    read_resource_state,
    update_resource_state,
)
from infrastructure.skill_local_config import (
    SkillConfigPaths,
    overlay_skill_config_files,
)
from infrastructure.skill_yaml import (
    _parse_skill_params_from_config_bytes,
    _parse_skill_schema_from_yaml_bytes,
)
from infrastructure.skill_yaml_cache import skill_yaml_cache

logger = logging.getLogger(__name__)


def _load_generation_state(scope):
    records = read_creator_binding_records(scope.agent_id, scope.tenant_id, scope.user_id)
    descriptions = get_local_tools_description_zh() if records["tool_catalog"] else {}
    tools = [project_catalog_tool(tool, descriptions) for tool in records["tool_catalog"]]
    skills = records["skill_catalog"]
    if skills and environment.CONTAINER_SKILLS_PATH:
        root = environment.CONTAINER_SKILLS_PATH
        directory = SkillManager(base_skills_dir=root).resolve_tenant_dir(tenant_id=scope.tenant_id)
        paths = SkillConfigPaths(directory, allowed_root=root)
        skills = [
            overlay_skill_config_files(
                skill, paths.files_for(skill["name"]), cache=skill_yaml_cache,
                parse_config=_parse_skill_params_from_config_bytes, parse_schema=_parse_skill_schema_from_yaml_bytes,
                logger=logger,
            ) for skill in skills
        ]
    catalog = build_creator_catalog(
        tools, skills, records["mcp_names"], policy=records["policy"], enable_aidp=environment.ENABLE_AIDP_KNOWLEDGE,
    )
    facts = verified_binding_facts(catalog, records["tools"], records["skills"])
    draft = records["draft"]
    return {
        "type": "nl2agent_verified_state",
        "agent_id": scope.agent_id,
        "draft_fields": {
            field: draft.get(field) is True if field == "enable_protocol_repair_retry" else draft[field]
            for field in AGENT_DRAFT_FIELD_ORDER
            if field == "enable_protocol_repair_retry" or draft.get(field) is not None
        },
        "bound_resources": facts,
        "binding_revision": binding_revision(facts, records["tools"], records["skills"]),
    }


async def _generation_state(scope):
    return await run_blocking(
        "nl2agent-generation-state", _load_generation_state, scope, lane="control-io", owner="runtime",
    )


async def read_generation_context(scope, goal):
    state = await _generation_state(scope)
    await refresh_prompt_basis(
        scope, state, read_state=read_resource_state, update_state=update_resource_state,
        complete_generation=goal == "complete",
    )
    state.pop("binding_revision")
    pending = await read_pending_prompt(scope, read_state=read_resource_state)
    return {"status": "success", **state, **({"pending_prompt": pending} if pending else {})}


async def _snapshot(scope):
    state = await _generation_state(scope)
    return {"prompt": state["draft_fields"].get("prompt"), "bindings": state["binding_revision"]}


async def propose_creator_prompt(scope, text):
    return await propose_prompt(
        scope, text, snapshot=_snapshot, read_state=read_resource_state, update_state=update_resource_state,
        save=partial(save_approved_prompt, write=write_creator_prompt, dispatch=run_blocking, owner="runtime"),
        read_continuation=partial(read_prompt_continuation, read_state=read_resource_state),
    )


async def apply_creator_prompt_action(scope, action, data, *, resume_confirmation=False):
    await run_blocking(
        "creator-prompt-authorization", authorize_creator_draft,
        scope.agent_id, scope.tenant_id, scope.user_id, lane="control-io", owner="runtime",
    )

    async def apply():
        return await apply_prompt_action(
            scope, action, data, snapshot=_snapshot, read_state=read_resource_state, update_state=update_resource_state,
            save=partial(save_approved_prompt, write=write_creator_prompt, dispatch=run_blocking, owner="runtime"),
            resume_confirmation=resume_confirmation,
        )

    return await serialize_prompt_action(
        scope, apply, lock_factory=agent_draft_operation_lock, dispatch=run_blocking, owner="runtime",
    )
