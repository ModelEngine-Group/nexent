# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Prepare Agent and Skill Creator snapshots from Runtime-owned reads."""

from uuid import uuid4

from nexent.core.concurrency import run_blocking
from nexent.core.model_service.profiles.parameter_schema import ParameterValidationError
from nexent.core.model_service.profiles.protocol_parameters import OUTLET_TOKEN_LIMIT_KEYS
from nexent.core.model_service.profiles.runtime_parameters import merge_conversation_parameters
from nexent.core.model_service.registry import model_service_references

from agentos.protocol import PreparedAgentCreatorRun, PreparedSkillCreatorRun, RunModelBinding
from contracts.errors.exceptions import ModelOutletValidationError, RunModelControlsError
from contracts.model.selection import model_record_revision, validate_selected_record
from web.server.skill_creation import _extract_target_files, _normalize_draft_snapshot
from infrastructure.rdb.agent_context_policy import read_tenant_capacity_reserve_policy
from nexent.core.models.agent_budget import _resolve_context_budget, _resolve_input_budget
from web.server.agent_attachment_input import build_evaluation_input
from tools.nl2agent.draft.validation import Nl2AgentDraftSaveError, _parse_nl2agent_card_action_agent_id
from infrastructure.rdb.creator_access import has_agent_creation_confirmation
from infrastructure.rdb.model_bindings import get_bound_model
from infrastructure.rdb.execution_models import get_model_by_model_id, get_model_records, get_resolved_model_record
from infrastructure.redis.nl2agent_state import ResourceScope
from runtime.agentos.nl2agent.prompt import bound_resources_context


def _validate_preferences(preferences, tenant_id):
    for key, values in preferences.items():
        if not isinstance(key, str) or not key.isascii() or not key.isdecimal() or str(int(key)) != key or int(key) <= 0:
            raise RunModelControlsError("model_controls_invalid")
        outlet = int(key)
        validate_selected_record(get_model_by_model_id(outlet, tenant_id))
        try:
            profile = get_resolved_model_record(outlet, tenant_id, registered_references=model_service_references())
            if profile is None or profile.identity.model_type != "llm" or values.keys() & OUTLET_TOKEN_LIMIT_KEYS:
                raise RunModelControlsError("model_controls_invalid")
            merge_conversation_parameters(profile, values)
        except (ModelOutletValidationError, ParameterValidationError) as exc:
            raise RunModelControlsError("model_controls_invalid") from exc


def prepare_creator_model(request, tenant_id):
    saved = getattr(request, "_runtime_model_parameter_preferences", {})
    if request.model_id is not None:
        record = validate_selected_record(get_model_by_model_id(request.model_id, tenant_id))
        selected_id = request.model_id
    else:
        record = get_bound_model(tenant_id, "llm")
        selected_id = record.get("model_id") if record and saved else None
        if selected_id is not None:
            validate_selected_record(record)
        if not record:
            records = get_model_records({"model_type": "llm"}, tenant_id)
            if not records:
                raise ValueError("No LLM model configured for tenant")
            record = records[0]
    preferences = request.model_parameter_preferences
    if not preferences and str(selected_id) in saved:
        preferences = {str(selected_id): saved[str(selected_id)]}
    _validate_preferences(preferences, tenant_id)
    input_budget, capacity, resolved = _resolve_input_budget(record)
    context = _resolve_context_budget(
        capacity_snapshot=resolved, tenant_id=tenant_id,
        read_reserve_policy=read_tenant_capacity_reserve_policy,
    )
    return {
        "model": RunModelBinding(
            model_id=record["model_id"], alias=record["display_name"], revision=model_record_revision(record),
            conversation_parameters=(request.model_parameter_preferences or saved).get(str(record["model_id"])),
        ),
        "input_budget": input_budget,
        "context_window_tokens": (resolved.context_window_tokens if resolved else None) or input_budget,
        "capacity_snapshot": capacity,
        "context_budget_snapshot": context.model_dump(mode="json") if context else None,
    }


def _creator_input(request, actor):
    return build_evaluation_input(
        request.query, request.minio_files, [item for item in request.history or [] if item.role in {"user", "assistant"}],
        actor.user_id, actor.tenant_id,
    )


async def prepare_agent_creator_snapshot(request, actor, language):
    action = _parse_nl2agent_card_action_agent_id(request.query)
    if action is not None and request.agent_id != action:
        raise Nl2AgentDraftSaveError("agent_context_mismatch")
    confirmed = False
    if action is None and request.conversation_id is None and request.creation_confirmation_message_id:
        confirmed = await run_blocking(
            "nl2agent-confirmed-creation", has_agent_creation_confirmation,
            request.creation_confirmation_message_id, actor.user_id, actor.tenant_id, lane="control-io", owner="runtime",
        )
    run_id = getattr(request, "_creator_run_id", None) or uuid4().hex
    scope = ResourceScope(actor.tenant_id, actor.user_id, request.agent_id, str(request.conversation_id or ""), run_id)
    model_scope = await run_blocking(
        "nl2agent-model", prepare_creator_model, request, actor.tenant_id, lane="control-io", owner="runtime",
    )
    bound = await bound_resources_context(scope)
    run_input = await run_blocking("nl2agent-input", _creator_input, request, actor, lane="control-io", owner="runtime")
    return PreparedAgentCreatorRun(
        mode="nl2agent", run_id=run_id, agent_id=request.agent_id, input=run_input,
        conversation_id=request.conversation_id, generation_stage="prepare" if confirmed else None,
        bound_resources=bound, language="en" if language == "en" else "zh", **model_scope,
    )


def prepare_skill_creator_snapshot(request, actor, language):
    model_scope = prepare_creator_model(request, actor.tenant_id)
    return PreparedSkillCreatorRun(
        mode="nl2skill", run_id=getattr(request, "_creator_run_id", None) or uuid4().hex,
        language="en" if (request.language or language) == "en" else "zh", input=_creator_input(request, actor),
        draft=_normalize_draft_snapshot(request.draft_snapshot),
        target_files=_extract_target_files(request.query, request.draft_snapshot), **model_scope,
    )
