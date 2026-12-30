# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Check metadata versioning and the split between debug and persistent admission."""

from types import SimpleNamespace

import pytest
from agentos.identity import ServicePrincipal
from agentos.protocol import CompatibilityConversationRun
from fastapi import HTTPException
from runtime.agentos.conversation import preparation as prep
from runtime.agentos.debug import preparation as debug

ACTOR = ServicePrincipal("user", "tenant")


def payload(**fields):
    return CompatibilityConversationRun(request={"query": "hello", "agent_id": 7, **fields})


@pytest.mark.parametrize("error,status", [
    (prep.AdmissionScopeError("private"), 404),
    (prep.ForbiddenError("private"), 404),
    (prep.ModelNotConfiguredError(), 403),
    (prep.PreparedTurnConflict("active"), 409),
    (prep.WorkbenchConfigVersionConflict(4), 409),
    (prep.WorkbenchError("denied", 403), 403),
    (prep.RunModelControlsError("model_controls_invalid"), 422),
    (prep.SnapshotCompilationError("prepare", ValueError("private")), 422),
    (prep.ValidationError("invalid"), 422),
])
def test_preparation_status(error, status):
    response = prep._preparation_error(error)
    assert response.status_code == status and "private" not in str(response.detail)


def test_model_not_configured_preparation_error_keeps_forbidden_detail():
    response = prep._preparation_error(prep.ModelNotConfiguredError())
    assert response.status_code == 403
    assert response.detail == "The selected model is not configured for this Agent"


def test_metadata_updates_check_version_and_policy():
    previous = {"runtime_metadata": {"x": 1}, "runtime_metadata_version": 3}
    request = SimpleNamespace(metadata=None, expected_metadata_version=2)
    assert prep._metadata(request, previous, policy={}) == ({"x": 1}, 3)
    request.metadata = {"x": 2}
    with pytest.raises(prep.RuntimeMetadataVersionConflict) as conflict:
        prep._metadata(request, previous, policy={})
    mapped = prep._preparation_error(conflict.value)
    assert mapped.details["current_version"] == 3
    request.expected_metadata_version = 3
    with pytest.raises(prep.AppException) as denied:
        prep._metadata(request, previous, policy={})
    assert denied.value.error_code == prep.ErrorCode.CHAT_METADATA_NOT_ALLOWED
    assert prep._metadata(request, previous, policy={}, northbound=True) == ({"x": 2}, 4)
    request.metadata = {"x": object()}
    with pytest.raises(prep.AppException):
        prep._metadata(request, previous, policy={"allow_chat_metadata": True})


@pytest.mark.asyncio
@pytest.mark.parametrize("module,entry,is_debug", [
    (prep, prep.prepare_conversation, False), (debug, debug.prepare_debug_conversation, True),
])
async def test_oversized_or_wrong_mode_never_dispatches(mocker, module, entry, is_debug):
    with pytest.raises(HTTPException) as mode:
        await entry(payload(is_debug=not is_debug), ACTOR)
    assert mode.value.status_code == 422
    mocker.patch.object(module, "MAX_REQUEST_BYTES", 1)
    with pytest.raises(HTTPException) as size:
        await entry(payload(is_debug=is_debug), ACTOR)
    assert size.value.status_code == 413


@pytest.mark.asyncio
@pytest.mark.parametrize("existing", [True, False])
async def test_prepared_turn_dispatch_preserves_or_generates_key(mocker, existing):
    run = payload()
    if existing:
        run = run.model_copy(update={"idempotency_key": "known"})
    stage = mocker.patch.object(prep, "_stage_claimed", return_value={"accepted": True})

    async def submit(claim, user, tenant, dispatch, **options):
        assert (user, tenant, options["owner"]) == ("user", "tenant", "runtime")
        assert options["include_claim_headers"]
        if existing:
            assert claim.idempotency_key == "known"
        else:
            assert claim.idempotency_key.startswith("prepared-")
        return await dispatch(claim, user, tenant)

    mocker.patch.object(prep, "submit_conversation", side_effect=submit)
    assert await prep.prepare_conversation(run, ACTOR) == {"accepted": True}
    stage.assert_awaited_once()


@pytest.mark.parametrize("origin", [None, 17])
def test_turn_record_preserves_edit_origin_only_for_edits(origin):
    request = prep.AgentRequest(query="updated", conversation_id=42, agent_id=7, edited_from_message_id=origin)
    snapshot = SimpleNamespace(resource=SimpleNamespace(agent_id=7, tools=[]), memory_enabled=False)
    prepared = SimpleNamespace(knowledge=None, workbench=None)

    data, _ = prep._turn_record(request, prepared, snapshot, {}, None)

    assert data["query"] == "updated"
    if origin is None:
        assert "edited_from_message_id" not in data
    else:
        assert data["edited_from_message_id"] == origin


def test_turn_record_retains_model_and_version_conditions(mocker):
    request = prep.AgentRequest(query="hello", agent_id=7, enable_automation_tool=True, model_id=2, metadata={"x": 1})
    resource = SimpleNamespace(agent_id=7, version_no=3, tools=[SimpleNamespace(tool_id=prep.AUTOMATION_PROPOSAL_TOOL)],
                               workbench_skill_refs=["s"])
    snapshot = SimpleNamespace(resource=resource, memory_enabled=True, runtime_metadata={"x": 1},
                               runtime_metadata_version=4, workbench_config_version=6,
                               models=SimpleNamespace(llm=SimpleNamespace(model_id=23)))
    prepared = SimpleNamespace(knowledge=None, workbench=None, previous_workbench_version=5)
    data, events = prep._turn_record(request, prepared, snapshot, {"knowledge_scope": "previous"}, None)
    assert data["automation"]["model_id"] == 2 and data["memory_agent_id"] == 7
    assert data["knowledge_update"]["expected"] == "previous" and not events
    assert data["metadata_update"] == {"value": {"x": 1}, "expected_version": 3}
    prepared.workbench = mocker.Mock()
    prepared.workbench.model_dump.return_value = {"schema_version": 1, "mode": "generic_chat", "agent_mounts": []}
    confirmation = SimpleNamespace(action="accept", proposal_id="p")
    data, events = prep._turn_record(request, prepared, snapshot, {}, confirmation)
    assert data["automation"]["model_id"] == 23 and data["automation"]["confirmation_proposal_id"] == "p"
    assert data["workbench_update"]["expected_version"] == 5
    assert data["workbench_skill_root"] == {"agent_id": 7, "version_no": 3}
    assert events[0]["type"] == "workbench_config_resolved"
    resource.tools = []
    with pytest.raises(HTTPException) as unavailable:
        prep._turn_record(request, prepared, snapshot, {}, confirmation)
    assert unavailable.value.status_code == 422


@pytest.mark.parametrize("key", ["0", "03", "bad", "３"])
def test_debug_preferences_require_canonical_model_ids(key):
    with pytest.raises(debug.RunModelControlsError):
        debug._validate_debug_preferences(SimpleNamespace(model_parameter_preferences={key: {}}), ACTOR, {})


def test_debug_preferences_bind_tenant_profile(mocker):
    mocker.patch.object(debug, "get_model_by_model_id")
    mocker.patch.object(debug, "validate_selected_record")
    mocker.patch.object(debug, "model_service_references", return_value={})
    profile = mocker.patch.object(debug, "get_resolved_model_record")
    profile.return_value.identity.model_type = "llm"
    merge = mocker.patch.object(debug, "merge_runtime_parameters")
    request = SimpleNamespace(model_parameter_preferences={"3": {"top_p": 0.3}})
    debug._validate_debug_preferences(request, ACTOR, {"3": {"temperature": 1}})
    profile.assert_called_once_with(3, "tenant", registered_references={})
    merge.assert_called_once_with(profile.return_value, {"temperature": 1}, {"top_p": 0.3})
    profile.return_value = None
    with pytest.raises(debug.RunModelControlsError):
        debug._validate_debug_preferences(request, ACTOR, {})


@pytest.mark.parametrize("workbench", [False, True])
def test_debug_preview_uses_authorized_snapshot(mocker, workbench):
    run = payload(is_debug=True)
    request = debug.AgentRequest.model_validate(run.request)
    request.knowledge_scope = {}
    agent = {"name": "test"}
    mocker.patch.object(debug, "authorize_debug_version", return_value=agent)
    mocker.patch.object(debug, "build_evaluation_input")
    mocker.patch.object(debug, "PreparedEphemeralRun", side_effect=SimpleNamespace)
    info = ("resolved", {})
    mocker.patch.object(debug, "resolve_native_conversation_knowledge", return_value=info)
    mocker.patch.object(debug, "resolve_runtime_workbench_knowledge", return_value=info)
    if workbench:
        plan = SimpleNamespace(root=SimpleNamespace(identity=SimpleNamespace(agent_id=7, version_no=1),
                                                  published_snapshot=agent))
        request = request.model_copy(update={"entrypoint": "workbench", "workbench": SimpleNamespace(knowledge_scope={})})
        mocker.patch.object(debug, "resolve_runtime_workbench_plan", return_value=(request.workbench, plan))
        mocker.patch.object(debug, "read_shared_workbench_records", return_value=[])
    compile_snapshot = mocker.patch.object(debug, "compile_workbench_snapshot" if workbench else "compile_native_conversation_snapshot")
    compile_snapshot.return_value.model_dump.return_value = {}
    result = debug.compile_debug_snapshot(request, run, ACTOR)
    assert result.knowledge == "resolved" and result.payload.debug
    assert bool(result.payload.workbench_debug) == workbench
    assert bool(result.payload.native_knowledge) != workbench
    assert compile_snapshot.call_args.kwargs["knowledge"] == info


@pytest.mark.asyncio
@pytest.mark.parametrize("error,status", [
    (debug.SnapshotCompilationError("prepare", ValueError("private")), 422), (debug.WorkbenchError("denied", 403), 403),
    (debug.RunModelControlsError("model_controls_invalid"), 422),
])
async def test_debug_failure_mapping(mocker, error, status):
    mocker.patch.object(debug, "run_blocking", side_effect=error)
    with pytest.raises(HTTPException) as caught:
        await debug.prepare_debug_conversation(payload(is_debug=True), ACTOR)
    assert caught.value.status_code == status and "private" not in str(caught.value.detail)


@pytest.mark.parametrize("northbound", [False, True])
def test_saved_model_and_history_are_bound_before_compilation(mocker, northbound):
    run = payload(metadata={"x": 1})
    request = prep.AgentRequest.model_validate(run.request)
    reference = prep.AgentRunReference(conversation_id=3, run_id="a" * 32)
    history = mocker.patch.object(prep, "read_historical_context", return_value=[])
    mocker.patch.object(prep, "export_conversation_history", return_value=None)
    mocker.patch.object(prep, "read_northbound_input_history", return_value=[])
    mocker.patch.object(prep, "resolve_root_version", return_value=2)
    mocker.patch.object(prep, "search_agent_info_by_agent_id", return_value={"allow_chat_metadata": True})
    mocker.patch.object(prep, "build_evaluation_input")
    mocker.patch.object(prep, "prepare_runtime_monitoring_catalog", return_value=[])
    headers = mocker.patch.object(prep, "prepare_bound_mcp_header_metadata", return_value={"x": 1})
    compile_snapshot = mocker.patch.object(prep, "compile_native_conversation_snapshot")
    conversation = {"selected_model_id": 11, "model_parameter_preferences": {"11": {"top_p": 0.5}}}
    prep._compile_turn(run, request, reference, ACTOR, conversation=conversation, boundary=4,
                       confirmation=None, northbound=northbound)
    history.assert_called_once_with(3, None, "user", "tenant", before_message_index=4)
    assert compile_snapshot.call_args.kwargs["model_id"] == 11
    assert compile_snapshot.call_args.kwargs["model_parameter_preferences"] == conversation["model_parameter_preferences"]
    assert headers.called == northbound
    history.return_value = None
    with pytest.raises(prep.ForbiddenError):
        prep._compile_turn(run, request, reference, ACTOR, conversation=conversation, boundary=4,
                           confirmation=None, northbound=northbound)


@pytest.mark.parametrize("rejected_at", ["attachment", "workspace", None])
def test_shell_upload_preflight_only_uses_authorized_inputs(mocker, rejected_at):
    from runtime.agentos import shell_files, shell_session

    from infrastructure.object_storage.client import minio_client

    run = payload()
    request = prep.AgentRequest.model_validate(run.request)
    reference = prep.AgentRunReference(conversation_id=3, run_id="a" * 32)
    mocker.patch.object(prep, "read_historical_context", return_value=[])
    mocker.patch.object(prep, "export_conversation_history", return_value=None)
    mocker.patch.object(prep, "resolve_root_version", return_value=2)
    mocker.patch.object(prep, "search_agent_info_by_agent_id", return_value={"allow_chat_metadata": True})
    mocker.patch.object(prep, "prepare_runtime_monitoring_catalog", return_value=None)
    build = mocker.patch.object(prep, "build_evaluation_input")
    compile_turn = mocker.patch.object(prep, "compile_native_conversation_snapshot")
    mocker.patch.object(shell_session, "grant_for", return_value=True)
    plan = mocker.patch.object(shell_files, "plan_inputs")
    if rejected_at == "attachment":
        build.side_effect = PermissionError
    elif rejected_at == "workspace":
        plan.side_effect = PermissionError

    def prepare():
        return prep._compile_turn(run, request, reference, ACTOR, conversation={"model_id": 11},
                                  boundary=4, confirmation=None, northbound=False)

    if rejected_at:
        with pytest.raises(HTTPException) as exc:
            prepare()
        assert exc.value.status_code == 403
        assert exc.value.detail == {"code": "AGENTOS_ATTACHMENT_FORBIDDEN"}
    else:
        prepare()
    if rejected_at == "attachment":
        compile_turn.assert_not_called()
        plan.assert_not_called()
    else:
        plan.assert_called_once_with(compile_turn.return_value, ACTOR, minio_client, creating=True, preflight=True)
