# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise the production evaluation compiler through its AgentOS boundary."""

from permission.authorization import workbench_plan
import json
from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import Mock, AsyncMock

import pytest
from unittest.mock import PropertyMock
import pytest_asyncio
from fastapi import HTTPException
from agentos.errors import ConversationRunError
from starlette.responses import StreamingResponse

from contracts.agent.requests import AgentRequest, WorkbenchSessionConfig
from agentos.protocol import CompatibilityConversationRun, AgentRunReference, EvaluationAgentRun, PreparedAgentRun, PreparedEphemeralRun, PreparedEvaluationRun
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException, WorkbenchError
from agentos.settings import WorkbenchGenerationConfig
from contracts.knowledge.scope import ResolvedKnowledgeScope
from agentos.settings import ToolParamsRequest
from tools.snapshot.model_bindings import create_model_config_from_record, create_tenant_default_model_config
from agentos.identity import ServicePrincipal
from management.services.agent.runtime import client as runtime_client
from management.services.agent import workbench
from management.services.agent.preparation import compiler, evaluation_snapshot, run
from permission.authorization.grants import GrantAction, ResourceType
from test.common.local_agent_tools import create_local_tool
from nexent.core.concurrency import LanePolicy, ThreadManager
from runtime.agentos.prepared import evaluation as prepared_evaluation

from test.backend.app.test_agentos_prepared_evaluation import evaluation_payload, model_record
from test.backend.services.model_profile_helpers import stub_resolved_model_catalog


@pytest.fixture(autouse=True)
def native_run_grant(mocker):
    """The compiler tests stub the Agent grant; its own tests cover the denial."""
    return mocker.patch.object(evaluation_snapshot, "_require_agent_runnable")


@pytest.fixture(autouse=True)
def _prepared_evaluation_config_snapshot(prepared_evaluation_config_snapshot):
    return prepared_evaluation_config_snapshot


@pytest_asyncio.fixture
async def memory_read_manager(monkeypatch):
    from plugins.memory import io as memory_io

    manager = ThreadManager("memory-policy-test", {"memory-read": LanePolicy(
        name="memory-read", max_workers=1, max_queue_size=0, queue_timeout_seconds=0,
        cancel_grace_seconds=0, shutdown_grace_seconds=1,
    )})
    manager.start()
    monkeypatch.setattr(memory_io, "get_current_thread_manager", lambda: None)
    monkeypatch.setattr(memory_io, "get_default_thread_manager", lambda: manager)
    try:
        yield manager
    finally:
        await manager.shutdown(timeout=1)


@pytest.mark.parametrize("mode,level,accepted", [
    ("enabled", "local", True),
    ("enabled", "invalid", False),
    ("disabled", "docker", True),
    ("disabled", "local", False),
    ("restricted", "local", False),
])
def test_root_sandbox_policy_crosses_agentos_and_is_resolved_in_runtime(mocker, mode, level, accepted):
    from nexent.core.agents.contracts.config import AgentConfig
    from nexent.core.agents.sandbox.config import SandboxLevel

    record = model_record(model_id=11)
    model = create_model_config_from_record(record)
    policy = {"level": level, "auto_sync_outputs": False}
    agent = AgentConfig(
        agent_id=7, version_no=2, name="agent", description="", tools=[],
        model_name=model.cite_name, sandbox_policy=policy,
    )
    mocker.patch("tools.snapshot.models.get_model_records", return_value=[record])
    stub_resolved_model_catalog(mocker, record)
    mocker.patch.object(prepared_evaluation, "get_model_by_model_id", return_value=record)
    mocker.patch("contracts.constants.environment.NEXENT_SANDBOX_DEFAULT_LEVEL", "docker")
    mocker.patch("contracts.constants.environment.NEXENT_SANDBOX_ENABLED", True)
    mocker.patch("contracts.constants.environment.NEXENT_SANDBOX_PROVIDER", "docker")
    mocker.patch("contracts.constants.environment.NEXENT_SANDBOX_NETWORK_MODE", mode)
    mocker.patch("contracts.constants.environment.NEXENT_SANDBOX_NETWORK_DISABLED", mode != "enabled")
    exported = evaluation_snapshot.compile_snapshot(
        agent, [model], "query", None, tenant_id="tenant-a", conversation_id=None, language="en",
    )
    payload = PreparedEvaluationRun.model_validate_json(exported.model_dump_json())
    assert payload.resource.sandbox_policy == policy
    actor = ServicePrincipal("actor", "tenant-a")
    if not accepted:
        with pytest.raises(HTTPException) as rejected:
            prepared_evaluation.prepare_run_snapshot(payload, actor)
        assert (rejected.value.status_code, rejected.value.detail) == (422, {"code": "AGENTOS_RESOURCE_UNSUPPORTED"})
    else:
        info = prepared_evaluation.prepare_run_snapshot(payload, actor)
        assert info.sandbox_config.level is SandboxLevel(level)
        if mode == "disabled":
            assert info.sandbox_config.network_disabled
            assert info.sandbox_config.failure_policy == "error"
        assert info.agent_config.sandbox_policy == policy


@pytest.mark.parametrize("changed", [False, True])
def test_snapshot_pins_the_first_catalog_model_for_a_legacy_duplicate_alias(mocker, changed):
    first = model_record(model_id=11, model_name="first", api_key="first-private-key")
    second = model_record(model_id=12, model_name="second", api_key="second-private-key")
    records = [first, second]
    models = [create_model_config_from_record(record) for record in records]
    rows = list(reversed(records)) if changed else records
    stub_resolved_model_catalog(mocker, *rows)
    resource = SimpleNamespace(agent_id=7, version_no=2, model_alias="Evaluation")

    binding = evaluation_snapshot._export_model(models[0].cite_name, models, "tenant-a", resource, {})

    assert binding.model_id == 11
    assert "first-private-key" not in binding.model_dump_json()


@pytest.mark.parametrize("changed", [False, True])
def test_snapshot_keeps_catalog_model_identity_across_duplicate_reordering(mocker, changed):
    first = model_record(model_id=11, model_name="first")
    second = model_record(model_id=12, model_name="second")
    models = [create_model_config_from_record(record) for record in [first, second]]
    current = {**first, "update_time": "revision-2"} if changed else first
    mocker.patch("tools.snapshot.models.get_model_records", return_value=[second, current])
    stub_resolved_model_catalog(mocker, second, current)
    resource = SimpleNamespace(agent_id=7, version_no=2, model_alias="Evaluation")
    aliases = {"Evaluation": (11, "revision-1")}

    if changed:
        from nexent.core.agents.contracts.config import AgentConfig

        agent = AgentConfig(
            agent_id=7, version_no=2, name="agent", description="agent", model_name="Evaluation", tools=[],
        )
        with pytest.raises(HTTPException) as error:
            evaluation_snapshot.compile_snapshot(
                agent, models, "hello", None, tenant_id="tenant-a", conversation_id=None, language="en",
                catalog_model_versions=aliases,
            )
        assert error.value.status_code == 409
        assert error.value.detail == {"code": "MODEL_REVISION_MISMATCH"}
    else:
        binding = evaluation_snapshot._export_model(
            "Evaluation", models, "tenant-a", resource, {}, catalog_model_versions=aliases,
        )
        assert (binding.model_id, binding.revision) == (11, "revision-1")


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,child_ids", [
    ("generic_chat", []), ("single_agent_chat", [8]), ("multi_agent_chat", [9, 8]),
])
@pytest.mark.parametrize("scoped", [False, True])
@pytest.mark.parametrize("explicit_preferences", [False, True])
async def test_workbench_debug_runs_through_agentos(mocker, mode, child_ids, scoped, explicit_preferences):
    mounts = [{"agent_id": child_id, "version_no": 5} for child_id in child_ids]
    preferences = {"11": {"temperature": 0.4}} if explicit_preferences else {}
    request = AgentRequest(
        query="hello", is_debug=True, entrypoint="workbench",
        metadata={"project": "fixture"} if scoped else None,
        model_id=11 if explicit_preferences else None,
        model_parameter_preferences=preferences,
        workbench={
            "mode": mode, "agent_mounts": mounts,
            "knowledge_scope": {"local": {"mode": "disabled"}} if scoped else None,
        },
    )
    config = request.workbench
    root = workbench.RuntimeAgentIdentity("agent:7:v2", 7, 2, "workbench_main", "Workbench", "SYSTEM")
    children = tuple(
        workbench.RuntimeAgentIdentity(f"agent:{child_id}:v5", child_id, 5, f"agent_{child_id}_v5", "Child", "PERSISTED")
        for child_id in child_ids
    )
    plan = workbench.ResolvedAgentPlan(
        workbench_plan.PublishedRootDescriptor(root, {}), workbench.RootRuntimeOverlay(None, None, (), None), (),
        child_mounts=children,
    )
    resolve = mocker.patch.object(workbench, "resolve_runtime_workbench_plan", return_value=(config, plan))
    if scoped:
        from management.services.knowledge_base import mount, scope

        metadata_policy = mocker.patch(
            "infrastructure.rdb.agent_snapshot_records.search_agent_info_by_agent_id",
            return_value={"allow_chat_metadata": True},
        )
        mocker.patch.object(scope, "snapshot_runtime_knowledge_tree", return_value=[
            {"agent_id": 7, "tools": []}, {"agent_id": 8, "tools": []},
        ])
        mounted_tools = [{"name": "knowledge_base_search"}]
        mocker.patch.object(mount, "mount_knowledge_records", return_value=mounted_tools)
        knowledge = ResolvedKnowledgeScope(
            desired_scope=config.knowledge_scope.model_dump(mode="json"), tool_params=ToolParamsRequest(),
            local_disabled=True,
        )
        authorize_scope = mocker.patch.object(scope, "resolve_knowledge_scope", return_value=knowledge)
    raw = evaluation_payload()
    raw["resource"]["origin"] = "SYSTEM"
    if explicit_preferences:
        mocker.patch("management.services.model.run.controls.get_model_by_model_id", return_value=model_record(connect_status="available"))
        raw["models"]["llm"]["conversation_parameters"] = preferences["11"]
    if children:
        raw["models"]["additional_llms"] = [{"model_id": 11, "alias": "child_model", "revision": "revision-1"}]
        raw["resource"]["subagents"] = [
            {
                "agent_id": child.agent_id, "version_no": child.version_no, "name": child.invocation_name,
                "description": child.display_name, "invocation_name": child.invocation_name, "model_alias": "child_model",
                "prompt_templates": {"system_prompt": "Answer the query"},
            }
            for child in children
        ]
    compile_run = mocker.patch.object(run, "create_agent_run_info", return_value=PreparedEvaluationRun.model_validate(raw))
    mocker.patch.object(runtime_client, "ENABLE_AGENT_WORKBENCH", True)
    row = model_record()
    stub_resolved_model_catalog(mocker, row)
    mocker.patch("infrastructure.rdb.outlets.get_resolved_model_record",
                 return_value=create_model_config_from_record(row).resolved_profile)
    mocker.patch.object(prepared_evaluation, "get_model_by_model_id", return_value=row)
    mocker.patch("contracts.constants.environment.NEXENT_SANDBOX_DEFAULT_LEVEL", "local")

    async def events():
        yield b'data: {"type":"final_answer","content":"answer"}\n\n'

    client = mocker.patch.object(runtime_client, "_agentos_client").return_value
    client.run_ephemeral = AsyncMock(return_value=StreamingResponse(events()))
    client.run_conversation = AsyncMock()
    result = await runtime_client.forward_conversation_run(
        CompatibilityConversationRun(request=request.model_dump(mode="json")), "actor", "tenant-a",
    )
    client.run_conversation.assert_not_awaited()
    resolve.assert_called_once_with(config, ServicePrincipal("actor", "tenant-a"), is_debug=True)
    options = compile_run.await_args.kwargs
    assert options["prepared_workbench"].plan == plan
    assert options["override_version_no"] == 2
    assert options["model_parameter_preferences"] == preferences
    assert options["runtime_sub_agent_mounts"] == [asdict(child) for child in children]
    if scoped:
        metadata_policy.assert_called_once_with(7, "tenant-a", 2)
        authorize_scope.assert_called_once_with(
            scope=config.knowledge_scope, agent_id=7, tenant_id="tenant-a", user_id="actor", version_no=2,
            is_debug=True, request_tool_params=None, runtime_agent_tree=[{"agent_id": 7, "tools": mounted_tools}],
        )
        assert options["runtime_knowledge_tools"] == mounted_tools
        assert options["tool_params"] is knowledge.tool_params
    snapshot = client.run_ephemeral.await_args.args[0]
    info = prepared_evaluation.prepare_run_snapshot(snapshot, ServicePrincipal("actor", "tenant-a"))
    assert info.conversation_id is None
    assert info.runtime_metadata == ({"project": "fixture"} if scoped else {})
    assert info.runtime_metadata_version is None
    expected = 0.4 if explicit_preferences else create_model_config_from_record(row).temperature
    assert info.model_config_list[0].resolved_profile.parameter_values["temperature"] == expected
    assert [(child.agent_id, child.version_no, child.model_name) for child in info.agent_config.worker_agents] == [
        (child_id, 5, "child_model") for child_id in child_ids
    ]
    frames = [json.loads(frame.removeprefix(b"data: ")) async for frame in result.body_iterator]
    assert frames[0] == {"type": "workbench_config_resolved", "content": {
        "config_version": 0, "schema_version": config.schema_version, "mode": mode,
        "agent_mounts": [mount.model_dump(mode="json") for mount in config.agent_mounts],
    }}
    assert [frame["type"] for frame in frames] == (
        ["workbench_config_resolved", "knowledge_scope_resolved", "final_answer"] if scoped
        else ["workbench_config_resolved", "final_answer"]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["skill_create", "agent_create"])
async def test_workbench_debug_rejects_creation_modes_without_dispatch(mocker, mode):
    mocker.patch.object(runtime_client, "ENABLE_AGENT_WORKBENCH", True)
    client = mocker.patch.object(runtime_client, "_agentos_client").return_value
    payload = CompatibilityConversationRun(request={
        "query": "hello", "is_debug": True, "entrypoint": "workbench", "workbench": {"mode": mode},
    })

    with pytest.raises(ConversationRunError) as rejected:
        await runtime_client.forward_conversation_run(payload, "actor", "tenant-a")

    assert (rejected.value.status_code, rejected.value.detail) == (
        422, {"code": "WORKBENCH_MODE_RESOURCE_CONFLICT"},
    )
    client.run_ephemeral.assert_not_called()
    client.run_conversation.assert_not_called()


@pytest.mark.asyncio
async def test_workbench_debug_denies_mount_without_dispatch(mocker):
    mocker.patch.object(runtime_client, "ENABLE_AGENT_WORKBENCH", True)
    mocker.patch.object(workbench, "resolve_runtime_workbench_plan", side_effect=WorkbenchError("AGENT_NOT_RUNNABLE", 403))
    client = mocker.patch.object(runtime_client, "_agentos_client").return_value
    payload = CompatibilityConversationRun(request={
        "query": "hello", "is_debug": True, "entrypoint": "workbench",
        "workbench": {"mode": "single_agent_chat", "agent_mounts": [{"agent_id": 8, "version_no": 5}]},
    })

    with pytest.raises(ConversationRunError) as denied:
        await runtime_client.forward_conversation_run(payload, "actor", "tenant-a")

    assert denied.value.status_code == 403
    assert denied.value.detail == {"code": "AGENT_NOT_RUNNABLE"}
    client.run_ephemeral.assert_not_called()
    client.run_conversation.assert_not_called()


@pytest.mark.asyncio
async def test_workbench_debug_checks_root_metadata_policy_before_dispatch(mocker):
    mocker.patch.object(runtime_client, "ENABLE_AGENT_WORKBENCH", True)
    root = workbench.RuntimeAgentIdentity("agent:7:v2", 7, 2, "workbench_main", "Workbench", "SYSTEM")
    plan = workbench.ResolvedAgentPlan(
        workbench_plan.PublishedRootDescriptor(root, {}), workbench.RootRuntimeOverlay(None, None, (), None), (),
    )
    config = WorkbenchSessionConfig(mode="generic_chat")
    mocker.patch.object(workbench, "resolve_runtime_workbench_plan", return_value=(config, plan))
    policy = mocker.patch(
        "infrastructure.rdb.agent_snapshot_records.search_agent_info_by_agent_id", return_value={"allow_chat_metadata": False},
    )
    compile_run = mocker.patch.object(run, "create_agent_run_info")
    client = mocker.patch.object(runtime_client, "_agentos_client").return_value
    payload = CompatibilityConversationRun(request={
        "query": "hello", "is_debug": True, "entrypoint": "workbench", "agent_id": 999,
        "metadata": {}, "workbench": config.model_dump(mode="json"),
    })

    with pytest.raises(AppException) as denied:
        await runtime_client.forward_conversation_run(payload, "actor", "tenant-a")

    assert denied.value.error_code == ErrorCode.CHAT_METADATA_NOT_ALLOWED
    policy.assert_called_once_with(7, "tenant-a", 2)
    compile_run.assert_not_called()
    client.run_ephemeral.assert_not_called()
    client.run_conversation.assert_not_called()






@pytest.mark.asyncio
@pytest.mark.parametrize(("kind", "persisted_parameters"), [
    (kind, persisted_parameters)
    for kind in ("evaluation", "ordinary", "clarification", "saved_preferences", "saved_preferences_clear", "planning",
                 "default", "new", "automation_entry", "metadata", "clear_metadata", "first_metadata", "metadata_denied",
                 "metadata_conflict", "northbound_metadata", "workbench", "workbench_scope", "workbench_preferences",
                 "workbench_preferences_clear",
                 "workbench_metadata", "workbench_first_metadata", "workbench_metadata_denied", "a2a", "debug_planning")
    for persisted_parameters in (False, True)
] + [("a2a_default_model", False)])
async def test_production_compiler_routes_root_and_child_parallel_executor_to_runtime(
    mocker, native_run_grant, persisted_parameters, kind,
):
    legacy_default = kind == "a2a_default_model"
    if legacy_default:
        kind = "a2a"
    debug_planning = kind == "debug_planning"
    planning = kind == "planning" or debug_planning
    new = kind in {"new", "automation_entry", "first_metadata", "workbench_first_metadata"}
    use_workbench = kind.startswith("workbench")
    workbench_metadata = use_workbench and "metadata" in kind
    redis = object()
    get_redis = PropertyMock(return_value=redis)
    mocker.patch.object(prepared_evaluation, "runtime_state_service", type(
        "RuntimeState", (), {"enabled": True, "client": get_redis},
    )())
    record = model_record(model_id=11, connect_status="available")
    model = create_model_config_from_record(record)
    mocker.patch("infrastructure.rdb.outlets.get_resolved_model_record", return_value=model.resolved_profile)
    if legacy_default:
        model = create_tenant_default_model_config(record, "main_model", include_logprobs=True)
        mocker.patch("tools.snapshot.models.get_bound_model", return_value=record)
        mocker.patch.object(compiler.tenant_config_manager, "get_model_config", return_value=record)

    agent_model_overrides = {"11": {"parameter_values": {"temperature": 0.2}}}

    def read_agent(agent_id, **kwargs):
        agent = {"name": f"agent_{agent_id}", "description": "Test agent", "model_ids": [] if legacy_default else [11]}
        if persisted_parameters and agent_id == 7:
            agent["model_params_override"] = agent_model_overrides
        return agent

    mocker.patch.object(compiler, "search_agent_info_by_agent_id", side_effect=read_agent)
    mocker.patch.object(run, "search_agent_info_by_agent_id", side_effect=read_agent)
    mocker.patch.object(compiler, "query_sub_agent_relations", side_effect=lambda main_agent_id, **kwargs: (
        [{"selected_agent_id": 8, "selected_agent_version_no": 5}] if main_agent_id == 7 and not use_workbench else []
    ))
    mocker.patch.object(compiler, "resolve_sub_agent_version_no", return_value=5)
    mocker.patch.object(compiler, "_get_external_a2a_agents", return_value=[])
    compile_tools = mocker.patch.object(compiler, "create_tool_config_list", return_value=[])
    compile_builtin_tools = mocker.patch.object(compiler, "_get_skill_script_tools", wraps=compiler._get_skill_script_tools)
    mocker.patch.object(compiler, "get_model_by_model_id", return_value=record)
    mocker.patch.object(compiler, "_resolve_context_budget", return_value=None)
    mocker.patch.object(compiler, "read_tenant_context_policy", return_value=None)
    mocker.patch.object(compiler, "build_memory_context", return_value=SimpleNamespace(
        user_config=SimpleNamespace(memory_switch=False),
    ))
    mocker.patch("management.services.skill.service.SkillService.get_enabled_skills_for_agent", return_value=[])
    mocker.patch.object(compiler, "get_config_snapshot", return_value={"RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS": 37.25})
    mocker.patch.object(run, "_ensure_agent_reasoning_snapshot")
    mocker.patch.object(run, "load_agent_model_catalog", return_value=[model])
    if persisted_parameters:
        mocker.patch.object(run, "get_model_by_model_id", return_value=record)
    mocker.patch("tools.snapshot.models.get_model_records", return_value=[] if legacy_default else [record])
    mocker.patch.object(prepared_evaluation, "get_model_by_model_id", return_value=record)
    stub_resolved_model_catalog(mocker, record)

    def read_overrides(agent_id, version_no, tenant_id):
        assert tenant_id == "tenant-a"
        return agent_model_overrides if persisted_parameters and agent_id == 7 else {}

    mocker.patch("tools.snapshot.models.read_agent_model_overrides", side_effect=read_overrides)
    mocker.patch("runtime.model.parameters.read_agent_model_overrides", side_effect=read_overrides)
    mocker.patch("contracts.constants.environment.NEXENT_SANDBOX_DEFAULT_LEVEL", "local")
    mocker.patch("contracts.constants.environment.JWT_SECRET", "synthetic-compiler-signing-key")
    client = AsyncMock()
    mocker.patch.object(runtime_client, "_agentos_client", return_value=client)

    user, tenant = "user-a", "tenant-a"
    if kind not in {"evaluation", "a2a", "debug_planning"}:
        mocker.patch.object(run, "query_current_version_no", return_value=2)
        read_conversation = mocker.patch.object(evaluation_snapshot, "get_conversation", return_value={
            "runtime_metadata": {"project": "test"},
            "runtime_metadata_version": 4,
        })
        mocker.patch.object(evaluation_snapshot, "get_memory_switch", return_value=False)
        read_history = mocker.patch.object(evaluation_snapshot, "get_historical_context", return_value={
            "history_summary": {"unit_id": 51, "summary": {"markdown": "earlier"}, "covered_through_message_id": 20},
            "conversation_turns": [{"user_message": "previous query", "assistant_final_answer": "previous answer",
                                    "user_message_id": 21, "assistant_message_id": 22, "attachments": None}],
        })
        reference = AgentRunReference(conversation_id=42, run_id="a" * 32)
        metadata = None
        if kind in {"metadata", "first_metadata", "metadata_denied", "metadata_conflict", "northbound_metadata"} or workbench_metadata:
            metadata = {"project": "replacement"}
        elif kind == "clear_metadata":
            metadata = {}
        clarification = {
            "form": {"schema_version": 1, "questions": [{"id": "goal", "type": "text", "title": "Original form"}]},
            "answers": [{"questionId": "goal", "value": "hello"}],
        } if kind == "clarification" else None
        request = AgentRequest(
            query="hello", agent_id=7, conversation_id=42, clarification_response=clarification,
            entrypoint="automation" if kind == "automation_entry" else None,
            enable_automation_tool=kind in {"default", "new", "automation_entry"}, enable_plan=planning, metadata=metadata,
        )
        conversation_preferences = {}
        if kind in {"saved_preferences", "workbench_preferences"}:
            conversation_preferences = {"11": {"temperature": 0.4}}
        elif kind in {"saved_preferences_clear", "workbench_preferences_clear"}:
            conversation_preferences = {"11": {"temperature": None}}
        if conversation_preferences:
            request.version_no = 2
            read_conversation.return_value.update(
                selected_model_id=11, model_parameter_preferences=conversation_preferences,
            )
            mocker.patch("infrastructure.rdb.agent_snapshot_records.search_agent_info_by_agent_id", side_effect=read_agent)
            mocker.patch("management.services.model.run.controls.get_model_by_model_id", return_value=record)
            mocker.patch.object(run, "get_model_by_model_id", return_value=record)
        if kind == "clear_metadata":
            request.version_no = 2
        if kind == "metadata_conflict":
            request.expected_metadata_version = 3
        if kind == "first_metadata":
            request.expected_metadata_version = 99
        options = {}
        if use_workbench:
            knowledge = None
            knowledge_scope = {"local": {"mode": "disabled"}} if kind == "workbench_scope" else None
            config = WorkbenchSessionConfig(
                mode="single_agent_chat", agent_mounts=[{"agent_id": 8, "version_no": 5}],
                knowledge_scope=knowledge_scope,
            )
            if knowledge_scope is not None:
                knowledge = ResolvedKnowledgeScope(
                    desired_scope=config.knowledge_scope.model_dump(mode="json"), tool_params=ToolParamsRequest(),
                    local_disabled=True,
                )
                request.knowledge_scope = config.knowledge_scope
                read_conversation.return_value["knowledge_scope"] = knowledge.desired_scope
            root = workbench.RuntimeAgentIdentity("agent:7:v2", 7, 2, "workbench_main", "Workbench", "SYSTEM")
            child = workbench.RuntimeAgentIdentity("agent:8:v5", 8, 5, "agent_8_v5", "Child", "PERSISTED")
            plan = workbench.ResolvedAgentPlan(
                workbench_plan.PublishedRootDescriptor(root, {}), workbench.RootRuntimeOverlay(None, None, (), None), (),
                child_mounts=(child,),
            )
            request.entrypoint = "workbench"
            options["workbench"] = workbench.PreparedWorkbench(
                config, plan, 0 if new else 3, 1 if new else 4,
                knowledge=knowledge, knowledge_tools=[] if knowledge is not None else None,
            )
        if metadata is not None:
            permission = mocker.patch(
                "infrastructure.rdb.agent_snapshot_records.search_agent_info_by_agent_id",
                return_value={"allow_chat_metadata": kind not in {"workbench_metadata_denied", "metadata_denied", "northbound_metadata"}},
            )
        if kind in {"workbench_metadata_denied", "metadata_denied"}:
            from contracts.errors.codes import ErrorCode
            from contracts.errors.exceptions import AppException

            with pytest.raises(AppException) as error:
                await evaluation_snapshot.prepare_conversation_snapshot(request, reference, user, tenant, **options)
            assert error.value.error_code == ErrorCode.CHAT_METADATA_NOT_ALLOWED
            permission.assert_called_once_with(7, tenant, 2 if use_workbench else 0)
            compile_tools.assert_not_awaited()
            return
        if kind == "metadata_conflict":
            from contracts.errors.exceptions import RuntimeMetadataVersionConflict

            with pytest.raises(RuntimeMetadataVersionConflict) as error:
                await evaluation_snapshot.prepare_conversation_snapshot(request, reference, user, tenant)
            assert error.value.current_version == 4
            permission.assert_called_once_with(7, tenant, 0)
            compile_tools.assert_not_awaited()
            return
        prepared = await evaluation_snapshot.prepare_conversation_snapshot(
            request, reference, user, tenant, language="en", timezone="Asia/Shanghai", **options,
            **({"metadata_from_northbound": True} if kind == "northbound_metadata" else {}),
            **({"new_conversation": True} if new else {"current_user_message_id": 23}),
        )
        assert isinstance(prepared, PreparedAgentRun)
        assert (prepared.run_id, prepared.conversation_id, prepared.resource.version_no) == (reference.run_id, 42, 2)
        assert prepared.input.query != "hello" and "hello" in prepared.input.query
        if clarification is not None:
            assert "Original form" not in prepared.model_dump_json()
        payload = PreparedAgentRun.model_validate_json(prepared.model_dump_json())
        assert payload.automation_proposal_only is (True if kind == "automation_entry" else None)
        info = prepared_evaluation.prepare_run_snapshot(payload, ServicePrincipal(user, tenant))
        if conversation_preferences:
            assert payload.models.llm.conversation_parameters == conversation_preferences["11"]
            assert info.agent_config.model_name != info.agent_config.worker_agents[0].model_name
            expected_temperature = conversation_preferences["11"]["temperature"]
            if expected_temperature is None:
                expected_temperature = (
                    agent_model_overrides["11"]["parameter_values"]["temperature"]
                    if persisted_parameters else model.temperature
                )
            assert info.model_config_list[0].resolved_profile.parameter_values.get("temperature") == expected_temperature
            assert info.model_config_list[1].resolved_profile.parameter_values.get("temperature") == model.temperature
        if use_workbench:
            root_tools = [call for call in compile_tools.await_args_list if call.args[0] == 7]
            assert root_tools[0].kwargs["runtime_skill_snapshot"] == []
            if kind == "workbench_scope":
                assert root_tools[0].kwargs["runtime_knowledge_tools"] == []
                assert next(call for call in compile_tools.await_args_list if call.args[0] == 8).kwargs[
                    "runtime_knowledge_tools"
                ] is None
            assert payload.workbench_config_version == (1 if new else 4)
            if workbench_metadata:
                permission.assert_called_once_with(7, tenant, 2)
            assert info.agent_config.invocation_name == "workbench_main"
            assert info.agent_config.worker_agents[0].invocation_name == "agent_8_v5"
        if metadata is not None and not use_workbench:
            if kind == "northbound_metadata":
                permission.assert_not_called()
            else:
                permission.assert_called_once_with(7, tenant, request.version_no or 0)
        if new:
            read_conversation.assert_not_called()
            read_history.assert_not_called()
            assert info.runtime_metadata == (metadata or {})
            assert info.runtime_metadata_version == (1 if metadata is not None else 0)
            assert prepared.historical_context is None
        else:
            assert info.runtime_metadata == ({"project": "test"} if metadata is None else metadata)
            assert info.runtime_metadata_version == (4 if metadata is None else 5)
            read_history.assert_called_once_with(42, 23, user, tenant)
            assert [item.id for item in info.context_input.items][-2:] == ["history_summary:51", "conversation_turn:21:22"]
    elif debug_planning:
        from permission.authorization import agent_debug as authorization

        authorize = mocker.patch.object(authorization, "authorize_debug_version", return_value={})
        mocker.patch("management.services.model.run.controls.preflight_turn_controls")
        request = AgentRequest(
            agent_id=7, is_debug=True, enable_plan=True, query="hello",
            history=[{"role": "system", "content": "ignored client history"}],
        )
        response = await runtime_client.forward_conversation_run(
            CompatibilityConversationRun(request=request.model_dump()), user, tenant,
        )
        client.run_conversation.assert_not_awaited()
        prepared, sent_user, sent_tenant = client.run_ephemeral.await_args.args
        assert response is client.run_ephemeral.return_value
        assert (sent_user, sent_tenant) == (user, tenant)
        authorize.assert_called_once_with(7, 0, user, tenant)
        payload = PreparedEphemeralRun.model_validate_json(prepared.model_dump_json())
        assert payload.input.history == []
        info = prepared_evaluation.prepare_run_snapshot(payload, ServicePrincipal(user, tenant))
        assert payload.debug is True and info.conversation_id is None and "conversation_id" not in payload.model_dump()
    elif kind == "a2a":
        lookup = mocker.patch(
            "infrastructure.rdb.agent_snapshot_records.search_agent_info_by_agent_id",
            return_value={"allow_chat_metadata": True},
        )
        request = AgentRequest(
            agent_id=7, version_no=2, query="hello", is_debug=True, metadata={"ticket": "42"},
            history=[
                {"role": "system", "content": "ignored client history"},
                {"role": "user", "content": "earlier"},
                {"role": "tool", "content": "ignored tool result"},
                {"role": "assistant", "content": "answer"},
            ],
        )
        prepared = await evaluation_snapshot.prepare_a2a_snapshot(request, user, tenant)
        lookup.assert_called_once_with(7, tenant, 2)
        payload = PreparedEphemeralRun.model_validate_json(prepared.model_dump_json())
        info = prepared_evaluation.prepare_run_snapshot(payload, ServicePrincipal(user, tenant))
        assert "conversation_id" not in payload.model_dump()
        assert info.conversation_id is None and info.workspace_run_id == payload.run_id
        assert info.runtime_metadata == {"ticket": "42"}
        assert [(item.role, item.content) for item in payload.input.history] == [
            ("user", "earlier"), ("assistant", "answer"),
        ]
        if legacy_default:
            assert payload.models.llm.model_id == 11
            assert payload.models.llm.tenant_default_profile == "logprobs"
            assert info.model_config_list[0] == model
    else:
        case = EvaluationAgentRun(agent_id=7, version_no=2, query="hello", conversation_id=-42)
        assert await runtime_client.forward_evaluation_case(case, user, tenant) is client.run_prepared_evaluation.return_value
        client.run_evaluation_case.assert_not_called()
        prepared, sent_user, sent_tenant = client.run_prepared_evaluation.await_args.args
        assert (sent_user, sent_tenant) == (user, tenant)
        payload = PreparedEvaluationRun.model_validate_json(prepared.model_dump_json())
        info = prepared_evaluation.prepare_evaluation_run(payload, ServicePrincipal(user, tenant))

    if kind == "evaluation" or (kind not in {"a2a", "debug_planning"} and not use_workbench):
        # A native run is authorized by the Agent grant before anything is compiled.
        native_run_grant.assert_called_once_with(7, tenant, 2 if kind == "evaluation" else request.version_no, user)
    else:
        # Workbench runs are authorized with their mounts, A2A is a publication and debug is authorized separately.
        native_run_grant.assert_not_called()
    assert [call.kwargs["portable_evaluation"] for call in compile_tools.await_args_list] == [True, True]
    assert compile_builtin_tools.call_count == 2
    assert all(call.kwargs["runtime_file_context"] is None for call in compile_builtin_tools.call_args_list)
    assert prepared.resource.subagents[0].version_no == 5
    assert info.agent_config.enable_planning is planning
    if planning:
        assert info.local_tool_context is not None
        bound_plans = [tool for tool in info.agent_config.tools if tool.name in {"create_plan", "update_plan"}]
        assert len(bound_plans) == 2 and all(tool.source == "langchain" for tool in bound_plans)
        assert "local_tool_context" not in info.model_dump()
        if debug_planning:
            get_redis.assert_not_called()
            assert info.redis_client is None
        else:
            get_redis.assert_called_once_with()
            assert info.redis_client is None
            assert info.local_tool_context.plan_repo._redis is redis
        bindings = [tool for tool in prepared.resource.tools if tool.tool_id in ("create_plan", "update_plan")]
        assert [tool.tool_id for tool in bindings] == ["create_plan", "update_plan"]
        assert all(tool.version == "1" and not tool.parameters and tool.credential_ref is None for tool in bindings)
    else:
        get_redis.assert_not_called()
    encoded = prepared.model_dump_json()
    assert record["api_key"] not in encoded
    assert payload.models.llm.agent_parameters == (agent_model_overrides["11"] if persisted_parameters else None)
    if persisted_parameters and not payload.models.llm.conversation_parameters:
        assert info.model_config_list[0].resolved_profile.parameter_values["temperature"] == 0.2
    manager = ThreadManager(
        service_name="evaluation-test",
        lane_policies={"model-tool-io": LanePolicy(
            name="model-tool-io", max_workers=2, max_queue_size=0, queue_timeout_seconds=0,
            cancel_grace_seconds=1, shutdown_grace_seconds=1,
        )},
    )
    mocker.patch("nexent.core.tools.parallel_executor.get_current_thread_manager", return_value=manager)
    def echo(value):
        return value.upper()

    manager.start()
    try:
        for agent in [info.agent_config, *info.agent_config.worker_agents]:
            expected = ["parallel_executor", "download_from_s3", "upload_to_s3"]
            if kind in {"default", "new", "automation_entry"} and agent is info.agent_config:
                expected.insert(1, "create_scheduled_task_proposal")
                tool = next(tool for tool in agent.tools if tool.name == "create_scheduled_task_proposal")
                assert callable(tool.metadata["create_proposal"])
                assert "create_proposal" not in encoded
            if planning and agent is info.agent_config:
                expected.extend(["create_plan", "update_plan"])
                from nexent.core.agents.resources.tools import ToolResources
                tools = [ToolResources.create_langchain_tool(SimpleNamespace(), item) for item in agent.tools[-2:]]
                assert [tool.name for tool in tools] == expected[-2:]
            assert [tool.name for tool in agent.tools] == expected
            config = agent.tools[0]
            tool = create_local_tool(config)
            assert tool.default_timeout_seconds == 37.25
            assert tool.inputs["timeout"]["default"] == 37.25
            assert tool.forward([(echo, {"value": "answer"})]) == ["ANSWER"]
    finally:
        await manager.shutdown(timeout=2)


@pytest.mark.parametrize("value", [0, True, "37", -1.5, float("inf"), float("nan")])
def test_parallel_executor_rejects_nonpositive_or_coerced_timeout(mocker, value):
    payload = evaluation_payload()
    payload["resource"]["tools"] = [{
        "tool_id": "parallel_executor", "version": "1", "parameters": {"default_timeout_seconds": value},
    }]
    load_model = mocker.patch.object(prepared_evaluation, "get_model_by_model_id")
    with pytest.raises(HTTPException) as error:
        prepared_evaluation.prepare_evaluation_run(
            PreparedEvaluationRun.model_validate(payload), ServicePrincipal("user-a", "tenant-a"),
        )
    assert error.value.status_code == 422
    load_model.assert_not_called()


@pytest.mark.asyncio
async def test_prepared_conversation_scope_is_checked_before_compilation(mocker):
    from contracts.errors.exceptions import ForbiddenError

    read = mocker.patch.object(evaluation_snapshot, "get_conversation", return_value=None)
    resolve_scope = mocker.patch.object(evaluation_snapshot, "prepare_native_knowledge")
    compile_run = mocker.patch.object(run, "create_agent_run_info")
    reference = AgentRunReference(conversation_id=42, run_id="a" * 32)
    request = AgentRequest(query="hello", agent_id=7, conversation_id=42, enable_automation_tool=False)

    with pytest.raises(ForbiddenError):
        await evaluation_snapshot.prepare_conversation_snapshot(request, reference, "actor", "foreign")
    read.assert_called_once_with(42, user_id="actor", tenant_id="foreign")
    resolve_scope.assert_not_called()
    compile_run.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [False, True])
async def test_prepared_conversation_preserves_memory_without_knowledge_scope(mocker, memory_read_manager, enabled):
    mocker.patch.object(evaluation_snapshot, "get_conversation", return_value={})
    memory = mocker.patch.object(evaluation_snapshot, "get_memory_switch", return_value=enabled)
    compile_run = mocker.patch.object(run, "create_agent_run_info")
    reference = AgentRunReference(conversation_id=42, run_id="a" * 32)
    request = AgentRequest(query="hello", agent_id=7, conversation_id=42, enable_automation_tool=False)

    assert await evaluation_snapshot.prepare_conversation_snapshot(
        request, reference, "actor", "tenant",
    ) is compile_run.return_value
    memory.assert_called_once_with("actor")
    assert compile_run.await_args.kwargs["allow_memory_search"] is enabled
    assert compile_run.await_args.kwargs["prepared_conversation"].memory_enabled is (True if enabled else None)


@pytest.mark.asyncio
async def test_prepared_conversation_reauthorizes_saved_knowledge_before_compilation(mocker):
    from management.services.knowledge_base import scope

    saved = {"local": {"mode": "override", "knowledge_ids": ["7", "8"]}, "aidp": {"mode": "disabled"}}
    mocker.patch.object(evaluation_snapshot, "get_conversation", return_value={"knowledge_scope": saved})
    mocker.patch.object(evaluation_snapshot, "get_memory_switch", return_value=False)
    tree = mocker.patch.object(scope, "snapshot_runtime_knowledge_tree", return_value=[{
        "agent_id": 7, "version_no": 3, "agent_name": "root",
        "tools": [{"class_name": "KnowledgeBaseSearchTool", "name": "knowledge_base_search", "source": "local"}],
    }])
    mocker.patch.object(scope, "get_knowledge_info_by_ids_and_tenant", return_value=[
        {"knowledge_id": 7, "index_name": "kb-allowed", "knowledge_name": "Allowed"},
        {"knowledge_id": 8, "index_name": "kb-revoked", "knowledge_name": "Revoked"},
    ])
    permissions = mocker.patch.object(scope.ElasticSearchService, "filter_accessible_indices", return_value=["kb-allowed"])
    compile_run = mocker.patch.object(run, "create_agent_run_info")
    reference = AgentRunReference(conversation_id=42, run_id="a" * 32)
    request = AgentRequest(query="hello", agent_id=7, version_no=3, conversation_id=42, enable_automation_tool=False)

    assert await evaluation_snapshot.prepare_conversation_snapshot(
        request, reference, "actor", "tenant",
    ) is compile_run.return_value
    tree.assert_called_once_with(7, "tenant", 3)
    permissions.assert_called_once_with(["kb-allowed", "kb-revoked"], user_id="actor", tenant_id="tenant")
    options = compile_run.await_args.kwargs
    assert options["prepared_conversation"].native_knowledge is True
    assert options["override_version_no"] == 3
    assert options["authorized_knowledge_tools"] == {(7, 3): {"knowledge_base_search": {"index_names": ["kb-allowed"]}}}
    assert options["runtime_knowledge_context"]["scope"]["local_display_names"] == ["Allowed"]


@pytest.mark.asyncio
async def test_prepared_conversation_cannot_export_unowned_message_boundary(mocker):
    from contracts.errors.exceptions import ForbiddenError

    mocker.patch.object(evaluation_snapshot, "get_conversation", return_value={})
    mocker.patch.object(evaluation_snapshot, "get_memory_switch", return_value=False)
    read_history = mocker.patch.object(evaluation_snapshot, "get_historical_context", return_value=None)
    compile_run = mocker.patch.object(run, "create_agent_run_info")
    reference = AgentRunReference(conversation_id=42, run_id="a" * 32)
    request = AgentRequest(query="hello", agent_id=7, conversation_id=42, enable_automation_tool=False)

    with pytest.raises(ForbiddenError, match="history boundary"):
        await evaluation_snapshot.prepare_conversation_snapshot(
            request, reference, "actor", "tenant", current_user_message_id=99,
        )
    read_history.assert_called_once_with(42, 99, "actor", "tenant")
    compile_run.assert_not_called()


@pytest.mark.parametrize("records", [
    [],
    [
        {"record_type": "tool_result", "content": "42", "tool_call_id": "call-1", "invocation_id": "parent"},
        {"record_type": "execution_logs", "content": None, "tool_call_id": None, "invocation_id": None},
    ],
])
def test_prepared_conversation_preserves_authorized_execution_history(records):
    from agentos.protocol import PreparedConversationHistory

    turn = {"user_message": "request", "assistant_final_answer": "answer",
            "user_message_id": 21, "assistant_message_id": 22}
    if records:
        turn["execution_records"] = records
    history = evaluation_snapshot._prepare_conversation_history(
        {"conversation_turns": [turn]}, "actor", "tenant",
    )
    payload = PreparedConversationHistory.model_validate_json(history.model_dump_json())
    restored = prepared_evaluation._restore_conversation_history(payload, ServicePrincipal("actor", "tenant"))
    assert restored["conversation_turns"][0].get("execution_records", []) == [
        {"unit_index": None, "execution_event": None} | record for record in records
    ]


def test_prepared_conversation_keeps_authorized_tool_records_across_runtime_boundary():
    records = [{
        "record_type": "execution_logs", "content": "Actual result 2603", "unit_index": 7,
        "tool_call_id": "call-1", "invocation_id": None,
    }]
    history = {"conversation_turns": [{
        "user_message": "Calculate", "assistant_final_answer": "The result is 2603",
        "user_message_id": 21, "assistant_message_id": 22, "execution_records": records,
    }]}

    prepared = evaluation_snapshot._prepare_conversation_history(history, "actor", "tenant")
    restored = prepared_evaluation._restore_conversation_history(prepared, ServicePrincipal("actor", "tenant"))

    assert restored["conversation_turns"][0]["execution_records"] == [
        record | {"execution_event": None} for record in records
    ]


def test_prepared_conversation_rejects_foreign_history_attachment():
    from agentos.protocol import PreparedConversationHistory
    from contracts.constants.environment import MINIO_DEFAULT_BUCKET

    turn = {"user_message": "request", "assistant_final_answer": "answer",
            "user_message_id": 21, "assistant_message_id": 22}
    attachment = {"name": "report", "url": f"s3://{MINIO_DEFAULT_BUCKET or 'nexent'}/attachments/other/report"}
    with pytest.raises(PermissionError):
        evaluation_snapshot._prepare_conversation_history(
            {"conversation_turns": [turn | {"attachments": [attachment]}]}, "actor", "tenant",
        )

    context = PreparedConversationHistory(conversation_turns=[turn | {"attachment_refs": [attachment]}])
    with pytest.raises(HTTPException) as error:
        prepared_evaluation._restore_conversation_history(context, ServicePrincipal("actor", "tenant"))
    assert error.value.status_code == 403


def test_prepared_conversation_keeps_persisted_execution_records():
    """Regression: the repository attaches execution_records, so the contract must allow them.

    The projection emits read-only evidence for completed turns and the SDK renders it as
    reference data. A contract without that field rejected the whole snapshot and turned
    every follow-up message into a 500.
    """
    from agentos.protocol import PreparedConversationHistory
    from agentos.protocol import PreparedHistoryExecutionRecord

    turn = {
        "user_message": "previous request", "assistant_final_answer": "previous answer",
        "user_message_id": 21, "assistant_message_id": 22, "attachments": None,
        "execution_records": [
            {"record_type": "tool", "content": '{"tool_name":"lookup"}',
             "tool_call_id": "call-1", "invocation_id": None},
            # Persisted unit bodies are nullable, so a missing body must not reject the turn.
            {"record_type": "execution_logs", "content": None,
             "tool_call_id": None, "invocation_id": "inv-2"},
        ],
    }
    prepared = evaluation_snapshot._prepare_conversation_history(
        {"history_summary": None, "conversation_turns": [turn]}, "actor", "tenant",
    )

    records = prepared.conversation_turns[0].execution_records
    assert [record.record_type for record in records] == ["tool", "execution_logs"]
    assert records[0].tool_call_id == "call-1" and records[0].invocation_id is None
    assert records[1].content is None and records[1].invocation_id == "inv-2"
    assert all(isinstance(record, PreparedHistoryExecutionRecord) for record in records)

    restored = prepared_evaluation._restore_conversation_history(
        prepared, ServicePrincipal("actor", "tenant"),
    )
    assert [record["record_type"] for record in restored["conversation_turns"][0]["execution_records"]] == [
        "tool", "execution_logs",
    ]


@pytest.mark.asyncio
async def test_a2a_metadata_requires_permission_on_published_version(mocker):
    from contracts.errors.codes import ErrorCode
    from contracts.errors.exceptions import AppException

    lookup = mocker.patch(
        "infrastructure.rdb.agent_snapshot_records.search_agent_info_by_agent_id",
        return_value={"allow_chat_metadata": False},
    )
    compile_run = mocker.patch.object(run, "create_agent_run_info")
    with pytest.raises(AppException) as error:
        await evaluation_snapshot.prepare_a2a_snapshot(
            AgentRequest(agent_id=7, version_no=2, query="hello", is_debug=True, metadata={"ticket": "42"}),
            "user-a", "tenant-a",
        )
    assert error.value.error_code == ErrorCode.CHAT_METADATA_NOT_ALLOWED
    lookup.assert_called_once_with(7, "tenant-a", 2)
    compile_run.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("scoped", [False, True])
@pytest.mark.parametrize("correlation_id", [None, 42])
@pytest.mark.parametrize(("version", "grant", "allowed"), [
    (0, GrantAction.EDIT, True),
    (0, GrantAction.VIEW, False),
    (0, None, False),
    (2, GrantAction.VIEW, True),
])
async def test_debug_snapshot_uses_the_agent_grant_and_version_before_compilation(
    mocker, version, grant, allowed, scoped, correlation_id,
):
    """A draft needs an editing grant; a published version runs with any grant."""
    from contracts.errors.exceptions import ForbiddenError
    from permission.authorization import agent_debug as agent_debug_access
    from test.backend.app.test_agentos_prepared_evaluation import evaluation_payload

    draft = {"agent_id": 7, "tenant_id": "tenant-a", "created_by": "someone-else"}
    read = mocker.patch.object(agent_debug_access, "search_agent_info_by_agent_id", return_value=draft)
    mocker.patch.object(agent_debug_access, "get_user_role_by_tenant", return_value="MEMBER")
    mocker.patch.object(agent_debug_access, "has_full_scope", return_value=False)
    grants = mocker.patch.object(agent_debug_access, "grant_storage")
    grants.access.return_value = grant
    memory = mocker.patch.object(evaluation_snapshot, "get_memory_switch", return_value=True)
    conversation = mocker.patch.object(evaluation_snapshot, "get_conversation")
    mocker.patch("management.services.model.run.controls.preflight_turn_controls")
    fields = evaluation_payload()
    fields["resource"]["version_no"] = version
    compile_run = mocker.patch.object(run, "create_agent_run_info", return_value=PreparedEvaluationRun.model_validate(fields))
    from management.services.knowledge_base import scope

    tree = mocker.patch.object(scope, "snapshot_runtime_knowledge_tree", return_value=[
        {"agent_id": 7, "version_no": version, "agent_name": "root", "tools": []},
    ])
    result = ResolvedKnowledgeScope(
        desired_scope={}, tool_params=ToolParamsRequest(agents={}),
        warnings=[{"code": "KNOWLEDGE_SCOPE_ITEM_UNAVAILABLE", "source": "local", "count": 1}],
    )
    resolve = mocker.patch.object(scope, "resolve_knowledge_scope", return_value=result)
    request = AgentRequest(
        agent_id=7, is_debug=True, query="hello", version_no=version if version else None,
        conversation_id=correlation_id,
        model_id=11, model_parameter_preferences={"11": {"temperature": 0.4}},
        knowledge_scope={"local": {"mode": "disabled"}, "aidp": {"mode": "disabled"}} if scoped else None,
    )
    if allowed:
        prepared = await evaluation_snapshot.prepare_debug_snapshot(
            request, "actor", "tenant-a", language="en", timezone="Asia/Shanghai",
        )
        assert prepared is not None
        snapshot = prepared.payload
        assert snapshot.debug is True and snapshot.resource.version_no == version
        assert "conversation_id" not in snapshot.model_dump()
        options = compile_run.await_args.kwargs
        assert "conversation_id" not in options
        assert options["override_version_no"] == version and options["is_debug"]
        assert options["override_model_id"] == 11
        assert options["model_parameter_preferences"] == {"11": {"temperature": 0.4}}
        assert options["allow_memory_search"] is False and options["enable_automation_tool"] is False
        if scoped:
            tree.assert_called_once_with(7, "tenant-a", version)
            resolve.assert_called_once_with(
                request.knowledge_scope, 7, "tenant-a", "actor", version, True, None,
                runtime_agent_tree=tree.return_value,
            )
            assert prepared.knowledge is result and snapshot.native_knowledge is True
            assert options["authorized_knowledge_tools"] == {(7, version): {}}
            assert options["tool_params"] is result.tool_params
            assert "KNOWLEDGE_SCOPE_ITEM_UNAVAILABLE" not in snapshot.model_dump_json()
        else:
            assert prepared.knowledge is None and "native_knowledge" not in snapshot.model_dump_json()
    else:
        with pytest.raises(ForbiddenError):
            await evaluation_snapshot.prepare_debug_snapshot(
                request, "actor", "tenant-a", language="en", timezone="Asia/Shanghai",
            )
        compile_run.assert_not_awaited()
    if not scoped or not allowed:
        tree.assert_not_called()
        resolve.assert_not_called()
    read.assert_called_once_with(7, "tenant-a", version)
    grants.access.assert_called_once()
    assert grants.access.call_args.kwargs == {
        "tenant_id": "tenant-a", "resource_type": ResourceType.AGENT, "resource_id": "7",
        "user_id": "actor", "created_by": "someone-else", "has_full_scope": False,
    }
    memory.assert_not_called()
    conversation.assert_not_called()


@pytest.mark.asyncio
async def test_explicit_turn_controls_reject_missing_root_binding_without_legacy_retry(mocker):
    from agentos.protocol import TurnModelGeneration
    from contracts.errors.exceptions import RunModelControlsError
    from nexent.core.agents.contracts.config import AgentConfig

    mocker.patch.object(run, "_ensure_agent_reasoning_snapshot")
    mocker.patch.object(run, "search_agent_info_by_agent_id", return_value={})
    mocker.patch.object(run, "load_agent_model_catalog", new=Mock(return_value=[]))
    mocker.patch.object(run, "create_agent_config", new=AsyncMock(return_value=AgentConfig(
        name="agent", description="agent", model_name="missing-root", tools=[],
    )))
    export = mocker.patch.object(evaluation_snapshot, "compile_snapshot")

    with pytest.raises(RunModelControlsError, match="model_not_available"):
        await run.create_agent_run_info(
            7, [], "hello", [], "tenant", "actor", is_debug=True,
            turn_generation=TurnModelGeneration(settings=WorkbenchGenerationConfig(temperature=0.4)),
        )

    export.assert_not_called()
