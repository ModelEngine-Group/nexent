# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Run the Prompt proposal and confirmation state transitions against local adapters."""

import hashlib
import json

from infrastructure.redis.nl2agent_prompt_state import prompt_key as _key


def revision(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def binding_revision(facts, tools, skills):
    # Only the digest is retained server-side; private configuration never enters model/card data.
    records = [
        ["tool", row.get("tool_instance_id"), row.get("tool_id"), row.get("params")]
        for row in tools
    ] + [
        ["skill", row.get("skill_instance_id"), row.get("skill_id"), row.get("config_values"), row.get("config_schemas")]
        for row in skills
    ]
    return revision({"facts": facts, "instances": sorted(records, key=lambda row: str(row[:3]))})


def card_payload(scope, state):
    return {
        "subtype": "prompt_generation", "agent_id": scope.agent_id,
        "conversation_id": state["conversation_id"], "run_id": state["run_id"],
        "card_id": state["card_id"], "prompt_revision": state["prompt_revision"],
        "proposed_prompt": state["proposed_prompt"], "status": state["status"],
    }


async def refresh_prompt_basis(scope, state, *, read_state, update_state, complete_generation=False):
    """Record the verified context supplied to the model as its generation basis."""
    basis = {"prompt": state["draft_fields"].get("prompt"), "bindings": state["binding_revision"]}
    pending = await read_state(_key(scope))
    if (pending and pending.get("conversation_id") == scope.conversation_id
            and pending.get("status") == "pending"):
        complete_generation = complete_generation or pending.get("resume", False)
    await update_state(_key(scope, "run:" + scope.run_id),
                                lambda _: {**basis, "complete_generation": complete_generation})


async def read_pending_prompt(scope, *, read_state):
    state = await read_state(_key(scope))
    if state and state.get("conversation_id") == scope.conversation_id and state.get("status") == "pending":
        return card_payload(scope, state)
    return None
