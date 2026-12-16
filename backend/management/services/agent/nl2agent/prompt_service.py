# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Server-owned generated prompts, separate from resource recommendation state."""

import json

from nexent.core.agents.context import ContextItemInput, ContextItemType
from nexent.core.concurrency import run_blocking

from infrastructure.rdb.nl2agent_drafts import agent_draft_operation_lock, write_creator_prompt
from infrastructure.nl2agent_prompt_workflow import (
    apply_prompt_action,
    binding_revision as binding_revision,
    card_payload as card_payload,
    propose_prompt,
    read_pending_prompt,
    read_prompt_continuation,
    refresh_prompt_basis,
    revision as revision,
    save_approved_prompt,
    serialize_prompt_action,
)
from infrastructure.redis.nl2agent_prompt_state import (
    PromptScope as PromptScope,
    prompt_key as _key,
    require_no_pending as _require_no_pending,
)
from management.services.agent.nl2agent.state_service import (
    ResourceScope, read_resource_state, update_resource_state,
)


async def snapshot(scope):
    from management.services.agent.nl2agent.service import read_generation_state

    state = await read_generation_state(
        agent_id=scope.agent_id, tenant_id=scope.tenant_id, user_id=scope.user_id,
        include_binding_revision=True,
    )
    return {"prompt": state["draft_fields"].get("prompt"), "bindings": state["binding_revision"]}


async def begin_run(scope):
    """Capture the generation basis before the model can request a write."""
    basis = await snapshot(scope)
    await update_resource_state(_key(scope, "run:" + scope.run_id), lambda _: basis)


async def refresh_basis(scope, state, *, complete_generation=False):
    return await refresh_prompt_basis(
        scope, state, read_state=read_resource_state, update_state=update_resource_state,
        complete_generation=complete_generation,
    )


async def build_verified_bound_resources_context(
    *, agent_id: int, tenant_id: str, user_id: str, include_bindings: bool = True,
    prompt_scope: ResourceScope | None = None,
) -> ContextItemInput:
    """Build model context from the verified draft and record its basis when generating a Prompt."""
    from management.services.agent.nl2agent.service import read_generation_state

    state = await read_generation_state(
        agent_id=agent_id, tenant_id=tenant_id, user_id=user_id, include_bindings=include_bindings,
        include_binding_revision=prompt_scope is not None,
    )
    if prompt_scope is not None:
        await refresh_basis(prompt_scope, state, complete_generation=True)
        state.pop("binding_revision")
    return ContextItemInput(
        id="system:nl2agent_bound_resources",
        type=ContextItemType.SYSTEM,
        content={
            "text": "Verified database binding facts: "
            + json.dumps(state, ensure_ascii=False, separators=(",", ":")),
        },
        source=("database:agent_bindings",),
        priority=85,
        metadata={"authority": "tenant"},
    )


async def read_pending(scope):
    return await read_pending_prompt(scope, read_state=read_resource_state)


async def read_continuation(scope):
    return await read_prompt_continuation(scope, read_state=read_resource_state)


async def _save(scope, basis, text):
    await save_approved_prompt(scope, basis, text, write=write_creator_prompt, dispatch=run_blocking, owner=__name__)


async def propose(scope, text):
    return await propose_prompt(
        scope, text, snapshot=snapshot, save=_save, read_state=read_resource_state,
        update_state=update_resource_state, read_continuation=read_continuation,
    )


async def apply_action(scope, action, data, *, resume_confirmation=False):
    return await serialize_prompt_action(
        scope, lambda: _apply_action(scope, action, data, resume_confirmation=resume_confirmation),
        lock_factory=agent_draft_operation_lock, dispatch=run_blocking, owner=__name__,
    )


async def _apply_action(scope, action, data, *, resume_confirmation=False):
    return await apply_prompt_action(
        scope, action, data, snapshot=snapshot, save=_save, read_state=read_resource_state,
        update_state=update_resource_state, resume_confirmation=resume_confirmation,
    )


async def require_no_pending(scope):
    return await _require_no_pending(scope, read_state=read_resource_state)
