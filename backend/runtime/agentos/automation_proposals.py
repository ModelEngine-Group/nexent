# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Run proposal creation and confirmation against Runtime's own model and database access."""

import logging
from datetime import datetime, timezone
from functools import partial

from agentos.protocol import AgentRunReference
from contracts.errors.exceptions import (
    AutomationCapabilityBindingInvalidError,
    AutomationCapabilityNotReadyError,
    AutomationConversationAlreadyBoundError,
    AutomationNotFoundError,
)
from nexent.core.concurrency import run_blocking
from runtime.agentos.automation_context import load_automation_context
from runtime.agentos.automation_models import analyze_intent, generate_task_content
from sqlalchemy.exc import IntegrityError

from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.automation_chat_confirmation import confirm_from_chat
from infrastructure.automation_confirmation import (
    build_task_record,
    confirm_proposal,
    confirmed_card_payload,
)
from infrastructure.automation_proposal import create_proposal
from infrastructure.automation_proposal_tool import propose_from_tool
from infrastructure.automation_schedule import (
    compute_next_fire_at,
    validate_schedule_policy,
)
from infrastructure.rdb import automation_execution
from infrastructure.rdb import automation_proposal_store as proposals
from infrastructure.rdb import conversation_admission_state as conversations
from infrastructure.rdb.automation_agent_identity import resolve_agent_display_names

logger = logging.getLogger(__name__)


def _now():
    return datetime.now(timezone.utc)


async def _run_io(name, function, *args):
    return await run_blocking(name, function, *args, lane="control-io", owner="runtime")


async def _scoped_proposals(conversation_id, tenant_id, user_id):
    return await _run_io(
        "automation-confirmation-proposals", proposals.list_confirmation_proposals, conversation_id, tenant_id, user_id,
    )


async def _previous_invitation(conversation_id, tenant_id, user_id, before_index):
    if before_index is None or before_index <= 0:
        return None
    return await _run_io(
        "automation-previous-invitation", conversations.previous_automation_invitation,
        conversation_id, tenant_id, user_id, before_index,
    )


def _name_task(task, tenant_id, _user_id):
    reference = (int(task["agent_id"]), int(task.get("agent_version_no") or 0))
    names = resolve_agent_display_names([reference], tenant_id)
    snapshot = task.get("runtime_snapshot") or {}
    return {**task, "agent_name": names.get(reference) or snapshot.get("display_name") or f"Agent #{reference[0]}"}


def _write_confirmation_card(proposal, task, user_id):
    try:
        conversations.write_confirmed_automation_card(proposal, confirmed_card_payload(proposal, task), user_id)
    except Exception:
        logger.warning("Failed to persist confirmed automation proposal card", exc_info=True)


async def _create_confirmed_task(request, tenant_id, user_id, *, confirming_proposal, resolve_capabilities):
    trigger = request.schedule_trigger
    validate_schedule_policy(trigger, _now())
    conversation = await _run_io(
        "automation-confirmation-conversation", conversations.read_automation_conversation,
        request.conversation_id, tenant_id, user_id,
    )
    if conversation is None:
        raise AutomationNotFoundError("Conversation does not exist or is not accessible.")
    resolution = await resolve_capabilities(
        agent_id=request.agent_id, tenant_id=tenant_id, user_id=user_id,
        instruction=request.instruction, version_no=request.agent_version_no or 0,
    )
    serialized = resolution.model_dump(mode="json")
    if not resolution.executable:
        raise AutomationCapabilityNotReadyError("Required automation capabilities are not ready.", details=serialized)
    available = {item.binding_ref for item in resolution.matched_capabilities}
    bindings = [item.model_dump(mode="json") for item in request.capability_bindings]
    unavailable = [item for item in bindings if item["binding_ref"] not in available]
    if unavailable:
        raise AutomationCapabilityBindingInvalidError(
            "Submitted capability bindings are not available for this agent.",
            details={"available": False, "unavailable_bindings": unavailable, "resolution": serialized},
        )
    task_record = build_task_record(
        request, tenant_id, user_id, conversation, resolution,
        bindings or serialized["matched_capabilities"], compute_next_fire_at(trigger, _now(), 0),
    )
    try:
        task = await _run_io(
            "automation-confirmation-commit", proposals.create_task_from_proposal, task_record, confirming_proposal, user_id,
        )
    except IntegrityError as exc:
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if constraint == "uq_agent_automation_conversation_active":
            raise AutomationConversationAlreadyBoundError(
                "Conversation already has an active automation task.",
            ) from exc
        raise
    return await _run_io("automation-confirmation-enrich", _name_task, task, tenant_id, user_id)


async def _create_from_turn(
    request, tenant_id, user_id, *, persist_conversation_exchange, source_message_id, force_llm, resolve_capabilities,
):
    if persist_conversation_exchange:
        raise ValueError("An admitted turn owns proposal message projection")

    def prepare_conversation(request, _title, user_id):
        return conversations.associate_automation_proposal_conversation(
            request.conversation_id, request.agent_id, tenant_id, user_id,
        )

    return await create_proposal(
        request, tenant_id, user_id, store=proposals, tasks=automation_execution, source_message_id=source_message_id, force_llm=force_llm,
        analyze=analyze_intent, generate_content=partial(generate_task_content, user_id=user_id),
        resolve_capabilities=resolve_capabilities, prepare_conversation=prepare_conversation,
        validate_schedule=lambda trigger: validate_schedule_policy(trigger, _now()), clock=_now, read=_run_io,
    )


async def execute_automation_proposal(
    reference: AgentRunReference, actor: ServicePrincipal, *, resolve_capabilities,
) -> dict | None:
    """Create or confirm a proposal using only the accepted inputs of a running turn."""
    context = await load_automation_context(reference, actor)
    if context is None:
        return None
    if not context.confirm_from_chat:
        return await propose_from_tool(context, partial(_create_from_turn, resolve_capabilities=resolve_capabilities))

    confirm = partial(
        confirm_proposal, store=proposals, tasks=automation_execution, enrich_task=_name_task, update_card=_write_confirmation_card,
        resolve_capabilities=resolve_capabilities, clock=_now, read=_run_io,
        create_task=partial(_create_confirmed_task, resolve_capabilities=resolve_capabilities),
    )
    return await confirm_from_chat(
        context, scoped_proposals=_scoped_proposals, previous_invitation=_previous_invitation, confirm_proposal=confirm,
    )
