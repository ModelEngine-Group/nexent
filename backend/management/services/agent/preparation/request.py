# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve request configuration without loading the legacy execution facade."""

from contracts.agent import AgentRequest


def apply_workbench_runtime_plan(
    agent_request: AgentRequest, canonical_workbench, resolved_plan, tenant_id: str
) -> None:
    """Attach a validated Workbench plan to one in-memory run request."""
    from management.services.knowledge_base.scope import snapshot_runtime_knowledge_tree
    from management.services.agent.workbench import (
        attach_runtime_knowledge_tree,
        runtime_skill_snapshot,
    )

    knowledge_tree = snapshot_runtime_knowledge_tree(
        int(resolved_plan.root.identity.agent_id),
        tenant_id,
        int(resolved_plan.root.identity.version_no),
    )
    if canonical_workbench.knowledge_scope is not None:
        from management.services.knowledge_base.mount import mount_knowledge_records

        knowledge_tree = knowledge_tree[:1]
        knowledge_tree[0]["tools"] = mount_knowledge_records(
            knowledge_tree[0]["tools"], canonical_workbench.knowledge_scope, tenant_id
        )
        agent_request.__dict__["_runtime_knowledge_tools"] = knowledge_tree[0]["tools"]
    resolved_plan = attach_runtime_knowledge_tree(resolved_plan, knowledge_tree)
    root_identity = resolved_plan.root.identity
    agent_request.workbench = canonical_workbench
    agent_request.agent_id = root_identity.agent_id
    agent_request.version_no = root_identity.version_no
    if resolved_plan.overlay.model_id is not None:
        agent_request.model_id = resolved_plan.overlay.model_id
    if resolved_plan.overlay.requested_output_tokens is not None:
        agent_request.requested_output_tokens = (
            resolved_plan.overlay.requested_output_tokens
        )
    agent_request.knowledge_scope = canonical_workbench.knowledge_scope
    agent_request.__dict__["_runtime_skill_snapshot"] = runtime_skill_snapshot(
        resolved_plan
    )
    agent_request.__dict__["_runtime_mount_plan"] = resolved_plan
    agent_request.__dict__["_runtime_root_identity"] = {
        "agent_id": root_identity.agent_id,
        "version_no": root_identity.version_no,
        "runtime_ref": root_identity.runtime_ref,
        "invocation_name": root_identity.invocation_name,
        "display_name": root_identity.display_name,
        "origin": root_identity.origin,
    }
    agent_request.__dict__["_runtime_generation_config"] = (
        canonical_workbench.generation_config.model_dump(mode="json")
    )


