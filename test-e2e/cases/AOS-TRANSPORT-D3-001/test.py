# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise real AgentOS HTTP boundaries with a recording execution adapter."""

import asyncio
import json
import socket
import sys
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from types import SimpleNamespace

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, Request, Response
from starlette.responses import StreamingResponse

from contracts.conversation.messages import NO_ASSISTANT_MESSAGE
from contracts.system.settings_catalog import DEFAULT_CATALOG
from infrastructure.rdb import automation_execution, conversation_admission_state, workbench_mounts
from infrastructure.system_configuration import runtime as system_configuration
from management.db.automation import repository as automation_repository
from management.db.conversation import prepared_turn as turn_store
from web.server.agent_attachment_input import build_evaluation_input
from agentos.protocol import (
    TurnModelGeneration, AgentOperation, AgentResume, AgentRunReference, AgentStop, BackgroundRun,
    CompatibilityStop, EvaluationAgentResult, EvaluationAgentRun, PreparedAgentRun, PreparedEvaluationRun,
    TrackedBackgroundResult,
)
from contracts.constants import environment
from agentos.errors import RuntimeUpstreamError
from permission.identity.middleware import GatewayIdentityMiddleware
from permission.identity.context import trusted_identity
from tools.snapshot import analysis as agent_preparation_analysis
from tools.snapshot import compiler as agent_snapshot
from tools.snapshot import local_tool as agent_snapshot_local_tool
from tools.snapshot import models as agent_snapshot_models
from permission.authorization import workbench_plan
from agentos.identity import ServicePrincipal
from permission.identity.agentos import sign_call
from agentos import identity as agentos_identity
from web.agentos_client import AgentOSClient
from runtime.agentos.prepared import evaluation as prepared_evaluation
from runtime.agentos.evaluation.router import create_evaluation_router
from runtime.agentos.middleware import AgentOSMiddleware

_LOCAL_HTTP_TIMEOUT = httpx.Timeout(5.0, connect=2.0, write=2.0, pool=2.0)


def _local_http_client(**kwargs):
    """Keep controlled local verification bounded without changing production SSE policy."""
    kwargs["timeout"] = _LOCAL_HTTP_TIMEOUT
    return httpx.AsyncClient(trust_env=False, **kwargs)


_EVENTS = b"id: 1\ndata: first\n\nid: 2\ndata: done\n\n"


@pytest.fixture(autouse=True)
def default_system_configuration(monkeypatch):
    async def load_defaults():
        return DEFAULT_CATALOG.defaults

    configuration = system_configuration.SystemConfigurationRuntime(loader=load_defaults)
    configuration.store_snapshot(DEFAULT_CATALOG.defaults)
    monkeypatch.setattr(system_configuration, "_process_runtime", configuration)


def build_sdk_local_tool(config, *, observer=None):
    from nexent.core.agents.resources.tools import ToolResources

    resources = ToolResources()
    resources.observer = observer
    return resources.create_local_tool(config)


def saved_llm_record(monkeypatch, record, *, reasoning_capability=None):
    """Persist a synthetic LLM outlet in its current row format."""
    from nexent.core.model_service.compatibility.legacy_outlet import build_legacy_outlet_snapshot
    from nexent.core.model_service.profiles.outlet_storage import encode_resolved_model_profile
    from nexent.core.model_service.registry import model_service_references
    from runtime.model import parameters as runtime_parameters

    if reasoning_capability is None:
        profile = build_legacy_outlet_snapshot(record, legacy_capability=None, migrated_at="fixture")
    else:
        from model_controls.profiles import frozen_fixture_profile

        profile = frozen_fixture_profile(record, reasoning_capability)
    saved = {**record, **encode_resolved_model_profile(profile, registered_references=model_service_references())}
    monkeypatch.setattr(
        agent_snapshot_models, "get_model_by_model_id",
        lambda model_id, tenant: saved if (model_id, tenant) == (record["model_id"], record["tenant_id"]) else None,
    )
    monkeypatch.setattr(agent_snapshot_models, "read_agent_model_overrides", lambda *_: {})
    monkeypatch.setattr(runtime_parameters, "read_agent_model_overrides", lambda *_: {})
    return saved


@contextmanager
def serve(app):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="error", timeout_graceful_shutdown=2, timeout_keep_alive=1))
        worker = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                if not worker.is_alive() or time.monotonic() >= deadline:
                    raise RuntimeError("AgentOS verification server did not start")
                time.sleep(0.02)
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            worker.join(timeout=3)
            assert not worker.is_alive(), "AgentOS verification leaked a server"


@pytest.mark.stage("D3")
@pytest.mark.case_id("AOS-TRANSPORT-D3-001")
@pytest.mark.asyncio
async def test_signed_agentos_transport(monkeypatch, tmp_path):
    from agentos.protocol import ModelOperation, ModelReference, PRINCIPAL_KEY
    monkeypatch.setattr(environment, "JWT_SECRET", "synthetic-current-transport-key")
    actor = ServicePrincipal("user-a", "tenant-a")
    runtime = FastAPI(root_path="/api")
    runtime.add_middleware(AgentOSMiddleware)
    calls = []
    @runtime.post(ModelOperation.GET.value)
    async def model_get(request: Request):
        calls.append(request.scope[PRINCIPAL_KEY])
        return {"model_id": 11, "model_type": "llm", "display_name": "fixture", "revision": "1"}
    with serve(runtime) as url:
        client = AgentOSClient(url, _local_http_client)
        assert (await client.get_model(11, actor.user_id, actor.tenant_id)).model_id == 11
        operation = ModelOperation.GET
        body = ModelReference(model_id=11).model_dump_json().encode()
        token = sign_call(operation, body, actor)
        async with _local_http_client() as raw:
            path = url + "/api" + operation.value
            assert (await raw.post(path, content=body)).status_code == 401
            assert (await raw.post(path, content=b'{"model_id":12}', headers={"Authorization":"Bearer " + token})).status_code == 401
            assert (await raw.post(url + "/api/internal/agentos/v99/model/get", content=body)).status_code == 404
            with monkeypatch.context() as expired_time:
                expired_time.setattr(agentos_identity, "time", SimpleNamespace(time=lambda: time.time()-120))
                expired = sign_call(operation, body, actor)
            assert (await raw.post(path, content=body, headers={"Authorization":"Bearer " + expired})).status_code == 401
    assert calls == [actor]
    with monkeypatch.context() as evaluation_patches:
        await _assert_prepared_evaluation_over_signed_http(evaluation_patches, tmp_path)
    with monkeypatch.context() as tool_patches:
        await _assert_stored_local_tool_over_signed_http(tool_patches, tmp_path)
    await _assert_resume_over_signed_http(monkeypatch)
    await _assert_run_lifecycle_over_signed_http(monkeypatch)
    await _assert_runtime_legacy_ingress_and_lifecycle(monkeypatch)
    with monkeypatch.context() as run_patches:
        await _assert_prepared_run_over_signed_http(run_patches, tmp_path)
    with monkeypatch.context() as planning_patches:
        await _assert_prepared_planning_over_signed_http(planning_patches, tmp_path)
    with monkeypatch.context() as root_skill_patches:
        with _serve_workbench_aidp_images() as (provider_url, provider_calls):
            await _assert_workbench_root_skills_over_signed_http(
                root_skill_patches, tmp_path, provider_url, provider_calls,
            )
    with monkeypatch.context() as turn_patches:
        await _assert_public_prepared_turn_over_signed_http(turn_patches, use_memory=True)
    with monkeypatch.context() as clarification_patches:
        await _assert_public_prepared_turn_over_signed_http(clarification_patches, clarification=True)
    with monkeypatch.context() as new_turn_patches:
        await _assert_public_prepared_turn_over_signed_http(new_turn_patches, new_conversation=True)
    with monkeypatch.context() as northbound_patches:
        await _assert_public_prepared_turn_over_signed_http(northbound_patches, northbound=True)
    with monkeypatch.context() as metadata_patches:
        await _assert_public_prepared_turn_over_signed_http(
            metadata_patches, northbound=True, metadata={"project": "replacement"},
        )
    with monkeypatch.context() as workbench_patches:
        await _assert_public_prepared_turn_over_signed_http(
            workbench_patches, use_workbench=True, use_root_skill=True, requested_model_id=23,
        )
    with monkeypatch.context() as native_metadata_patches:
        await _assert_public_prepared_turn_over_signed_http(
            native_metadata_patches, metadata={}, check_cursorless_resume=True,
        )
    with monkeypatch.context() as native_first_metadata_patches:
        await _assert_public_prepared_turn_over_signed_http(
            native_first_metadata_patches, metadata={"project": "initial"}, new_conversation=True,
        )
    with monkeypatch.context() as joint_metadata_patches:
        await _assert_public_prepared_turn_over_signed_http(
            joint_metadata_patches, use_workbench=True, metadata={"project": "replacement"},
        )
    with monkeypatch.context() as knowledge_patches:
        await _assert_public_prepared_turn_over_signed_http(
            knowledge_patches, use_workbench=True, use_knowledge_scope=True,
        )
    with monkeypatch.context() as native_scope_patches:
        await _assert_public_prepared_turn_over_signed_http(
            native_scope_patches, use_knowledge_scope=True,
        )
    with monkeypatch.context() as ephemeral_patches:
        await _assert_signed_ephemeral_stream(ephemeral_patches, tmp_path)
    with monkeypatch.context() as callback_patches:
        await _assert_automation_proposal_callback(callback_patches)
    with monkeypatch.context() as memory_patches:
        async with memory_worker(memory_patches, "memory-write"):
            await _assert_memory_store_over_signed_http(memory_patches)


@asynccontextmanager
async def memory_worker(monkeypatch, lane):
    from plugins.memory import io as memory_io
    from nexent.core.concurrency import LanePolicy, ThreadManager

    manager = ThreadManager("agentos-transport", {
        lane: LanePolicy(
            name=lane, max_workers=1, max_queue_size=0, queue_timeout_seconds=0,
            cancel_grace_seconds=0, shutdown_grace_seconds=1,
        ),
    })
    manager.start()
    try:
        with monkeypatch.context() as memory_patches:
            memory_patches.setattr(memory_io, "get_default_thread_manager", lambda: manager)
            yield
    finally:
        shutdown = await manager.shutdown(timeout=1)
        assert not shutdown.stuck_execution_ids


async def _assert_memory_store_over_signed_http(monkeypatch):
    from unittest.mock import AsyncMock, Mock

    from agentos.protocol import MemoryOperation
    from management.services.memory import provider
    from nexent.memory.embedding_model import EmbeddingModelInfo
    from runtime.agentos.memory import router as memory

    actor = ServicePrincipal("user-a", "tenant-a")
    model = EmbeddingModelInfo(
        model_name="embed", dimension=2, base_url="", api_key="", model_id=11, revision="r1",
    )
    rows = {}

    def find(tenant, user, agent, conversation, key, content, *, agent_version_no):
        assert agent_version_no == 3
        if (tenant, user, agent, conversation) != ("tenant-a", "user-a", 7, 42):
            raise memory.MemoryStoreScopeError
        return rows.get((tenant, key, content))

    def write(tenant, user, agent, conversation, key, content, index, *, deadline, agent_version_no):
        assert agent_version_no == 3
        assert (tenant, user, agent, conversation, index) == ("tenant-a", "user-a", 7, 42, "mem_embed_2")
        rows[tenant, key, content] = 17
        return 17, "ADD"

    model_service = AsyncMock()
    model_service.invoke.return_value = SimpleNamespace(output=[[0.1, 0.2]])
    index_service = Mock()
    index_service.index_record.return_value = True
    write_record = Mock(side_effect=write)
    fanout = AsyncMock()
    monkeypatch.setattr(memory, "_load_embedding", lambda tenant: model if tenant == actor.tenant_id else None)
    monkeypatch.setattr(memory, "find_existing_memory", find)
    monkeypatch.setattr(memory, "write_agent_memory", write_record)
    monkeypatch.setattr(memory, "mirror_current_memory", lambda *args, deadline: args[-1]({"memory_id": 17}))
    monkeypatch.setattr(provider, "_fanout_external_ingest", fanout)
    monkeypatch.setattr(provider, "get_memory_record_service", Mock(side_effect=AssertionError("legacy store loaded")))

    runtime = FastAPI(root_path="/api")
    runtime.add_middleware(GatewayIdentityMiddleware, audience="runtime", required=True)
    runtime.add_middleware(AgentOSMiddleware)
    runtime.include_router(memory.create_memory_store_router(model_service, index_service))
    payload = {
        "tenant_id": actor.tenant_id, "user_id": actor.user_id, "agent_id": "7", "conversation_id": "42",
        "content": "remember", "idempotency_key": "once", "agent_version_no": 3,
    }
    with serve(runtime) as url:
        monkeypatch.setattr(environment, "RUNTIME_SERVICE_URL", url)
        async with httpx.AsyncClient(trust_env=False, timeout=5) as client:
            denied = await client.post(f"{url}/api{MemoryOperation.STORE.value}", json=payload)
            assert denied.status_code == 401
        for wrong_scope in ({"tenant_id": "tenant-b"}, {"user_id": "user-b"}, {"conversation_id": "43"}):
            with pytest.raises(RuntimeUpstreamError) as denied:
                await provider._backend_store_hook({**payload, **wrong_scope})
            assert denied.value.status_code == 404
        assert not rows
        model_service.invoke.assert_not_awaited()
        first = await provider._backend_store_hook(payload)
        replay = await provider._backend_store_hook(payload)
        assert (first["memory_id"], first["event"], first["indexed"]) == (17, "ADD", True)
        assert (replay["memory_id"], replay["event"]) == (17, "UNCHANGED")
        assert len(rows) == 1
        write_record.assert_called_once()
        index_service.index_record.assert_called_once()
        model_service.invoke.assert_awaited_once()
        invocation, signed_actor = model_service.invoke.await_args.args
        assert (invocation.model_id, invocation.expected_revision, signed_actor) == (11, "r1", actor)
        assert fanout.await_count == 2


@pytest.mark.stage("D3")
@pytest.mark.case_id("AOS-TRANSPORT-D3-001")
@pytest.mark.asyncio
async def test_shared_aidp_over_signed_http(monkeypatch, tmp_path):
    monkeypatch.setattr(environment, "JWT_SECRET", "synthetic-shared-aidp-transport-key")
    from fastapi import Request

    from ext_components.aidp.database import aidp_permission_db
    from ext_components.aidp.services import aidp_permission_service, aidp_service
    from tools.snapshot.model_bindings import create_model_config_from_record
    from tools.local.execution import build_local_tool
    from infrastructure.rdb import account_access, client as rdb_client
    from agentos.protocol import PreparedConversationScope
    from agentos.settings import WorkbenchGenerationConfig
    from tools.local.aidp import SCOPED_SHARED_AIDP_CATALOG_ID
    from management.services.agent.preparation import evaluation_snapshot
    from management.services.agent.preparation.run import apply_root_generation_overlay
    from nexent.core.agents.contracts.config import AgentConfig
    from permission.authorization import grant_storage
    from runtime.agentos.prepared import evaluation as prepared_evaluation, local_tool as prepared_local_tool, run as prepared_run
    from tools.local.registry import LocalExecutionRegistry

    provider = FastAPI()
    searches = []
    retrieval_payloads = []
    catalog_calls = []
    groups = [17]
    # Registry rows keep neutral legacy columns; sharing is recorded in the
    # grant table only (see _aidp_grant_tables).
    acl = [
        {"kb_id": "group-kb", "kds_name": "Allowed", "tenant_id": "tenant-a",
         "owner_user_id": "owner", "group_ids": [], "ingroup_permission": "PRIVATE"},
        {"kb_id": "private-kb", "kds_name": "Private", "tenant_id": "tenant-a",
         "owner_user_id": "owner", "group_ids": [], "ingroup_permission": "PRIVATE"},
    ]

    @provider.post("/KnowledgeBase/Tenants/shared-provider/KnowledgeBases/0/Count")
    async def count(request: Request):
        catalog_calls.append(request.headers.get("authorization"))
        return {"count": 2}

    @provider.get("/KnowledgeBase/Tenants/shared-provider/KnowledgeBases")
    async def catalog():
        return {"value": [{"kds_id": "group-kb"}, {"kds_id": "private-kb"}]}

    @provider.post("/KnowledgeBase/Tenants/shared-provider/Retrieval/FusionSearch")
    async def retrieve(request: Request):
        payload = await request.json()
        searches.append((request.headers.get("authorization"), payload["kds_list"]))
        retrieval_payloads.append(payload)
        if payload.get("graph_search_config", {}).get("with_logic_chain"):
            return {"result": [], "trace_graph": {"nodes": [
                {"graph_id": "entity:private-id", "label": "entity", "text": "Allowed evidence"}
            ]}}
        return {"result": []}

    observed_whitelists = []

    async def run(info, thread_manager):
        configured, = info.agent_config.tools
        expected = ["group-kb"] if groups else []
        assert configured.metadata["allowed_kds_set"] == expected
        tool = build_sdk_local_tool(configured)
        result = await asyncio.to_thread(tool.forward, "fixture query", ["Private", "Allowed"])
        assert "Private" in result
        trace = json.loads(result).get("trace_graph")
        if expected and "graph_search" in tool.search_method and tool.with_logic_chain:
            assert trace["nodes"]["E1"]["text"] == "Allowed evidence"
            assert "private-id" not in result
        else:
            assert trace is None
        observed_whitelists.append(expected)
        yield json.dumps({"type": "thought", "content": "scope checked"})
        yield json.dumps({"type": "final_answer", "content": "done"})

    runtime = FastAPI(root_path="/api")
    runtime.add_middleware(AgentOSMiddleware)
    runtime.include_router(create_evaluation_router())
    runtime.include_router(prepared_run.create_prepared_run_router())
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_DEFAULT_LEVEL", "local")
    monkeypatch.setattr(prepared_evaluation, "AGENT_WORKSPACE_ROOT", str(tmp_path / "shared-aidp-runs"))
    monkeypatch.setattr(prepared_evaluation, "agent_run_manager", LocalExecutionRegistry())
    monkeypatch.setattr(prepared_evaluation, "agent_run", run)
    monkeypatch.setattr(account_access, "get_user_role_by_tenant",
                        lambda user, tenant: "DEV" if (user, tenant) == ("user-a", "tenant-a") else "")

    def member_groups(user, tenant, **_kwargs):
        return groups if (user, tenant) == ("user-a", "tenant-a") else []

    monkeypatch.setattr(account_access, "query_group_ids_by_user_in_tenant", member_groups)
    # The grant SDK holds its own reference to the same membership query.
    monkeypatch.setattr(grant_storage, "query_group_ids_by_user_in_tenant", member_groups)
    monkeypatch.setattr(aidp_permission_db, "list_all_permissions_by_tenant",
                        lambda tenant_id: acl if tenant_id == "tenant-a" else [])
    model = saved_llm_record(monkeypatch, {
        "model_id": 49, "tenant_id": "tenant-a", "delete_flag": "N", "model_type": "llm",
        "model_name": "fixture-model", "model_repo": None, "display_name": "eval_llm",
        "api_key": "runtime-llm", "base_url": "https://fixture.invalid/v1", "update_time": "revision-1",
    })
    monkeypatch.setattr(prepared_evaluation, "get_model_by_model_id", lambda _model, _tenant: model)
    monkeypatch.setattr(agent_snapshot_models, "get_model_records", lambda _filters, _tenant: [model])
    row = {
        "tool_id": 10, "tool_instance_id": 21, "name": "aidp_search", "class_name": "AidpSearchTool",
        "source": "local", "description": "Shared AIDP", "inputs": None, "usage": None, "output_type": "string",
        "instance_params": {}, "params": [{"name": "kds_list", "default": '["group-kb","private-kb"]'},
                                           {"name": "top_k", "default": 10},
                                           {"name": "search_method", "default": "hybrid_search"}],
    }
    for module in (agent_snapshot, prepared_local_tool):
        monkeypatch.setattr(module, "read_bound_local_tools", lambda agent_id, *_: [row] if agent_id == 9 else [])
    for module in (agent_snapshot_local_tool, prepared_local_tool):
        monkeypatch.setattr(module, "read_shared_aidp_catalog_tool",
                            lambda tool_id, tenant: row if (tool_id, tenant) == (10, "tenant-a") else None)
    scoped_runs = []
    admitted_snapshots = []

    def aidp_http_client(**kwargs):
        kwargs["timeout"] = httpx.Timeout(15.0, connect=2.0)
        return httpx.AsyncClient(trust_env=False, **kwargs)

    async def start_scoped(payload, actor):
        assert payload.workbench_config_version == (1 if payload.conversation_id == 63 else 3)
        admitted_snapshots.append(payload)
        expected_version = "1" if payload.conversation_id == 62 else "3"
        assert payload.resource.tools[0].version == expected_version
        info = await asyncio.to_thread(prepared_evaluation.prepare_run_snapshot, payload, actor)
        try:
            scoped_runs.append([json.loads(chunk) async for chunk in run(info, None)])
        finally:
            prepared_evaluation.discard_prepared_workspace(info)
        return AgentRunReference(conversation_id=payload.conversation_id, run_id=payload.run_id)

    monkeypatch.setattr(prepared_run, "start_prepared_run", start_scoped)

    with _aidp_grant_tables() as grant_sessions, serve(provider) as provider_url, serve(runtime) as runtime_url:
        monkeypatch.setattr(aidp_permission_service, "get_db_session", grant_sessions)
        agent = AgentConfig(
            agent_id=9, version_no=4, name="eval", description="Shared AIDP scope",
            prompt_templates={"system_prompt": "Evaluate the search"}, model_name="eval_llm",
            tools=[build_local_tool(row, "en", None, None)],
        )
        prepared = evaluation_snapshot.compile_snapshot(
            agent, [create_model_config_from_record(model)], "question", None,
            tenant_id="tenant-a", conversation_id=-61, language="en",
        )
        assert isinstance(prepared, PreparedEvaluationRun)
        for secret in (provider_url, "synthetic-shared-aidp-key", "shared-provider", "private-kb", "group-kb"):
            assert secret not in prepared.model_dump_json()
        assert catalog_calls == []

        monkeypatch.setattr(environment, "AIDP_SERVER_URL", provider_url)
        monkeypatch.setattr(environment, "AIDP_API_KEY", "synthetic-shared-aidp-key")
        monkeypatch.setattr(environment, "AIDP_TENANT_ID", "shared-provider")
        monkeypatch.setattr("ext_components.aidp.services.aidp_client.AIDP_TENANT_ID", "shared-provider")
        client = AgentOSClient(runtime_url, aidp_http_client)
        result = await client.run_prepared_evaluation(prepared, "user-a", "tenant-a")
        assert result.events == [
            {"type": "thought", "content": "scope checked"}, {"type": "final_answer", "content": "done"},
        ]
        groups.clear()
        assert (await client.run_prepared_evaluation(prepared, "user-a", "tenant-a")).answer == "done"

        groups.append(17)
        scoped_tool = build_local_tool(row, "en", None, None)
        scoped_tool.params.update(kds_list=["group-kb"], search_method="full_text_search", top_k=7)
        scoped_tool.metadata = {SCOPED_SHARED_AIDP_CATALOG_ID: row["tool_id"]}
        workbench_agent = agent.model_copy(update={"tools": [scoped_tool]})
        generation = WorkbenchGenerationConfig()
        models = [create_model_config_from_record(model)]
        source_alias = apply_root_generation_overlay(models, workbench_agent, generation.model_dump())
        reference = AgentRunReference(conversation_id=61, run_id="e" * 32)
        scoped = evaluation_snapshot.compile_snapshot(
            workbench_agent, models, "question", None, tenant_id="tenant-a", conversation_id=61, language="en",
            prepared_conversation=PreparedConversationScope(**reference.model_dump(), workbench_config_version=3),
            root_generation=generation, source_model_alias=source_alias,
        )
        assert isinstance(scoped, PreparedAgentRun)
        for private in (provider_url, "synthetic-shared-aidp-key", "shared-provider", "private-kb"):
            assert private not in scoped.model_dump_json()
        assert scoped.resource.tools[0].parameters["options"] == {
            "kds_list": ["group-kb"], "search_method": "full_text_search", "top_k": 7,
        }
        assert await client.start_prepared_run(scoped, "user-a", "tenant-a") == reference
        groups.clear()
        assert await client.start_prepared_run(scoped, "user-a", "tenant-a") == reference

        migrated = {
            "search_method": "vector_search|full_text_search|graph_search",
            "vector_candidates": 10, "full_text_candidates": 10, "hybrid_top_k": 0, "graph_top_k": 0,
            "vector_score_threshold": 0.0, "full_text_score_threshold": 0.0, "graph_score_threshold": 0.0,
            "graph_reranking_enable": True, "with_logic_chain": True, "query_expansion_enable": False, "kwargs": None,
        }
        platform_row = {
            **row, "tool_id": 110, "inputs": '{"query":{"type":"string"}}',
            "params": [param for param in row["params"] if param["name"] not in migrated]
            + [{"name": name, "default": value} for name, value in migrated.items()],
        }
        with _published_workbench_aidp_catalog(platform_row) as session_factory:
            with monkeypatch.context() as catalog_patches:
                catalog_patches.setattr(rdb_client, "get_db_session", session_factory)
                default_agent = agent.model_copy(update={
                    "agent_id": 81, "version_no": 3, "name": "workbench_main", "origin": "SYSTEM",
                    "tools": [build_local_tool(platform_row, "en", None, None)],
                })
                default_ref = AgentRunReference(conversation_id=62, run_id="d" * 32)
                default = evaluation_snapshot.compile_snapshot(
                    default_agent, [create_model_config_from_record(model)], "question", None,
                    tenant_id="tenant-a", conversation_id=62, language="en",
                    prepared_conversation=PreparedConversationScope(**default_ref.model_dump(), workbench_config_version=3),
                )
                assert default.resource.tools[0].parameters["instance_id"] == row["tool_instance_id"]
                for private in (provider_url, "synthetic-shared-aidp-key", "shared-provider", "private-kb", "group-kb"):
                    assert private not in default.model_dump_json()
                groups.append(17)
                assert await client.start_prepared_run(default, "user-a", "tenant-a") == default_ref
                groups.clear()
                assert await client.start_prepared_run(default, "user-a", "tenant-a") == default_ref

                groups.append(17)
                await _assert_public_workbench_aidp_turn(
                    catalog_patches, session_factory, client, model, scoped_runs,
                )
                scoped_platform = admitted_snapshots[-1]
                assert scoped_platform.resource.tools[0].parameters["catalog_tool_id"] == platform_row["tool_id"]
                assert scoped_platform.resource.tools[0].parameters["options"] == {
                    **{name: value for name, value in migrated.items() if name != "kwargs"},
                    "kds_list": ["group-kb"], "top_k": 10,
                }

    assert observed_whitelists == [["group-kb"], []] * 3 + [["group-kb"]]
    assert catalog_calls == ["Bearer synthetic-shared-aidp-key"]
    assert searches == [("Bearer synthetic-shared-aidp-key", ["group-kb"])] * 4
    assert [(item["search_method"], item["topk"]) for item in retrieval_payloads] == [
        ("vector_search|full_text_search|graph_search", 10), ("full_text_search", 7),
        ("vector_search|full_text_search|graph_search", 10), ("vector_search|full_text_search|graph_search", 10),
    ]
    assert retrieval_payloads[-1]["hybrid_search_config"] == {
        "vector_candidates": 10, "full_text_candidates": 10,
        "vector_score_threshold": 0.0, "full_text_score_threshold": 0.0,
    }
    assert retrieval_payloads[0]["graph_search_config"]["with_logic_chain"] is False
    assert retrieval_payloads[-1]["graph_search_config"] == {
        "graph_score_threshold": 0.0, "graph_reranking_enable": True, "with_logic_chain": True,
    }
    assert retrieval_payloads[-1]["query_expansion_enable"] is False
    assert len(scoped_runs) == 5 and all(events[-1]["content"] == "done" for events in scoped_runs)


async def _assert_public_workbench_aidp_turn(monkeypatch, session_factory, runtime_client_instance, model, runs):
    from contracts.agent.requests import SystemAgentRef
    from contracts.constants.constants import ASSET_OWNER_TENANT_ID
    from plugins.memory import io as memory_io
    from tools.snapshot.model_bindings import create_model_config_from_record
    from management.api.agent import conversation_run
    from management.db.tool import repository
    from web.server import conversation_submission
    from management.services.agent.prepared import turn as prepared_turn
    from management.services.agent.runtime import client as runtime_client
    from management.services.agent import workbench
    from management.services.agent.preparation import run as preparation, tools
    from management.services.knowledge_base import mount, scope
    from management.services.model.run import controls as run_controls
    from nexent.core.agents.contracts.config import AgentConfig

    # This fixture owns the AIDP catalog only. Avoid the external monitoring database.
    monkeypatch.setattr(environment, "OPS_MONITORING_ENABLED", False)

    async def inline(_name, function, *args, lane=None, owner=None, **kwargs):
        return function(*args, **kwargs)

    async def claim(payload, user, tenant, dispatch, **_kwargs):
        claimed = payload.model_copy(update={"claimed_run_id": "f" * 32})
        return await dispatch(claimed, user, tenant)

    async def memory_disabled(*_args, **_kwargs):
        return False

    def model_catalog(_tenant, *, versions):
        config = create_model_config_from_record(model)
        versions[config.cite_name] = (model["model_id"], model["update_time"])
        return [config]

    async def compile_agent(**kwargs):
        knowledge_tools = kwargs["runtime_knowledge_tools"]
        assert knowledge_tools[0]["description_zh"]
        localized_inputs = json.loads(knowledge_tools[0]["inputs"])
        assert localized_inputs["query"]["description_zh"]
        selected_tools = await tools.create_tool_config_list(
            kwargs["agent_id"], kwargs["tenant_id"], kwargs["user_id"], version_no=kwargs["version_no"],
            tool_params=kwargs["tool_params"], runtime_skill_snapshot=kwargs["runtime_skill_snapshot"],
            runtime_knowledge_tools=knowledge_tools, language=kwargs["language"], portable_evaluation=True,
        )
        return AgentConfig(agent_id=81, version_no=3, name="workbench_main", description="", model_name="eval_llm",
                           tools=selected_tools)

    async def stream(_turn, _client, **_kwargs):
        return StreamingResponse(
            (f"data: {json.dumps(event)}\n\n" for event in runs[-1]), media_type="text/event-stream",
        )

    root_info = {"name": "workbench_main", "enabled": True, "model_params_override": {}}
    monkeypatch.setattr(repository, "get_db_session", session_factory)
    monkeypatch.setattr(workbench, "ENABLE_AGENT_WORKBENCH", True)
    monkeypatch.setattr(runtime_client, "ENABLE_AGENT_WORKBENCH", True)
    monkeypatch.setattr(workbench.system_agent_provider, "get_workbench_main_ref",
                        lambda _tenant: SystemAgentRef(ASSET_OWNER_TENANT_ID, "workbench_main", 81, 3))
    monkeypatch.setattr(workbench.skill_db, "search_skills_for_agent", lambda **_kwargs: [])
    monkeypatch.setattr(workbench_plan, "read_published_workbench_main", lambda: {
        "agent_id": 81, "version_no": 3, "name": "workbench_main",
        "display_name": "Workbench", "agent_origin": "SYSTEM",
    })
    monkeypatch.setattr(workbench_plan, "resolve_workbench_skill_rows", lambda *_: {})
    monkeypatch.setattr(workbench, "search_agent_info_by_agent_id", lambda *_args, **_kwargs: root_info)
    monkeypatch.setattr(scope, "search_agent_info_by_agent_id", lambda *_args, **_kwargs: root_info)
    monkeypatch.setattr(scope, "query_sub_agent_relations", lambda *_args: [])
    monkeypatch.setattr(scope, "_resolve_aidp_access_snapshot", lambda *_args: SimpleNamespace(
        accessible_id_set={"group-kb"}, name_to_id={"Allowed": "group-kb"},
    ))
    monkeypatch.setattr(mount, "ENABLE_AIDP_KNOWLEDGE", True)
    monkeypatch.setattr(tools, "search_agent_info_by_agent_id", lambda **_kwargs: root_info)
    monkeypatch.setattr(run_controls, "validate_agent_model_selection", lambda *_args: None)
    monkeypatch.setattr(run_controls, "preflight_agent_turn_controls", lambda *_args: None)
    monkeypatch.setattr(memory_io, "optional_memory_io", memory_disabled)
    monkeypatch.setattr(preparation, "_ensure_agent_reasoning_snapshot", lambda **_kwargs: None)
    monkeypatch.setattr(preparation, "load_agent_model_catalog", model_catalog)
    monkeypatch.setattr(preparation, "create_agent_config", compile_agent)
    monkeypatch.setattr(preparation, "search_agent_info_by_agent_id", lambda **_kwargs: root_info)
    monkeypatch.setattr(conversation_submission, "submit_conversation", claim)
    monkeypatch.setattr(prepared_turn, "run_blocking", inline)
    monkeypatch.setattr(prepared_turn, "set_conversation_admission", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(turn_store, "allocate_conversation_id", lambda: 63)
    monkeypatch.setattr(turn_store, "stage_turn",
                        lambda _scope, reference, *_args, **_kwargs: SimpleNamespace(reference=reference))
    monkeypatch.setattr(turn_store, "confirm_turn", lambda turn: turn)
    monkeypatch.setattr(prepared_turn, "_stream_turn", stream)
    monkeypatch.setattr(runtime_client, "_agentos_client", lambda: runtime_client_instance)
    monkeypatch.setattr(conversation_run, "get_current_user_id", lambda _: ("user-a", "tenant-a"))

    management = FastAPI()
    management.include_router(conversation_run.router, prefix="/api")
    with serve(management) as management_url:
        async with httpx.AsyncClient(trust_env=False, timeout=15) as caller:
            response = await caller.post(management_url + "/api/agent/run", json={
                "query": "What does the knowledge base say?", "entrypoint": "workbench",
                "workbench": {"mode": "generic_chat", "knowledge_scope": {
                    "local": {"mode": "disabled"}, "aidp": {"mode": "override", "kds_ids": ["group-kb"]},
                }},
            })
    assert response.status_code == 200, response.text
    assert '"type": "final_answer", "content": "done"' in response.text


@contextmanager
def _published_workbench_aidp_catalog(row):
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from contracts.constants.constants import ASSET_OWNER_TENANT_ID

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("ATTACH DATABASE ':memory:' AS nexent")
            connection.exec_driver_sql(
                "CREATE TABLE nexent.ag_tenant_agent_t (agent_id INT, version_no INT, tenant_id TEXT, "
                "system_key TEXT, agent_origin TEXT, delete_flag TEXT, enabled BOOLEAN)"
            )
            connection.exec_driver_sql(
                "CREATE TABLE nexent.ag_tool_instance_t (tool_instance_id INT, agent_id INT, version_no INT, "
                "tenant_id TEXT, enabled BOOLEAN, delete_flag TEXT, tool_id INT, params JSON, "
                "is_skill_dependency_only BOOLEAN DEFAULT FALSE, "
                "user_id TEXT, create_time TIMESTAMP, update_time TIMESTAMP, created_by TEXT, updated_by TEXT)"
            )
            connection.exec_driver_sql(
                "CREATE TABLE nexent.ag_tool_info_t (tool_id INT, name TEXT, class_name TEXT, source TEXT, "
                "usage TEXT, params JSON, description TEXT, description_zh TEXT, description_en TEXT, "
                "inputs TEXT, output_type TEXT, "
                "delete_flag TEXT, is_available BOOLEAN, author TEXT, origin_name TEXT, category TEXT, "
                "labels JSON, is_user_selectable BOOLEAN, create_time TIMESTAMP, update_time TIMESTAMP, "
                "created_by TEXT, updated_by TEXT)"
            )
            connection.execute(text(
                "INSERT INTO nexent.ag_tenant_agent_t VALUES "
                "(81, 3, :owner, 'workbench_main', 'SYSTEM', 'N', true)"
            ), {"owner": ASSET_OWNER_TENANT_ID})
            connection.execute(text(
                "INSERT INTO nexent.ag_tool_instance_t "
                "(tool_instance_id, agent_id, version_no, tenant_id, enabled, delete_flag, tool_id, params) VALUES "
                "(:tool_instance_id, 81, 3, :owner, true, 'N', :tool_id, '{}')"
            ), {**row, "owner": ASSET_OWNER_TENANT_ID})
            connection.execute(text(
                "INSERT INTO nexent.ag_tool_info_t "
                "(tool_id, name, class_name, source, usage, params, description, inputs, output_type, "
                "delete_flag, is_available, author) VALUES "
                "(:tool_id, :name, :class_name, :source, :usage, :params, :description, :inputs, "
                ":output_type, 'N', true, :owner)"
            ), {**row, "params": json.dumps(row["params"]), "owner": ASSET_OWNER_TENANT_ID})
        yield sessionmaker(engine)
    finally:
        engine.dispose()


@contextmanager
def _aidp_grant_tables():
    """Grant table of the tenant: ``group-kb`` is shared with group 17, ``private-kb`` with nobody."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("ATTACH DATABASE ':memory:' AS nexent")
            connection.exec_driver_sql(
                "CREATE TABLE nexent.resource_grant_t (grant_id INT, tenant_id TEXT, resource_type TEXT, "
                "resource_id TEXT, scope TEXT, group_id INT, action TEXT, created_by TEXT, updated_by TEXT, "
                "create_time TIMESTAMP, update_time TIMESTAMP, delete_flag TEXT)"
            )
            connection.exec_driver_sql(
                "CREATE TABLE nexent.tenant_group_info_t (group_id INT, tenant_id TEXT, group_name TEXT, "
                "group_description TEXT, parent_group_id INT, group_path TEXT, delete_flag TEXT)"
            )
            connection.execute(text(
                "INSERT INTO nexent.tenant_group_info_t (group_id, tenant_id, group_name, delete_flag) "
                "VALUES (17, 'tenant-a', 'Group 17', 'N')"
            ))
            connection.execute(text(
                "INSERT INTO nexent.resource_grant_t (grant_id, tenant_id, resource_type, resource_id, scope, "
                "group_id, action, created_by, updated_by, delete_flag) "
                "VALUES (1, 'tenant-a', 'aidp_kb', 'group-kb', 'groups', 17, 'view', 'owner', 'owner', 'N')"
            ))
        yield sessionmaker(engine)
    finally:
        engine.dispose()


@pytest.mark.stage("D3")
@pytest.mark.case_id("AOS-TRANSPORT-D3-001")
@pytest.mark.asyncio
@pytest.mark.parametrize("catalog_name", ["tenant_search", "mcp", "analyze_image"])
async def test_local_catalog_name_over_signed_agentos(monkeypatch, tmp_path, catalog_name):
    monkeypatch.setattr(environment, "JWT_SECRET", "synthetic-local-tool-alias-secret")
    await _assert_stored_local_tool_over_signed_http(monkeypatch, tmp_path, catalog_name=catalog_name)


@pytest.mark.stage("D3")
@pytest.mark.case_id("AOS-TRANSPORT-D3-001")
@pytest.mark.parametrize("system_class", ["DownloadFromS3Tool", "UploadToS3Tool", "ParallelExecutorTool", "StoreMemoryTool", "SearchMemoryTool"])
@pytest.mark.asyncio
async def test_catalog_system_tools_over_signed_agentos(monkeypatch, tmp_path, system_class):
    monkeypatch.setattr(environment, "JWT_SECRET", "synthetic-catalog-system-secret")
    await _assert_stored_local_tool_over_signed_http(monkeypatch, tmp_path, system_class=system_class)


async def _assert_stored_local_tool_over_signed_http(monkeypatch, tmp_path, *, catalog_name="dify_search", system_class=None):
    from fastapi import Request, Response

    from tools.local import aidp_images as ind_aidp_images
    from tools.local import langchain as langchain_plugins
    from tools.snapshot.model_bindings import create_model_config_from_record
    from tools.local.execution import build_local_tool
    from management.services.agent.preparation import evaluation_snapshot, tools
    from management.services.knowledge_base.providers import aidp as independent_aidp_proxy
    from nexent.core.agents.contracts.config import AgentConfig
    from nexent.core.agents.cores.smolagents.agent import NexentAgent
    from nexent.core.utils.observer import ProcessType
    from runtime.agentos.prepared import evaluation as prepared_evaluation, langchain as prepared_langchain, local_tool as prepared_local_tool
    from tools.local.registry import LocalExecutionRegistry

    system_name = "tenant_" + system_class.removesuffix("Tool").lower() if system_class else None
    model_record = saved_llm_record(monkeypatch, {
        "model_id": 18, "tenant_id": "tenant-a", "delete_flag": "N", "model_type": "llm",
        "model_name": "fixture-model", "model_repo": None, "display_name": "eval_llm",
        "api_key": "local-llm", "base_url": "https://provider.invalid/v1", "update_time": "revision-1",
        "extra_params": {"__custom__": {"provider_setting": "local-private-model-body"}},
    })
    provider = FastAPI()
    calls = []
    aidp_calls = []
    image_refs = []

    @provider.post("/v1/datasets/fixture-private-dataset/retrieve")
    async def retrieve(request: Request):
        payload = await request.json()
        calls.append((request.headers.get("authorization"), payload["query"], payload["retrieval_model"]["top_k"]))
        return {"records": [{"score": 0.8, "segment": {"content": "scoped Dify result"}}]}

    @provider.post("/KnowledgeBase/Tenants/provider-fixture/Retrieval/FusionSearch")
    async def retrieve_aidp(request: Request):
        payload = await request.json()
        aidp_calls.append(("search", request.headers.get("authorization"), payload["kds_list"]))
        return {"result": [{
            "id": "image-fixture", "chunk_type": "image", "title": "diagram",
            "text": "scoped AIDP result", "file_url": "private-aidp-kb/p.png", "score": 0.9,
        }]}

    @provider.get("/KnowledgeBase/Tenants/provider-fixture/KnowledgeBases/private-aidp-kb/p.png")
    async def get_aidp_image(request: Request):
        aidp_calls.append(("image", request.headers.get("authorization")))
        return Response(content=b"fixture-png", media_type="image/png")

    def capture_picture(_name, kind, content):
        if kind == ProcessType.PICTURE_WEB:
            image_refs.extend(json.loads(content)["images_url"])

    plugin_dir = tmp_path / "langchain"
    plugin_dir.mkdir()
    plugin = plugin_dir / "fixture.py"
    plugin.write_text(
        'from langchain_core.tools import tool\n@tool\n'
        'def fixture_double(value: int) -> int:\n    """Double the input."""\n    return value * 2\n',
        encoding="utf-8",
    )
    original_plugin = plugin.read_bytes()
    monkeypatch.setattr(langchain_plugins, "LANGCHAIN_PLUGIN_DIRECTORY", plugin_dir)
    tool_workspace = tmp_path / "configured-file-tool"

    async def run(info, thread_manager):
        dify_config, plugin_config, aidp_config, workspace_config, *system_configs = info.agent_config.tools
        assert (dify_config.name, plugin_config.name, aidp_config.name, workspace_config.name) == (
            catalog_name, "fixture_double", "ind_aidp_search", "create_file",
        )
        if system_class:
            config, = system_configs
            assert config.name == system_name and config.class_name == system_class
            system_tool = build_sdk_local_tool(config)
            if system_class in {"StoreMemoryTool", "SearchMemoryTool"}:
                assert system_tool.memory_service is None
                assert (system_tool.user_id, system_tool.tenant_id) == ("", "")
                assert "MemoryService is not configured" in str(system_tool.forward("fixture"))
            elif system_class == "ParallelExecutorTool":
                assert system_tool.default_timeout_seconds == 47 and system_tool.forward([]) == []
            else:
                assert (system_tool.user_id, system_tool.tenant_id) == ("user-a", "tenant-a")
                assert system_tool.workspace_path == str(tool_workspace.resolve())
                if system_class == "DownloadFromS3Tool":
                    assert system_tool._check_access("attachments/user-a/file")
                    assert not system_tool._check_access("attachments/user-b/file")
                else:
                    with pytest.raises(Exception, match="within the workspace"):
                        system_tool._validate_path("../denied")
        else:
            assert not system_configs
        assert info.model_config_list[0].resolved_profile.extra_api_parameters == [
            {"path": "/provider_setting", "value": "local-private-model-body"},
        ]
        create_file = build_sdk_local_tool(workspace_config)
        create_file.forward("agentos.txt", "workspace tool")
        assert (tool_workspace / "agentos.txt").read_text(encoding="utf-8") == "workspace tool"
        assert NexentAgent.create_langchain_tool(None, plugin_config).forward(value=7) == 14
        tool = build_sdk_local_tool(dify_config)
        assert tool.name == "dify_search"
        answer = await asyncio.to_thread(tool.forward, "fixture query")
        assert "scoped Dify result" in answer
        observer = SimpleNamespace(add_message=capture_picture)
        aidp = build_sdk_local_tool(aidp_config, observer=observer)
        aidp_answer = await asyncio.to_thread(aidp.forward, "fixture query")
        assert "scoped AIDP result" in aidp_answer and "/__aidp_image__/" in aidp_answer
        yield json.dumps({"type": "thought", "content": "lookup"})
        yield json.dumps({"type": "final_answer", "content": "scoped Dify result"})

    runtime = FastAPI(root_path="/api")
    runtime.add_middleware(AgentOSMiddleware)
    runtime.include_router(create_evaluation_router())
    monkeypatch.setattr(prepared_evaluation, "AGENT_WORKSPACE_ROOT", str(tmp_path / "local-tool-runs"))
    monkeypatch.setattr(prepared_evaluation, "agent_run_manager", LocalExecutionRegistry())
    monkeypatch.setattr(prepared_evaluation, "get_model_by_model_id", lambda model_id, tenant_id: model_record)
    monkeypatch.setattr(prepared_evaluation, "agent_run", run)
    monkeypatch.setattr(agent_snapshot_models, "get_model_records", lambda _filters, _tenant: [model_record])
    monkeypatch.setattr(ind_aidp_images, "IND_AIDP_IMAGE_SIGNING_KEY", "synthetic-aidp-image-signing")

    with serve(provider) as provider_url, serve(runtime) as runtime_url:
        row = {
            "tool_instance_id": 23, "tool_id": 5, "name": catalog_name, "class_name": "DifySearchTool",
            "source": "local", "description": "Provider search", "usage": None, "inputs": None,
            "output_type": "string", "instance_params": {"top_k": 2},
            "params": [{"name": name, "default": value} for name, value in {
                "server_url": f"{provider_url}/v1", "api_key": "synthetic-runtime-dify-key",
                "dataset_ids": '["fixture-private-dataset"]', "top_k": 5,
                "search_method": "semantic_search", "rerank": False, "rerank_model_name": "",
            }.items()],
        }
        aidp_params = {
            "server_url": provider_url, "api_key": "synthetic-private-aidp-key",
            "tenant_id": "provider-fixture", "kds_list": ["private-aidp-kb"],
        }
        aidp_row = {
            **row, "tool_instance_id": 24, "tool_id": 6, "name": "ind_aidp_search",
            "class_name": "IndependentAidpSearchTool", "instance_params": aidp_params,
            "params": [{"name": name, "default": None} for name in aidp_params],
        }
        file_row = {
            **row, "tool_instance_id": 26, "tool_id": 8, "name": "create_file",
            "class_name": "CreateFileTool", "description": "Create a file",
            "instance_params": {}, "params": [{"name": "init_path", "default": str(tool_workspace)}],
        }
        system_params = ({"default_timeout_seconds": 47} if system_class == "ParallelExecutorTool" else
                         {} if system_class in {"StoreMemoryTool", "SearchMemoryTool"} else {"workspace_path": str(tool_workspace)})
        system_rows = [{
            **row, "tool_instance_id": 27, "tool_id": 9, "name": system_name, "class_name": system_class,
            "instance_params": {}, "params": [{"name": key, "default": value} for key, value in system_params.items()],
        }] if system_class else []
        enabled = [row, aidp_row, file_row, *system_rows]
        plugin_row = {
            **row, "tool_instance_id": 25, "tool_id": 7, "name": "fixture_double",
            "class_name": "fixture_double", "source": "langchain", "description": "Double the input",
            "instance_params": {}, "params": [], "output_type": "integer",
        }
        effective_row = {**row, "params": [
            {**param, "default": row["instance_params"].get(param["name"], param["default"])}
            for param in row["params"]
        ]}
        monkeypatch.setattr(tools, "_resolve_runtime_tool_records", lambda **_: [effective_row, plugin_row])
        monkeypatch.setattr(tools, "search_agent_info_by_agent_id", lambda **_: {"name": "eval"})
        dify_tool, plugin_tool = await tools.create_tool_config_list(
            8, "tenant-a", "user-a", version_no=4, language="en", portable_evaluation=True,
            tool_params={"agents": {"eval": {"tools": {
                catalog_name: {"top_k": 7}, "fixture_double": {"value": 99},
            }}}},
        )

        def read_plugin(agent_id, version_no, tenant_id, names):
            assert (agent_id, version_no, names) == (8, 4, ["fixture_double"])
            return [plugin_row] if tenant_id == "tenant-a" else []

        for module in (agent_snapshot, prepared_langchain):
            monkeypatch.setattr(module, "read_bound_langchain_tools", read_plugin)

        def read_image_tool(**scope):
            assert scope == {"agent_id": 8, "tool_id": 6, "tenant_id": "tenant-a", "version_no": 4}
            return {"params": aidp_params}

        monkeypatch.setattr(independent_aidp_proxy, "query_tool_instances_by_id", read_image_tool)
        monkeypatch.setattr(independent_aidp_proxy, "query_tools_by_ids", lambda ids: [aidp_row] if ids == [6] else [])

        def read_tools(agent_id, version_no, tenant_id, names):
            assert (agent_id, version_no, names) == (8, 4, [catalog_name, "ind_aidp_search", "create_file", *([system_name] if system_class else [])])
            return enabled if tenant_id == "tenant-a" else []

        for module in (agent_snapshot, prepared_local_tool):
            monkeypatch.setattr(module, "read_bound_local_tools", read_tools)
        model = create_model_config_from_record(model_record)
        agent = AgentConfig(
            agent_id=8, version_no=4, name="eval", description="Scoped tool",
            prompt_templates={"system_prompt": "Evaluate the search"}, model_name=model.cite_name,
            tools=[
                dify_tool, plugin_tool,
                build_local_tool(aidp_row, "en", None, None), build_local_tool(file_row, "en", None, None),
                *[build_local_tool(item, "en", None, None) for item in system_rows],
            ],
        )
        prepared = evaluation_snapshot.compile_snapshot(
            agent, [model], "question", None, tenant_id="tenant-a", conversation_id=-60, language="en",
        )
        assert isinstance(prepared, PreparedEvaluationRun)
        search = next(tool for tool in prepared.resource.tools if tool.tool_id == (catalog_name if catalog_name == "dify_search" else "sdk_local:" + catalog_name))
        assert search.parameters["search_overrides"] == {"top_k": 7}
        for secret in (
            provider_url, "synthetic-runtime-dify-key", "fixture-private-dataset",
            "synthetic-private-aidp-key", "private-aidp-kb", "provider-fixture", "return value * 2",
            "local-private-model-body", "configured-file-tool",
        ):
            assert secret not in prepared.model_dump_json()

        client = AgentOSClient(runtime_url, lambda **kwargs: _local_http_client(**kwargs))
        result = await client.run_prepared_evaluation(prepared, "user-a", "tenant-a")
        assert result.events == [
            {"type": "thought", "content": "lookup"}, {"type": "final_answer", "content": "scoped Dify result"},
        ]
        image_url, = image_refs
        assert image_url.startswith("/api/ind-aidp/images/")
        image = await independent_aidp_proxy.fetch_ind_aidp_image_impl(image_url.rsplit("/", 1)[-1])
        assert image == (b"fixture-png", "image/png", "private, max-age=3600")
        assert next(tool for tool in prepared.resource.tools if tool.tool_id == "langchain").version == "1"
        invalid = prepared.model_copy(deep=True)
        tuning = next(tool for tool in invalid.resource.tools if tool.tool_id == (catalog_name if catalog_name == "dify_search" else "sdk_local:" + catalog_name))
        tuning.parameters["search_overrides"]["api_key"] = "invalid-request-key"
        with pytest.raises(RuntimeUpstreamError) as invalid_override:
            await client.run_prepared_evaluation(invalid, "user-a", "tenant-a")
        assert invalid_override.value.status_code == 422
        plugin.write_text('raise AssertionError("changed plugin must not execute")\n', encoding="utf-8")
        with pytest.raises(RuntimeUpstreamError) as changed_plugin:
            await client.run_prepared_evaluation(prepared, "user-a", "tenant-a")
        assert changed_plugin.value.status_code == 409
        assert "AGENTOS_LANGCHAIN_REVISION_MISMATCH" in changed_plugin.value.content.decode()
        plugin.write_bytes(original_plugin)
        file_row["instance_params"]["init_path"] = str(tmp_path / "different-path")
        with pytest.raises(RuntimeUpstreamError) as changed_workspace:
            await client.run_prepared_evaluation(prepared, "user-a", "tenant-a")
        assert changed_workspace.value.status_code == 409
        assert "AGENTOS_LOCAL_TOOL_REVISION_MISMATCH" in changed_workspace.value.content.decode()
        file_row["instance_params"].clear()
        model_record["update_time"] = "revision-2"
        with pytest.raises(RuntimeUpstreamError) as changed_body:
            await client.run_prepared_evaluation(prepared, "user-a", "tenant-a")
        assert changed_body.value.status_code == 409
        assert json.loads(changed_body.value.content)["detail"]["code"] == "MODEL_REVISION_MISMATCH"
        model_record["update_time"] = "revision-1"
        row["instance_params"]["top_k"] = 9
        with pytest.raises(RuntimeUpstreamError) as changed:
            await client.run_prepared_evaluation(prepared, "user-a", "tenant-a")
        assert changed.value.status_code == 409
        assert "AGENTOS_LOCAL_TOOL_REVISION_MISMATCH" in changed.value.content.decode()
        with pytest.raises(RuntimeUpstreamError) as other_tenant:
            await client.run_prepared_evaluation(prepared, "user-a", "tenant-b")
        assert other_tenant.value.status_code == 404
        enabled.clear()
        with pytest.raises(RuntimeUpstreamError) as disabled:
            await client.run_prepared_evaluation(prepared, "user-a", "tenant-a")
        assert disabled.value.status_code == 404
        assert "AGENTOS_LOCAL_TOOL_NOT_FOUND" in disabled.value.content.decode()

    assert calls == [("Bearer synthetic-runtime-dify-key", "fixture query", 7)]
    assert aidp_calls == [
        ("search", "Bearer synthetic-private-aidp-key", ["private-aidp-kb"]),
        ("image", "Bearer synthetic-private-aidp-key"),
    ]


@pytest.mark.stage("D3")
@pytest.mark.case_id("AOS-TRANSPORT-D3-001")
@pytest.mark.parametrize("top_k", [None, "7", "0"])
@pytest.mark.asyncio
async def test_knowledge_legacy_top_k_over_signed_agentos(monkeypatch, tmp_path, top_k):
    with monkeypatch.context() as evaluation_patches:
        await _assert_prepared_evaluation_over_signed_http(evaluation_patches, tmp_path, legacy_top_k=top_k)


@pytest.mark.stage("D3")
@pytest.mark.case_id("AOS-TRANSPORT-D3-001")
@pytest.mark.parametrize("analysis_name", ["tenant_image", "mcp"])
@pytest.mark.asyncio
async def test_analysis_catalog_alias_over_signed_agentos(monkeypatch, tmp_path, analysis_name):
    with monkeypatch.context() as evaluation_patches:
        await _assert_prepared_evaluation_over_signed_http(evaluation_patches, tmp_path, analysis_name=analysis_name)


@pytest.mark.stage("D3")
@pytest.mark.case_id("AOS-TRANSPORT-D3-001")
@pytest.mark.parametrize("knowledge_name", ["tenant_kb", "mcp"])
@pytest.mark.asyncio
async def test_knowledge_catalog_alias_over_signed_agentos(monkeypatch, tmp_path, knowledge_name):
    with monkeypatch.context() as evaluation_patches:
        await _assert_prepared_evaluation_over_signed_http(evaluation_patches, tmp_path, knowledge_name=knowledge_name)


@pytest.mark.stage("D3")
@pytest.mark.case_id("AOS-TRANSPORT-D3-001")
def test_workbench_knowledge_search_reauthorizes_snapshot(monkeypatch):
    from fastapi import HTTPException

    from agentos.knowledge.protocol import KnowledgeSearchHit
    from agentos.protocol import ToolBinding
    from management.api.knowledge_base.agentos_authorization import create_knowledge_authorization_router
    from management.services.knowledge_base import search_authorization
    from management.services.knowledge_base.file import reader as file_reader
    from permission.authorization import dac, knowledge_search
    from permission.authorization.grants import GrantAction, GrantRecord, GrantScope
    from runtime.agentos.prepared import knowledge as prepared_knowledge
    from tools.snapshot.portable import compile_portable_tool_records

    monkeypatch.setattr(environment, "JWT_SECRET", "synthetic-workbench-knowledge-key")
    actor = ServicePrincipal("user-a", "tenant-a")
    row = {
        "knowledge_id": 90, "index_name": "kb-mounted", "created_by": "owner",
        "group_ids": "[42]", "ingroup_permission": "READ_ONLY", "knowledge_sources": "elasticsearch",
        "embedding_model_id": 91, "deletion_request": None,
    }
    identity = {"tenant_id": actor.tenant_id, "user_roles": ["DEV"]}, [42]
    grants = [GrantRecord(GrantScope.GROUPS, GrantAction.VIEW, 42)]
    embedding = {"model_id": 91, "tenant_id": actor.tenant_id, "model_type": "embedding",
                 "delete_flag": "N", "update_time": "revision-1"}
    scope = SimpleNamespace(service_role="management", system=False, resource_prefix=None,
                            actor_id=actor.user_id, tenant_id=actor.tenant_id)
    port = SimpleNamespace(scope=scope, query=lambda *args, **kwargs: SimpleNamespace(
        items=[dict(row, resource_tenant_id=actor.tenant_id)], next_cursor=None,
    ))

    @contextmanager
    def ports(principal, *, context):
        assert principal == actor
        yield port, port, None

    def attach_grants(rows):
        for record in rows:
            record["knowledge_grants"] = list(grants)
        return rows

    monkeypatch.setattr(file_reader.KnowledgeFileAuthorization, "identity", lambda self, *, context: identity)
    monkeypatch.setattr(file_reader, "attach_knowledge_grants", attach_grants)
    monkeypatch.setattr(search_authorization, "KnowledgeFileReader", lambda: file_reader.KnowledgeFileReader(ports=ports))
    monkeypatch.setattr(dac, "get_role_permissions", lambda *args, **kwargs: {"kb:view"})
    monkeypatch.setattr(knowledge_search, "read_knowledge_search_actor", lambda *args: identity)
    monkeypatch.setattr(knowledge_search, "read_knowledge_search_records", lambda *args: [
        dict(row, tenant_id=actor.tenant_id, knowledge_name="Mounted knowledge", knowledge_grants=list(grants)),
    ])
    monkeypatch.setattr(knowledge_search, "get_model_by_model_id", lambda *args: embedding)
    monkeypatch.setattr(prepared_knowledge, "get_model_by_model_id", lambda *args: embedding)

    tool, = compile_portable_tool_records(
        [], agent_id=81, version_no=3, tenant_id=actor.tenant_id, user_id=actor.user_id,
        agent_name="workbench_main", language="en", runtime_knowledge_tools=[{
            "class_name": "KnowledgeBaseSearchTool", "name": "knowledge_base_search", "source": "local",
            "params": [{"name": "index_names", "default": ["kb-mounted"]}],
        }],
    )
    binding = ToolBinding(tool_id=tool.name, version="2", parameters=tool.metadata["prepared_knowledge_search"])
    queries = []

    async def search(self, payload, principal, *, context):
        assert payload.knowledge_ids == [90] and principal == actor
        await self._grant(payload, principal)
        queries.append(payload.query)
        return SimpleNamespace(data_revisions={90: "data-revision"}, hits=[KnowledgeSearchHit(
            knowledge_id=90, file_id="a" * 32, file_version=1, chunk_id="one", content="mounted-document",
            filename="mounted.txt", score=1.0, score_kind="hybrid", public_document={"path_or_url": "mounted.txt"},
        )])

    async def verify(self, resources, revisions, principal, *, context, **kwargs):
        assert [resource.knowledge_id for resource in resources] == [90] and revisions == {90: "data-revision"}

    monkeypatch.setattr(prepared_knowledge.KnowledgeSearchService, "search", search)
    monkeypatch.setattr(prepared_knowledge.KnowledgeSearchService, "verify_data_revisions", verify)
    management = FastAPI()
    management.include_router(create_knowledge_authorization_router(), prefix="/api")
    with serve(management) as management_url:
        callback = AgentOSClient(management_url, _local_http_client)
        monkeypatch.setattr(prepared_knowledge, "default_service", lambda: SimpleNamespace(client=callback, models=None))
        configured = prepared_knowledge.materialize_knowledge_search([binding], actor)[tool.name]
        assert "mounted-document" in build_sdk_local_tool(configured).forward("facts")

        grants.append(GrantRecord(GrantScope.GROUPS, GrantAction.VIEW, 43))
        with pytest.raises(HTTPException) as error:
            prepared_knowledge.materialize_knowledge_search([binding], actor)
        assert error.value.status_code == 409
        assert error.value.detail == {"code": "AGENTOS_KNOWLEDGE_REVISION_MISMATCH"}
    assert queries == ["facts"]


async def _assert_prepared_evaluation_over_signed_http(monkeypatch, tmp_path, *, legacy_top_k=4, analysis_name="analyze_image", knowledge_name="knowledge_base_search"):
    from types import SimpleNamespace
    from web.server import agent_attachments
    from contracts.file.tickets import issue_object_ticket, open_object_ticket
    from tools.snapshot.model_bindings import create_model_config_from_record
    from nexent.core.agents.orchestration.builtin_tools import build_parallel_executor_tool_config
    from tools.local import aidp_images as ind_aidp_images
    from tools.local.execution import build_local_tool
    from management.services.knowledge_base.providers import aidp as independent_aidp_proxy
    from management.services.agent.runtime import client as runtime_client
    from tools.snapshot import analysis
    from management.services.agent.preparation import evaluation_snapshot, knowledge_search, tools
    from management.services.knowledge_base import permission as knowledge_permission
    from tools.snapshot.a2a import build_external_agent_config
    from nexent.core.agents.contracts.config import AgentConfig, ToolConfig
    from nexent.core.agents.cores.smolagents.agent import NexentAgent
    from permission.authorization import rbac
    from permission.authorization.grants import GrantAction, GrantRecord, GrantScope
    from runtime.agentos.prepared import analysis as prepared_analysis, attachments as prepared_attachments, evaluation as prepared_evaluation, knowledge as prepared_knowledge, local_tool as prepared_local_tool, mcp as prepared_mcp, skills as prepared_skills
    from tools.local.registry import LocalExecutionRegistry

    key = "synthetic-prepared-evaluation-fixture-secret"
    monkeypatch.setattr(environment, "JWT_SECRET", key)
    monkeypatch.setattr(environment, "GATEWAY_SIGNING_SECRET", key)
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_DEFAULT_LEVEL", "docker")
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_DEFAULT_SCOPE", "session")
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_AUTO_SYNC_OUTPUTS", False)
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_WORKSPACE_MODE", "legacy")

    monkeypatch.setattr(agent_attachments, "MINIO_DEFAULT_BUCKET", "bucket")
    monkeypatch.setattr(prepared_attachments, "NORTHBOUND_EXTERNAL_URL", "https://gateway.invalid")
    signed_files = []

    tickets = {}

    def issue(key, ttl, *, secret):
        ticket = issue_object_ticket(key, ttl, secret=secret)
        assert open_object_ticket(ticket, secret=secret) == key
        signed_files.append(key)
        tickets[key] = ticket
        return ticket

    monkeypatch.setattr(prepared_attachments, "JWT_SECRET", key)
    monkeypatch.setattr(prepared_attachments, "issue_object_ticket", issue)
    lookups = []
    invocations = []
    skill_stages = []
    registry = LocalExecutionRegistry()
    monkeypatch.setattr(prepared_evaluation, "agent_run_manager", registry)

    def lookup(model_id, tenant_id):
        lookups.append((model_id, tenant_id))
        return record

    record = {
        "model_id": 11, "tenant_id": "tenant-a", "delete_flag": "N", "model_type": "llm", "model_name": "provider-model",
        "model_repo": None, "display_name": "evaluation_llm", "api_key": "only-in-runtime",
        "base_url": "https://provider.example/v1", "update_time": "revision-1",
    }

    external_row = {
        "external_agent_id": 19, "name": "External", "description": "Authorized peer",
        "agent_url": "https://external.example/private",
        "security_schemes": {"auth": {"scheme": "Bearer"}},
        "security_requirements": [{"schemes": {"auth": []}}],
        "security_credentials": {"auth": "local-peer-token"},
    }
    external = build_external_agent_config(external_row, external_row["agent_url"])
    external_reads = []

    def read_external(parent_id, tenant_id, ids):
        external_reads.append((parent_id, tenant_id, ids))
        return {19: external_row} if tenant_id == "tenant-a" else {}

    monkeypatch.setattr(prepared_evaluation, "read_external_agent_bindings", read_external)

    mcp_tool = {
        "tool_instance_id": 27, "name": "catalog_lookup", "class_name": "catalog_lookup",
        "origin_name": "catalog_lookup", "description": "Catalog", "inputs": None, "output_type": "object",
        "usage": "catalog", "params": [
            {"name": "scope", "default": "private-tool-default"}, {"name": "limit", "default": 3},
        ], "instance_params": {},
    }
    mcp_server = {
        "mcp_id": 32, "mcp_name": "catalog", "mcp_server": "https://mcp.example/private",
        "authorization_token": "runtime-mcp-token", "custom_headers": None, "enabled": True,
    }

    def read_mcp_tools(agent_id, version_no, tenant_id, names):
        assert (agent_id, version_no) == (7, 2)
        assert "catalog_lookup" in names
        return [mcp_tool] if tenant_id == "tenant-a" else []

    for module in (agent_snapshot, prepared_mcp):
        monkeypatch.setattr(module, "read_bound_mcp_tools", read_mcp_tools)
        monkeypatch.setattr(module, "read_mcp_execution_servers", lambda tenant_id: [mcp_server])

    skill_root = tmp_path / "skills"
    skill_dir = skill_root / "tenant-a" / "summarize"
    (skill_dir / "config").mkdir(parents=True)
    guide = skill_dir / "SKILL.md"
    guide.write_text("---\nname: summarize\ndescription: Summarize\n---\nRuntime skill guide", encoding="utf-8")
    (skill_dir / "config" / "config.yaml").write_text("keep: true\nvalue: default", encoding="utf-8")
    skill = {"instance_id": 51, "name": "summarize", "description": "Summarize", "config": {"value": "local-secret"}}
    derived_tool = {
        **mcp_tool, "tool_id": 52, "skill_instance_ids": [51], "name": "skill_lookup",
        "class_name": "skill_lookup", "origin_name": "skill_lookup",
        "params": [{"name": "scope", "default": "private-skill-tool-value"}, {"name": "limit", "default": 5}],
    }

    def read_derived(agent_id, version_no, tenant_id, names):
        assert (agent_id, version_no, names) == (7, 2, ["skill_lookup"])
        return [derived_tool] if tenant_id == "tenant-a" else []

    for module in (agent_snapshot, prepared_mcp):
        monkeypatch.setattr(module, "read_skill_derived_mcp_tools", read_derived)

    monkeypatch.setattr(tools, "_resolve_runtime_tool_records", lambda **_: [
        {**row, "source": "mcp"} for row in (mcp_tool, derived_tool)
    ])
    monkeypatch.setattr(tools, "search_agent_info_by_agent_id", lambda **_: {"name": "evaluation_agent"})
    catalog_lookup, skill_lookup = await tools.create_tool_config_list(
        7, "tenant-a", "user-a", version_no=2, portable_evaluation=True,
        tool_params={"agents": {"evaluation_agent": {"tools": {
            "catalog_lookup": {"limit": 8}, "skill_lookup": {"limit": 9},
        }}}},
    )

    skill_metadata = {"agent_id": 7, "version_no": 2, "tenant_id": "tenant-a"}
    skill_tools = [
        ToolConfig(
            class_name=class_name, name=name, source="builtin", usage="builtin", metadata=skill_metadata,
            params={"local_skills_dir": str(skill_root), "authorized_skill_names": ["summarize"], **params},
        )
        for class_name, name, params in [
            ("RunSkillScriptTool", "run_skill_script",
             {"workspace_path": None, "isolated_skills_root": False}),
            ("ReadSkillMdTool", "read_skill_md", {"isolated_skills_root": False}),
            ("ReadSkillConfigTool", "read_skill_config", {"config_overrides": {"summarize": skill["config"]}}),
        ]
    ]

    def read_skills(agent_id, version_no, tenant_id):
        assert (agent_id, version_no) == (7, 2)
        return [skill] if tenant_id == "tenant-a" else []

    monkeypatch.setattr(environment, "CONTAINER_SKILLS_PATH", str(skill_root))
    monkeypatch.setattr(prepared_evaluation, "AGENT_WORKSPACE_ROOT", str(tmp_path / "runs"))
    monkeypatch.setattr(agent_snapshot, "read_bound_skills", read_skills)
    monkeypatch.setattr(prepared_skills, "read_bound_skills", read_skills)

    derived_local = {
        "tool_id": 54, "skill_instance_ids": [51], "name": "dify_search", "class_name": "DifySearchTool",
        "source": "local", "description": "Skill lookup", "inputs": None, "usage": None, "output_type": "string",
        "instance_params": {}, "params": [{"name": name, "default": value} for name, value in {
            "server_url": "https://derived-provider.invalid/v1", "api_key": "private-skill-local-key",
            "dataset_ids": '["derived-private-dataset"]', "top_k": 3,
        }.items()],
    }

    derived_aidp = {
        **derived_local, "tool_id": 55, "name": "ind_aidp_search", "class_name": "IndependentAidpSearchTool",
        "params": [{"name": name, "default": value} for name, value in {
            "server_url": "https://derived-aidp.invalid", "api_key": "private-derived-aidp-key",
            "tenant_id": "derived-provider", "kds_list": ["derived-image-kb"],
        }.items()],
    }

    def read_local_skill_tool(agent_id, version_no, tenant_id, names):
        assert (agent_id, version_no) == (7, 2)
        return [row for row in (derived_local, derived_aidp) if row["name"] in names and tenant_id == "tenant-a"]

    monkeypatch.setattr(ind_aidp_images, "IND_AIDP_IMAGE_SIGNING_KEY", "synthetic-derived-image-signing")
    monkeypatch.setattr(agent_snapshot, "read_bound_local_tools", lambda *_: [])
    for module in (agent_snapshot, prepared_local_tool, independent_aidp_proxy):
        monkeypatch.setattr(module, "read_skill_derived_local_tools", read_local_skill_tool)

    # Each knowledge row carries the grant records of its index, as the shared
    # read model attaches them; the legacy columns no longer decide access.
    knowledge_row = {
        "knowledge_id": 90, "index_name": "kb-open", "knowledge_name": "Open", "tenant_id": "tenant-a",
        "created_by": "owner", "group_ids": "42", "ingroup_permission": "READ_ONLY", "embedding_model_id": 91,
        "knowledge_grants": [GrantRecord(GrantScope.GROUPS, GrantAction.VIEW, 42)],
    }
    blocked_knowledge = dict(
        knowledge_row, knowledge_id=92, index_name="kb-blocked", knowledge_name="Blocked", group_ids="43",
        knowledge_grants=[GrantRecord(GrantScope.GROUPS, GrantAction.VIEW, 43)],
    )
    embedding_row = dict(record, model_id=91, model_type="embedding", api_key="private-knowledge-embedding")
    groups = [42]
    knowledge_queries = []

    def read_knowledge(tenant_id, names):
        if tenant_id != "tenant-a":
            return []
        return [row for row in (knowledge_row, blocked_knowledge) if row["index_name"] in names]

    from fastapi import HTTPException
    from agentos.callbacks import read_agentos_callback
    from agentos.protocol import ManagementOperation, ModelMetadata
    from agentos.knowledge.protocol import (
        KnowledgeFileReference, KnowledgeSearchAuthorization, KnowledgeSearchGrant, KnowledgeSearchHit,
    )
    from contracts.model.selection import model_record_revision
    from tools.knowledge.search import knowledge_search_revision

    membership = {"tenant_id": "tenant-a", "user_role": "DEV"}
    monkeypatch.setattr(knowledge_permission, "get_user_tenant_by_user_id", lambda user_id: membership)
    monkeypatch.setattr(knowledge_permission, "query_group_ids_by_user_in_tenant",
                        lambda user_id, tenant_id, **_kwargs: list(groups))
    # A knowledge read also needs the caller's functional permission. The
    # controlled catalog holds what the role seeds give DEV for knowledge bases.
    monkeypatch.setattr(rbac, "_ensure_loaded", lambda: None)
    monkeypatch.setattr(rbac, "_points_for", lambda roles, tenant_id=None: frozenset().union(*({"DEV": {"kb:create", "kb:view", "kb:edit", "kb:delete"}}.get(role, ()) for role in roles)))
    selected = KnowledgeFileReference(knowledge_id=90, file_id="a" * 32, file_version=1)
    management = FastAPI()
    operation = ManagementOperation.KNOWLEDGE_SEARCH_AUTHORIZE

    @management.post("/api" + operation.value)
    async def authorize(request: Request):
        lookup, principal = await read_agentos_callback(
            request, operation, KnowledgeSearchAuthorization, secret=environment.JWT_SECRET,
        )
        assert lookup.knowledge_ids == [90]
        assert (principal.user_id, principal.tenant_id) == ("user-a", "tenant-a")
        if 42 not in groups:
            raise HTTPException(403)
        return KnowledgeSearchGrant(knowledge_bases=[dict(
            knowledge_id=90, collection="kb-open", resource_tenant_id="tenant-a",
            embedding_model_id=91, revision=knowledge_search_revision(knowledge_row),
        )])

    async def metadata(model_id, user_id, tenant_id):
        assert (model_id, user_id, tenant_id) == (91, "user-a", "tenant-a")
        return ModelMetadata(model_id=91, model_type="embedding", display_name="Embedding", revision=model_record_revision(embedding_row))

    async def search(self, payload, actor, *, context):
        assert payload.knowledge_ids == [90] and payload.selected_files == [selected]
        assert payload.search_mode == "accurate"
        knowledge_queries.append((payload.query, payload.top_k))
        rows = [("a" * 32, "authorized-document"), ("b" * 32, "secret-document")]
        hits = [KnowledgeSearchHit(knowledge_id=90, file_id=key, file_version=1, chunk_id="one",
                                   content=text, filename="allowed.txt", score=1.0, score_kind="accurate",
                                   public_document={"path_or_url": "reports/allowed.txt"})
                for key, text in rows if key in payload.file_ids]
        return SimpleNamespace(hits=hits, data_revisions={90: "v1"})

    async def verify(self, resources, revisions, actor, *, context, native_documents, selected_files,
                     include_grants_in_revision):
        assert include_grants_in_revision
        assert native_documents and selected_files == [selected] and revisions == {90: "v1"}

    monkeypatch.setattr(knowledge_search, "read_knowledge_search_records", read_knowledge)
    monkeypatch.setattr(knowledge_search, "prepare_tool_files", lambda *args, **kwargs: [selected])
    monkeypatch.setattr(knowledge_search.model_catalog, "get_model", metadata)
    monkeypatch.setattr(knowledge_permission, "get_user_tenant_by_user_id",
                        lambda user_id: {"tenant_id": "tenant-a", "user_role": "DEV"})
    monkeypatch.setattr(knowledge_permission, "query_group_ids_by_user_in_tenant",
                        lambda user_id, tenant_id: list(groups))
    monkeypatch.setattr(prepared_knowledge, "get_model_by_model_id", lambda mid, tenant: embedding_row
                        if (mid, tenant) == (91, "tenant-a") else None)
    monkeypatch.setattr(prepared_knowledge.KnowledgeSearchService, "search", search)
    monkeypatch.setattr(prepared_knowledge.KnowledgeSearchService, "verify_data_revisions", verify)
    kb_tool = ToolConfig(
        class_name="KnowledgeBaseSearchTool", name=knowledge_name, source="local",
        params={"index_names": ["kb-open", "kb-blocked"], "search_mode": "accurate", "top_k": legacy_top_k},
    )
    assert await knowledge_search.prepare_knowledge_search(kb_tool, "user-a", "tenant-a", ["reports/allowed.txt"])

    media_model = dict(record, model_id=93, model_type="vlm", api_key="private-image-model-key")
    media_adapter = object()
    media_assemblies = []

    def read_media_model(model_id, tenant_id):
        return media_model if (model_id, tenant_id) == (93, "tenant-a") else None

    def create_media_adapter(record, modality, slot, tenant_id):
        media_assemblies.append((record["model_id"], modality, slot, tenant_id))
        return media_adapter

    monkeypatch.setattr(agent_preparation_analysis, "get_model_by_model_id", read_media_model)
    monkeypatch.setattr(prepared_analysis, "get_model_by_model_id", read_media_model)
    monkeypatch.setattr(prepared_analysis, "get_adapter_from_config", create_media_adapter)
    image_tool = ToolConfig(
        class_name="AnalyzeImageTool", name=analysis_name, source="local", params={"selected_model_id": "93"},
    )
    assert analysis.prepare_analysis_tool(image_tool, "tenant-a")

    async def run(info, thread_manager):
        assert registry.get_agent_run_info(-42, "user-a") is info
        assert info.sandbox_config.level.value == "docker"
        assert info.sandbox_config.scope.value == "session"
        assert info.sandbox_config.output_dir.endswith("outputs")
        guidance, = info.agent_config.context_items
        assert guidance.id == "system:sandbox_workspace_guidance"
        assert "management-local-executor" not in guidance.content["text"]
        assert info.model_config_list[0].api_key == "only-in-runtime"
        assert info.agent_config.model_name == "evaluation_llm"
        assert info.model_config_list[0].temperature == 0.17
        child, = info.agent_config.worker_agents
        assert (child.agent_id, child.version_no, child.invocation_name, child.model_name) == (
            8, 5, "child_lookup", "evaluation_llm",
        )
        peer, = child.external_a2a_agents
        assert peer.url == "https://external.example/private"
        assert peer.custom_headers == {"Authorization": "Bearer local-peer-token"}
        by_name = {tool.name: tool for tool in info.agent_config.tools}
        assert list(by_name) == [
            "download_from_s3", "catalog_lookup", "parallel_executor",
            "run_skill_script", "read_skill_md", "read_skill_config", "skill_lookup", knowledge_name,
            analysis_name, "dify_search", "ind_aidp_search",
        ]
        parallel = build_sdk_local_tool(by_name["parallel_executor"])
        assert parallel.default_timeout_seconds == 47
        assert parallel.inputs["timeout"]["default"] == 47
        assert parallel.forward([]) == []
        def provider_call(scope, limit):
            return scope, limit

        sdk = SimpleNamespace(observer=info.observer, create_mcp_tool=lambda _: SimpleNamespace(forward=provider_call))
        for name, expected in (
            ("catalog_lookup", ("private-tool-default", 8)), ("skill_lookup", ("private-skill-tool-value", 9)),
        ):
            mcp = NexentAgent.create_tool(sdk, by_name[name])
            assert mcp.forward(scope="model-value", limit=1) == expected
        knowledge = build_sdk_local_tool(by_name[knowledge_name])
        assert knowledge.name == "knowledge_base_search"
        denied = json.loads(await asyncio.to_thread(knowledge.forward, "facts", ["Blocked"]))
        assert denied["results"] == [] and "no read permission" in denied["notice"]
        assert not knowledge_queries
        result = await asyncio.to_thread(knowledge.forward, "facts", ["Open", "Blocked"])
        assert "authorized-document" in result and "secret-document" not in result
        assert "no read permission" in result
        assert knowledge_queries == [("facts", max(1, min(int(legacy_top_k or 3), 100)))]
        image = build_sdk_local_tool(by_name[analysis_name])
        assert image.name == "analyze_image"
        assert image.selected_model_id == 93 and image.vlm_model is media_adapter
        skill_search = build_sdk_local_tool(by_name["dify_search"])
        assert (skill_search.api_key, skill_search.dataset_ids, skill_search.top_k) == (
            "private-skill-local-key", ["derived-private-dataset"], 3,
        )
        aidp_tool = build_sdk_local_tool(by_name["ind_aidp_search"])
        image_ref = aidp_tool.image_url_builder("derived-image-kb/p.png").rsplit("/", 1)[-1]
        image_payload = independent_aidp_proxy._decode_image_ref(image_ref)
        assert image_payload["skill_revision"]
        assert independent_aidp_proxy._resolve_image_credentials(image_payload) == (
            "https://derived-aidp.invalid", "private-derived-aidp-key", "derived-provider", "derived-image-kb/p.png",
        )
        derived_aidp["skill_instance_ids"] = [53]
        try:
            with pytest.raises(independent_aidp_proxy.IndependentAidpServiceError, match="changed"):
                independent_aidp_proxy._resolve_image_credentials(image_payload)
        finally:
            derived_aidp["skill_instance_ids"] = [51]
        with pytest.raises(PermissionError):
            image.forward(["s3:/bucket/attachments/user-b/denied.png"], "Inspect the image")
        reader = NexentAgent.create_builtin_tool(None, by_name["read_skill_md"])
        config_reader = NexentAgent.create_builtin_tool(None, by_name["read_skill_config"])
        stage = prepared_skills.skill_stage_path(info.workspace_path)
        assert stage.is_dir()
        assert not stage.is_relative_to(tmp_path / "runs")
        skill_stages.append(stage)
        assert "Runtime skill guide" in reader.forward("summarize")
        assert json.loads(config_reader.forward("summarize")) == {"keep": True, "value": "local-secret"}
        assert "not authorized" in config_reader.forward("other-skill").lower()
        host, = info.mcp_host
        assert host["headers"] == {"Authorization": "runtime-mcp-token"}
        assert host["allowed_tools"] == {"catalog_lookup": "catalog_lookup", "skill_lookup": "skill_lookup"}
        assert info.user_context["user_id"] == "user-a"
        assert "attachments/user-a/report.txt" in info.query
        assert info.query.endswith(case.query)
        assert all(f"attachments/user-a/{name}" in info.query for name in image_names)
        assert tickets["attachments/user-a/report.txt"] in info.history[0].content
        assert "earlier" in info.history[0].content
        assert [file["name"] for file in info.minio_files] == [*image_names, "report.txt"]
        access = info.agent_config.tools[0].metadata["validate_url_access"]
        access(["s3://bucket/attachments/user-a/allowed.txt"])
        with pytest.raises(PermissionError):
            access(["s3://bucket/attachments/user-b/denied.txt"])
        invocations.append((info.user_id, info.tenant_id, info.conversation_id))
        yield json.dumps({"type": "thought", "content": "step"})
        yield json.dumps({"type": "final_answer", "content": "answer"})

    monkeypatch.setattr(prepared_evaluation, "get_model_by_model_id", lookup)
    monkeypatch.setattr(prepared_evaluation, "agent_run", run)

    runtime = FastAPI(root_path="/api")
    runtime.add_middleware(GatewayIdentityMiddleware, audience="runtime", required=True)
    runtime.add_middleware(AgentOSMiddleware)
    runtime.include_router(create_evaluation_router())

    record = saved_llm_record(monkeypatch, record)
    model = create_model_config_from_record(record).model_copy(update={"temperature": 0.17})
    agent = AgentConfig(
        agent_id=7, version_no=2, name="evaluation_agent", description="Prepared evaluation",
        prompt_templates={"system_prompt": "Answer the query"}, model_name=model.cite_name,
        context_items=[{
            "id": "system:restricted_python_execution", "type": "system",
            "content": {"text": "management-local-executor"},
        }],
        worker_agents=[AgentConfig(
            agent_id=8, version_no=5, name="child", invocation_name="child_lookup",
            description="Static child", model_name=model.cite_name, tools=[], external_a2a_agents=[external],
        )],
        tools=[ToolConfig(
            class_name="DownloadFromS3Tool", name="download_from_s3", source="builtin", usage="builtin",
            params={"workspace_path": "/management/workspace"},
            metadata={"validate_url_access": lambda _urls: None},
        ), catalog_lookup, build_parallel_executor_tool_config(47), *skill_tools,
               skill_lookup, kb_tool, image_tool, build_local_tool(derived_local, "zh", None, None),
               build_local_tool(derived_aidp, "zh", None, None)],
    )
    monkeypatch.setattr(agent_snapshot_models, "get_model_records", lambda _filters, _tenant: [record])
    image_names = [f"photo-{index}.png" for index in range(16)] + ["photo-9070.png"]
    image_files = [
        {"name": name, "url": f"s3://bucket/attachments/user-a/{name}", "presigned_url": "stale-link"}
        for name in image_names
    ]
    case = EvaluationAgentRun(agent_id=7, version_no=2, query="question " + "q" * 11000, conversation_id=-42)
    request_input = build_evaluation_input(
        case.query, image_files, [SimpleNamespace(role="user", content="earlier", minio_files=[{
            "name": "report.txt", "url": "s3://bucket/attachments/user-a/report.txt",
            "presigned_url": "previous-link-from-history",
        }])], "user-a", "tenant-a",
    )
    prepared = evaluation_snapshot.compile_snapshot(
        agent, [model], case.query, None, tenant_id="tenant-a", conversation_id=-42, language="zh", run_input=request_input,
    )
    assert isinstance(prepared, PreparedEvaluationRun)
    assert "/management/workspace" not in prepared.model_dump_json()
    assert "only-in-runtime" not in prepared.model_dump_json()
    assert external_row["agent_url"] not in prepared.model_dump_json()
    assert "local-peer-token" not in prepared.model_dump_json()
    assert "management-local-executor" not in prepared.model_dump_json()
    assert prepared.resource.evaluation_options.render_executor_context
    assert "previous-link-from-history" not in prepared.model_dump_json()
    assert "runtime-mcp-token" not in prepared.model_dump_json()
    assert "private-tool-default" not in prepared.model_dump_json()
    assert "private-skill-tool-value" not in prepared.model_dump_json()
    assert {tool.version: tool.parameters["argument_overrides"]
            for tool in prepared.resource.tools if tool.tool_id == "mcp"} == {"1": {"limit": 8}, "2": {"limit": 9}}
    assert "private-knowledge-embedding" not in prepared.model_dump_json()
    assert "private-image-model-key" not in prepared.model_dump_json()
    assert "private-skill-local-key" not in prepared.model_dump_json()
    assert "derived-private-dataset" not in prepared.model_dump_json()
    assert "private-derived-aidp-key" not in prepared.model_dump_json()
    assert next(tool for tool in prepared.resource.tools if tool.tool_id == "ind_aidp_search").version == "2"
    assert next(tool for tool in prepared.resource.tools if tool.tool_id == "dify_search").version == "2"
    assert mcp_server["mcp_server"] not in prepared.model_dump_json()
    assert "local-secret" not in prepared.model_dump_json()
    assert "Runtime skill guide" not in prepared.model_dump_json()

    async def prepare(payload, user_id, tenant_id):
        assert (payload, user_id, tenant_id) == (case, "user-a", "tenant-a")
        return prepared

    monkeypatch.setattr(evaluation_snapshot, "prepare_evaluation_snapshot", prepare)
    with serve(management) as management_url, serve(runtime) as runtime_url:
        callback = AgentOSClient(management_url, lambda **kwargs: _local_http_client(**kwargs))
        monkeypatch.setattr(prepared_knowledge, "default_service",
                            lambda: SimpleNamespace(client=callback, models=None))
        agentos = AgentOSClient(runtime_url, lambda **kwargs: _local_http_client(**kwargs))
        monkeypatch.setattr(runtime_client, "_agentos_client", lambda: agentos)
        result = await runtime_client.forward_evaluation_case(case, "user-a", "tenant-a")
        assert result.answer == "answer"
        assert result.events == [
            {"type": "thought", "content": "step"}, {"type": "final_answer", "content": "answer"},
        ]
        assert "only-in-runtime" not in result.model_dump_json()
        expected_signatures = [f"attachments/user-a/{name}" for name in [*image_names, "report.txt"]]
        assert signed_files == expected_signatures
        invalid_parallel = prepared.model_copy(deep=True)
        parallel_binding = next(tool for tool in invalid_parallel.resource.tools if tool.tool_id == "parallel_executor")
        parallel_binding.parameters["default_timeout_seconds"] = 0
        with pytest.raises(RuntimeUpstreamError) as invalid:
            await agentos.run_prepared_evaluation(invalid_parallel, "user-a", "tenant-a")
        assert invalid.value.status_code == 422
        assert "AGENTOS_RESOURCE_UNSUPPORTED" in invalid.value.content.decode()
        assert invocations == [("user-a", "tenant-a", -42)]
        assert signed_files == expected_signatures * 2
        with pytest.raises(RuntimeUpstreamError) as foreign_attachment:
            await agentos.run_prepared_evaluation(prepared, "user-b", "tenant-a")
        assert foreign_attachment.value.status_code == 403
        assert "AGENTOS_ATTACHMENT_FORBIDDEN" in foreign_attachment.value.content.decode()
        assert signed_files == expected_signatures * 2
        with pytest.raises(RuntimeUpstreamError) as refused:
            await agentos.run_prepared_evaluation(prepared, "user-a", "tenant-b")
        assert refused.value.status_code == 404
        groups.clear()
        with pytest.raises(RuntimeUpstreamError) as revoked_knowledge:
            await agentos.run_prepared_evaluation(prepared, "user-a", "tenant-a")
        assert revoked_knowledge.value.status_code == 403
        assert "AGENTOS_KNOWLEDGE_FORBIDDEN" in revoked_knowledge.value.content.decode()
        groups.append(42)
        assert len(knowledge_queries) == 1
        # The v2 projection treats credentials as environment configuration:
        # rotation no longer fails v2-frozen bindings (covered by the revision
        # unit tests). Re-freeze the direct binding under the legacy v1 rule
        # so the legacy rotation 409 stays covered end-to-end.
        from tools.snapshot.mcp import build_mcp_tool, mcp_binding_identity, mcp_execution_revision, select_mcp_server

        legacy_tool = build_mcp_tool(mcp_tool)
        legacy_server_id, legacy_host = select_mcp_server([mcp_server], legacy_tool.usage, "tenant-a")
        direct_binding = next(
            tool for tool in prepared.resource.tools if tool.tool_id == "mcp" and tool.version == "1"
        )
        direct_binding.parameters["revision"] = mcp_execution_revision(
            "tenant-a", 7, 2, mcp_binding_identity(mcp_tool), legacy_tool,
            mcp_tool["origin_name"], legacy_server_id, legacy_host, projection="v1",
        )
        mcp_server["authorization_token"] = "rotated-mcp-token"
        with pytest.raises(RuntimeUpstreamError) as changed_mcp:
            await agentos.run_prepared_evaluation(prepared, "user-a", "tenant-a")
        assert changed_mcp.value.status_code == 409
        assert "AGENTOS_MCP_REVISION_MISMATCH" in changed_mcp.value.content.decode()
        mcp_server["authorization_token"] = "runtime-mcp-token"
        derived_tool["skill_instance_ids"] = [51, 53]
        with pytest.raises(RuntimeUpstreamError) as changed_derivation:
            await agentos.run_prepared_evaluation(prepared, "user-a", "tenant-a")
        assert changed_derivation.value.status_code == 409
        assert "AGENTOS_MCP_REVISION_MISMATCH" in changed_derivation.value.content.decode()
        derived_tool["skill_instance_ids"] = [51]
        derived_local["skill_instance_ids"] = [51, 53]
        with pytest.raises(RuntimeUpstreamError) as changed_local_derivation:
            await agentos.run_prepared_evaluation(prepared, "user-a", "tenant-a")
        assert changed_local_derivation.value.status_code == 409
        assert "AGENTOS_LOCAL_TOOL_REVISION_MISMATCH" in changed_local_derivation.value.content.decode()
        derived_local["skill_instance_ids"] = [51]
        original_guide = guide.read_bytes()
        guide.write_text("file revision changed", encoding="utf-8")
        with pytest.raises(RuntimeUpstreamError) as changed_skill:
            await agentos.run_prepared_evaluation(prepared, "user-a", "tenant-a")
        assert changed_skill.value.status_code == 409
        assert "AGENTOS_SKILL_REVISION_MISMATCH" in changed_skill.value.content.decode()
        guide.write_bytes(original_guide)
        media_model["update_time"] = "revision-2"
        assemblies_before_rejection = list(media_assemblies)
        with pytest.raises(RuntimeUpstreamError) as changed_media:
            await agentos.run_prepared_evaluation(prepared, "user-a", "tenant-a")
        assert changed_media.value.status_code == 409
        assert "AGENTOS_ANALYSIS_MODEL_REVISION_MISMATCH" in changed_media.value.content.decode()
        assert media_assemblies == assemblies_before_rejection
        media_model["update_time"] = "revision-1"
        external_row["security_credentials"] = {"auth": "rotated-token"}
        with pytest.raises(RuntimeUpstreamError) as changed:
            await agentos.run_prepared_evaluation(prepared, "user-a", "tenant-a")
        assert changed.value.status_code == 409
        assert "AGENTOS_EXTERNAL_AGENT_REVISION_MISMATCH" in changed.value.content.decode()

        async with httpx.AsyncClient(trust_env=False, timeout=10) as client:
            response = await client.post(
                f"{runtime_url}/api{AgentOperation.EVALUATION_CASE.value}", content=prepared.model_dump_json(),
            )
            assert response.status_code == 401

    assert lookups == [(11, "tenant-a")]
    assert media_assemblies and set(media_assemblies) == {(93, "vlm", "vlm", "tenant-a")}
    assert external_reads == [(8, "tenant-a", [19]), (8, "tenant-a", [19])]
    assert invocations == [("user-a", "tenant-a", -42)]
    assert registry.get_agent_run_info(-42, "user-a") is None
    assert skill_stages and not any(stage.exists() for stage in skill_stages)


async def _assert_resume_over_signed_http(monkeypatch):
    from infrastructure.rdb.agent_admission import AdmissionScopeError
    from infrastructure.redis.agent_events import START
    from management.api.agent import conversation_run
    from management.services.agent.prepared import turn as prepared_turn
    from management.services.agent.runtime import client as runtime_client
    from runtime.agentos.lifecycle import commands as resume

    run_id = "1" * 32
    reads = []
    inspections = []
    active_calls = []
    resolution = None
    execution_status = "running"

    async def control_io(_task, function, *args, lane=None, owner=None, **kwargs):
        return function(*args, **kwargs)

    class Journal:
        def __init__(self, tenant_id, user_id, conversation_id, requested_run_id):
            assert (tenant_id, user_id, conversation_id, requested_run_id) == ("tenant-a", "user-a", 42, run_id)

        async def replay(self, after_id):
            reads.append(after_id)
            if after_id == START:
                return (
                    [(START, {"kind": "start"})],
                    [("1-0", {"kind": "chunk", "data": "data: earlier\n\n"}),
                     ("2-0", {"kind": "chunk", "data": "data: replay\n\n"})],
                    [("2-0", {"kind": "chunk", "data": "data: replay\n\n"})],
                )
            return (
                [("1-0", {"kind": "chunk", "data": "data: earlier\n\n"})],
                [("2-0", {"kind": "chunk", "data": "data: replay\n\n"})],
                [("2-0", {"kind": "chunk", "data": "data: replay\n\n"})],
            )

        async def run_state(self):
            return "2-0", "running", False

        async def wait(self, after_id):
            reads.append(after_id)
            return [
                ("3-0", {"kind": "chunk", "data": "data: live\n\n"}),
                ("4-0", {"kind": "terminal", "status": "completed"}),
            ]

    monkeypatch.setattr(resume, "_control_io", control_io)
    monkeypatch.setattr(resume, "runtime_state_service", SimpleNamespace(enabled=True))
    monkeypatch.setattr(resume, "AsyncRunJournal", Journal)
    monkeypatch.setattr(
        resume, "conversation_belongs_to",
        lambda conversation_id, *, user_id, tenant_id: (conversation_id, user_id, tenant_id) == (42, "user-a", "tenant-a"),
    )

    runtime = FastAPI(root_path="/api")
    runtime.add_middleware(GatewayIdentityMiddleware, audience="runtime", required=True)
    runtime.add_middleware(AgentOSMiddleware)
    runtime.include_router(resume.create_run_lifecycle_router())

    def active(cid, user_id, tenant_id):
        assert (cid, user_id, tenant_id) == (42, "user-a", "tenant-a")
        active_calls.append(cid)
        return run_id

    def inspect(rid, user_id, tenant_id, cid, **_options):
        assert (rid, user_id, tenant_id, cid) == (run_id, "user-a", "tenant-a", 42)
        inspections.append(rid)
        return {
            "conversation_id": cid, "assistant_message_id": 61, "status": execution_status,
            "cancellation_requested": False,
        }

    def read_resume(cid, user_id, tenant_id):
        if (cid, user_id, tenant_id) != (42, "user-a", "tenant-a"):
            raise AdmissionScopeError
        return resolution

    def read_index(cid, mid, user_id, tenant_id):
        assert (cid, mid, user_id, tenant_id) == (42, 61, "user-a", "tenant-a")
        return 7

    monkeypatch.setattr(resume, "active_execution", active)
    monkeypatch.setattr(resume, "read_execution", inspect)
    monkeypatch.setattr(prepared_turn, "run_blocking", control_io)
    monkeypatch.setattr(turn_store, "read_cursorless_resume", read_resume)
    monkeypatch.setattr(turn_store, "read_legacy_resume_index", read_index)
    monkeypatch.setattr(conversation_run, "get_current_user_id", lambda token: ("user-a", token))
    management = FastAPI()
    management.include_router(conversation_run.router)

    with serve(runtime) as runtime_url:
        agentos = AgentOSClient(runtime_url, lambda **kwargs: _local_http_client(**kwargs))
        request = AgentResume(conversation_id=42, run_id=run_id, after_event_id=f"{run_id}:1")
        response = await agentos.resume(request, "user-a", "tenant-a")
        output = b"".join([chunk async for chunk in response.body_iterator])
        assert response.status_code == 200 and response.headers["X-AgentOS-Replay-Count"] == "1"
        assert output.decode() == (
            f"id: {run_id}:2\ndata: replay\n\n"
            f"id: {run_id}:3\ndata: live\n\n"
            f'id: {run_id}:4\nevent: agentos_terminal\ndata: {{"status": "completed"}}\n\n'
        )

        denied = await agentos.resume(request, "user-a", "tenant-b")
        assert denied.status_code == 404
        assert b"AGENTOS_RUN_NOT_FOUND" in b"".join([chunk async for chunk in denied.body_iterator])

        monkeypatch.setattr(runtime_client, "_agentos_client", lambda: agentos)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=management), base_url="http://management") as browser:
            body = {"query": "", "conversation_id": 42}
            legacy = await browser.post("/agent/run?resume=true", json=body, headers={"Authorization": "tenant-a"})
            execution_status = "completed"
            resolution = turn_store.LegacyResumeReceipt(run_id, 61, execution_status)
            monkeypatch.setattr(resume, "runtime_state_service", SimpleNamespace(enabled=False))
            closed = await browser.post("/agent/run?resume=true", json=body, headers={"Authorization": "tenant-a"})
            foreign = await browser.post("/agent/run?resume=true", json=body, headers={"Authorization": "tenant-b"})
            resolution = NO_ASSISTANT_MESSAGE
            empty = await browser.post("/agent/run?resume=true", json=body, headers={"Authorization": "tenant-a"})
        assert legacy.status_code == 200 and foreign.status_code == 403
        assert closed.status_code == 200 and closed.json() == {
            "status": "completed", "message": "Stream already completed: backend_completed",
        }
        assert empty.status_code == 200 and empty.json() == {
            "status": None, "message": "Stream already None: no_assistant_message",
        }
        assert legacy.headers["X-Stream-Status"] == "resumed" and legacy.headers["X-Last-Unit-Index"] == "8"
        assert "X-AgentOS-Replay-Count" not in legacy.headers
        assert legacy.text.split("\n\n") == [
            'event: stream_status\ndata: {"status": "resumed", "last_unit_index": 7, "replay_chunk_count": 2}',
            "data: earlier", "data: replay", "data: live",
            'event: stream_status\ndata: {"status": "completed", "last_unit_index": 7}', "",
        ]

    assert reads == ["1-0", "2-0", START, "2-0"]
    assert inspections == [run_id, run_id] and active_calls == [42]





async def _assert_run_lifecycle_over_signed_http(monkeypatch):
    from runtime.agentos.lifecycle import commands as resume

    first = AgentRunReference(conversation_id=42, run_id="1" * 32)
    next_run = AgentRunReference(conversation_id=42, run_id="2" * 32)
    states = {first.run_id: ("2-0", "running"), next_run.run_id: ("0-1", "starting")}
    requested = set()

    class Journal:
        def __init__(self, tenant_id, user_id, conversation_id, run_id):
            assert (tenant_id, user_id, conversation_id) == ("tenant-a", "user-a", 42)
            self.run_id = run_id

        async def run_state(self, request_stop=False):
            event, status = states[self.run_id]
            if request_stop and status in {"running", "starting"}:
                requested.add(self.run_id)
            return event, status, status in {"running", "starting"} and self.run_id in requested

    async def control_io(_task, function, *args, **kwargs):
        return function(*args, **kwargs)

    monkeypatch.setattr(resume, "_control_io", control_io)
    monkeypatch.setattr(resume, "read_execution", lambda *args, **kwargs: None)
    monkeypatch.setattr(resume, "AsyncRunJournal", Journal)
    monkeypatch.setattr(resume, "runtime_state_service", SimpleNamespace(enabled=True))
    monkeypatch.setattr(
        resume, "conversation_belongs_to",
        lambda conversation_id, *, user_id, tenant_id: (conversation_id, user_id, tenant_id) == (42, "user-a", "tenant-a"),
    )
    runtime = FastAPI(root_path="/api")
    runtime.add_middleware(GatewayIdentityMiddleware, audience="runtime", required=True)
    runtime.add_middleware(AgentOSMiddleware)
    runtime.include_router(resume.create_run_lifecycle_router())

    with serve(runtime) as runtime_url:
        agentos = AgentOSClient(runtime_url, lambda **kwargs: _local_http_client(**kwargs))
        state = await agentos.inspect_run(first, "user-a", "tenant-a")
        assert (state.status, state.latest_event_id, state.cancellation_requested) == ("running", f"{first.run_id}:2", False)

        for actor in (("other-user", "tenant-a"), ("user-a", "other-tenant")):
            for command in (agentos.inspect_run, agentos.stop_run):
                with pytest.raises(RuntimeUpstreamError) as denied:
                    await command(first, *actor)
                assert denied.value.status_code == 404
        assert not requested

        stop = await agentos.stop_run(first, "user-a", "tenant-a")
        assert stop.status == "running" and stop.cancellation_requested
        assert await agentos.stop_run(first, "user-a", "tenant-a") == stop
        states[first.run_id] = ("3-0", "stopped")
        terminal = await agentos.stop_run(first, "user-a", "tenant-a")
        assert (terminal.status, terminal.latest_event_id, terminal.cancellation_requested) == (
            "stopped", f"{first.run_id}:3", False,
        )
        next_state = await agentos.inspect_run(next_run, "user-a", "tenant-a")
        assert next_state.status == "starting" and next_state.latest_event_id is None and not next_state.cancellation_requested
        assert requested == {first.run_id}



@pytest.mark.stage("D3")
@pytest.mark.case_id("AOS-TRANSPORT-D3-001")
@pytest.mark.asyncio
async def test_runtime_public_stop_receives_gateway_identity(monkeypatch):
    from unittest.mock import AsyncMock

    from permission.identity.downstream import IDENTITY_HEADER, sign_identity
    from runtime.api.agent import stop as agent_stop

    monkeypatch.setattr(environment, "JWT_SECRET", "runtime-public-stop-fixture-secret")
    stopped = AsyncMock(return_value=SimpleNamespace(
        run_id="a" * 32, status="running", cancellation_requested=True,
    ))
    monkeypatch.setattr(agent_stop, "stop_queued_turn", lambda actor, run_id: False)
    monkeypatch.setattr(agent_stop, "stop_run", stopped)
    monkeypatch.setattr(agent_stop, "stop_queued_turn", lambda actor, run_id: False)
    public = FastAPI()
    public.include_router(agent_stop.router, prefix="/api")
    public.add_middleware(GatewayIdentityMiddleware, audience="runtime", required=True)
    path = "/api/agent/stop/" + "a" * 32
    principal = {"kind": "session", "user_id": "stop-user", "tenant_id": "stop-tenant"}
    with serve(public) as url:
        async with _local_http_client() as http:
            wrong_target = sign_identity(principal, "management", "GET", path, b"")
            unsigned = await http.get(url + path)
            misdirected = await http.get(url + path, headers={IDENTITY_HEADER: wrong_target})
            assert unsigned.status_code == misdirected.status_code == 401
            stopped.assert_not_awaited()

            signature = sign_identity(principal, "runtime", "GET", path, b"")
            response = await http.get(url + path, headers={IDENTITY_HEADER: signature})
            assert response.status_code == 200 and response.json()["cancellation_requested"] is True
            assert response.headers["cache-control"] == "no-store"
            stopped.assert_awaited_once_with(AgentStop(run_id="a" * 32), ServicePrincipal("stop-user", "stop-tenant"))


async def _assert_runtime_legacy_ingress_and_lifecycle(monkeypatch):
    from unittest.mock import patch
    from agentos.protocol import OPERATIONS_BY_PATH
    # These assertions probe the real router. The case does not own a trajectory archive.
    with patch("nexent.core.nlp.stopwords.load_stopwords"), \
            patch("runtime.execution.trajectory.configure_runtime_trajectory", return_value=None):
        from runtime.api.application import app
    retired = ["/internal/agentos/v1/compat/agent/" + leaf for leaf in
               ("run", "conversation-run", "stop", "debug-stop", "evaluation-case", "background", "inspect")]
    retired.append("/internal/agentos/v1/agent/background")
    registered = app.openapi()["paths"].keys()
    assert {"/agent/run", "/agent/stop/{run_id}"} <= registered
    assert not {"/agent/internal/northbound/run",
                "/agent/internal/northbound/stop/{conversation_id}"} & registered
    assert not set(retired) & set(OPERATIONS_BY_PATH)
    with serve(app) as url:
        async with _local_http_client() as http:
            for path in retired:
                for headers in ({}, {"Authorization": "Bearer invalid"}):
                    response = await http.post(url + "/api" + path, headers=headers, json={"query": "retired"})
                    assert response.status_code == 404



async def _assert_prepared_run_over_signed_http(monkeypatch, tmp_path):
    from datetime import datetime, timezone
    from pathlib import Path
    from unittest.mock import AsyncMock, Mock

    from contracts.agent.requests import AgentRequest
    from agentos.protocol import AgentMemoryReceipt, AgentMemoryStored, ManagementOperation, PreparedMemorySearch
    from contracts.conversation.messages import MessageSource
    from agentos.errors import RuntimeServiceUnavailableError
    from tools.snapshot.model_bindings import create_model_config_from_record
    from nexent.core.agents.orchestration.builtin_tools import build_store_memory_tool
    from infrastructure.rdb.agent_execution import ActiveExecutionError
    from infrastructure.redis.agent_events import START
    from management.api.agent import conversation_run
    from management.api.memory import agentos_callback as memory_api
    from management.services.agent.runtime import events as agentos_events
    from management.services.agent.prepared import projection as prepared_projection
    from management.services.agent.runtime import client as runtime_client
    from management.services.agent.preparation import evaluation_snapshot, run as compile_run
    from management.services.automation import runner as automation
    from management.services.memory import agentos_callback as memory_callback
    from nexent.core.agents.contracts.config import AgentConfig
    from nexent.core.agents.cores.smolagents.agent import NexentAgent
    from nexent.core.tools.run_skill_script_tool import RunSkillScriptTool
    from nexent.core.tools.store_memory_tool import StoreMemoryTool
    from nexent.core.tools.upload_to_s3_tool import UploadToS3Tool
    from runtime.agentos.memory import delivery as memory_delivery
    from runtime.agentos.prepared import evaluation as prepared_evaluation, memory as prepared_memory, run as prepared_run
    from runtime.agentos.lifecycle import commands as resume

    reference = AgentRunReference(conversation_id=42, run_id="a" * 32)
    actor = ServicePrincipal("user-a", "tenant-a")
    journal_events = []
    admissions = []
    calls = []
    finished = threading.Event()
    persisted = []
    uploaded = []
    search = PreparedMemorySearch(query="question", result="Found 1 memory")
    local_store = AsyncMock(return_value=AgentMemoryReceipt(memory_id=17, event="ADD"))
    monkeypatch.setattr(prepared_memory, "get_memory_store_service", lambda: SimpleNamespace(store=local_store))

    async def read_authorized_memory(operation, _read_records, selection, ids, *, deadline):
        assert operation == "prompt-memory-final-recheck"
        assert (selection.tenant_id, selection.user_id, selection.agent_id, selection.conversation_id) == (
            actor.tenant_id, actor.user_id, "7", "42",
        )
        assert ids == [29]
        return {29: {"content": "authorized preference"}}

    monkeypatch.setattr(prepared_memory, "optional_memory_io", read_authorized_memory)

    def owns(conversation_id, *, user_id, tenant_id):
        return (conversation_id, user_id, tenant_id) == (reference.conversation_id, actor.user_id, actor.tenant_id)

    def begin(identity):
        if not owns(identity.conversation_id, user_id=identity.user_id, tenant_id=identity.tenant_id):
            raise PermissionError()
        if admissions:
            raise ActiveExecutionError()
        admissions.append(identity)

    class Journal:
        def __init__(self, tenant_id, user_id, conversation_id, run_id, *, retain_for_projection=False):
            assert owns(conversation_id, user_id=user_id, tenant_id=tenant_id)
            assert run_id == reference.run_id
            self.retain_for_projection = retain_for_projection

        async def acknowledge_projection(self):
            assert len(persisted) == 1

        async def start(self):
            assert self.retain_for_projection
            journal_events.append((START, {"kind": "start"}))

        async def append(self, index, data):
            journal_events.append((f"{index}-0", {"kind": "chunk", "data": data}))

        async def repair_terminal(self, status):
            journal_events.append((f"{len(journal_events)}-0", {"kind": "terminal", "status": status}))
            finished.set()

        async def replay(self, after_id):
            index = next(i for i, (event_id, _) in enumerate(journal_events) if event_id == after_id)
            return [journal_events[index]], journal_events[index + 1:], journal_events[-1:]

    async def control_io(_task, function, *args, lane=None, owner=None, **kwargs):
        return function(*args, **kwargs)

    model_record = saved_llm_record(monkeypatch, {
        "model_id": 11, "tenant_id": actor.tenant_id, "model_type": "llm", "model_factory": "openai",
        "delete_flag": "N", "display_name": "test-model", "model_name": "test-model", "model_repo": None,
        "base_url": "http://provider.test/v1", "api_key": "synthetic-provider-secret",
        "update_time": "2026-11-10T00:00:00",
        "extra_params": {"enable_thinking": True, "__custom__": {"temperature": 0.1}},
    })

    def read_models(tenant_id, *, versions):
        assert tenant_id == actor.tenant_id
        versions[model_record["display_name"]] = (model_record["model_id"], model_record["update_time"])
        return [create_model_config_from_record(model_record)]

    async def compile_agent(**kwargs):
        assert kwargs["portable_evaluation"] and kwargs["version_no"] == 3
        assert kwargs["allow_memory_search"] is True
        assert kwargs["authorized_knowledge_tools"] == {(7, 3): {"knowledge_base_search": {"index_names": []}}}
        return AgentConfig(
            name="agent", description="", agent_id=7, version_no=3,
            model_name="test-model", prompt_templates={"system_prompt": "Answer"},
            tools=[build_store_memory_tool({"memory_service": object()})],
            context_items=[{
                "id": "memory:0", "type": "memory", "content": {"memory": "stale snapshot preference"},
                "metadata": {"authority": "retrieved"},
            }],
            pre_run_tool_events=search.observer_events(),
        )

    def read_conversation(conversation_id, *, user_id, tenant_id):
        if owns(conversation_id, user_id=user_id, tenant_id=tenant_id):
            return {
                "runtime_metadata": {"project": "demo"}, "runtime_metadata_version": 4,
                "model_parameter_preferences": {"11": {"temperature": 0.45}},
                "knowledge_scope": {"local": {"mode": "disabled"}, "aidp": {"mode": "disabled"}},
            }
        return None

    monkeypatch.setattr(evaluation_snapshot, "run_blocking", control_io)
    monkeypatch.setattr(evaluation_snapshot, "get_conversation", read_conversation)
    monkeypatch.setattr(evaluation_snapshot, "get_memory_switch", lambda user: user == actor.user_id)
    monkeypatch.setattr("management.services.knowledge_base.scope.snapshot_runtime_knowledge_tree", lambda *_: [{
        "agent_id": 7, "version_no": 3, "agent_name": "agent",
        "tools": [{
            "class_name": "KnowledgeBaseSearchTool", "name": "knowledge_base_search", "source": "local",
            "params": [{"name": "index_names", "default": ["kb-excluded"]}],
        }],
    }])

    execution_records = [{"record_type": "tool_result", "content": "previous tool output",
                          "tool_call_id": "completed-call", "invocation_id": None}]

    def read_history(conversation_id, boundary_id, user_id, tenant_id):
        assert (conversation_id, boundary_id, user_id, tenant_id) == (42, 23, actor.user_id, actor.tenant_id)
        return {
            "history_summary": {"unit_id": 51, "summary": {"markdown": "earlier"}, "covered_through_message_id": 20},
            "conversation_turns": [{"user_message": "previous query", "assistant_final_answer": "previous answer",
                                    "user_message_id": 21, "assistant_message_id": 22, "attachments": None,
                                    "execution_records": execution_records}],
        }

    monkeypatch.setattr(evaluation_snapshot, "get_historical_context", read_history)
    monkeypatch.setattr(agent_snapshot_models, "get_model_records", lambda *_args: [model_record])
    monkeypatch.setattr(compile_run, "load_agent_model_catalog", read_models)
    monkeypatch.setattr(compile_run, "query_current_version_no", lambda **kwargs: 3)
    monkeypatch.setattr(compile_run, "create_agent_config", compile_agent)
    monkeypatch.setattr(compile_run, "_ensure_agent_reasoning_snapshot", lambda **kwargs: None)
    monkeypatch.setattr(compile_run, "search_agent_info_by_agent_id", lambda **kwargs: {})
    monkeypatch.setattr(prepared_evaluation, "get_model_by_model_id", lambda *_args: model_record)
    monkeypatch.setattr(prepared_evaluation, "AGENT_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_DEFAULT_LEVEL", "local")
    def read_agent(agent_id, tenant_id, version_no=None):
        assert (agent_id, tenant_id, version_no) == (7, actor.tenant_id, 3)
        return {"agent_id": agent_id, "tenant_id": tenant_id, "created_by": actor.user_id, "model_ids": [11]}

    monkeypatch.setattr("infrastructure.rdb.agent_snapshot_records.search_agent_info_by_agent_id", read_agent)
    monkeypatch.setattr(
        evaluation_snapshot, "get_user_role_by_tenant",
        lambda *, user_id, tenant_id: ("DEV",) if (user_id, tenant_id) == (actor.user_id, actor.tenant_id) else (),
    )
    monkeypatch.setattr(
        "management.services.model.run.controls.get_model_by_model_id",
        lambda model_id, tenant_id: model_record if (model_id, tenant_id) == (11, actor.tenant_id) else None,
    )
    monkeypatch.setattr(
        "infrastructure.rdb.outlets.get_resolved_model_record",
        lambda model_id, tenant_id, **_: create_model_config_from_record(model_record).resolved_profile
        if (model_id, tenant_id) == (11, actor.tenant_id) else None,
    )
    async with memory_worker(monkeypatch, "memory-read"):
        request = await evaluation_snapshot.prepare_conversation_snapshot(
            AgentRequest(
                query="question", conversation_id=42, agent_id=7, version_no=3, enable_automation_tool=False,
            ),
            reference, actor.user_id, actor.tenant_id, language="en", current_user_message_id=23,
        )
    assert isinstance(request, PreparedAgentRun)
    assert request.resource.version_no == 3
    assert request.native_knowledge is True and "kb-excluded" not in request.model_dump_json()
    assert request.resource.memory_search == search
    assert request.resource.tools[0].parameters == {}
    assert "synthetic-provider-secret" not in request.model_dump_json()
    # A Runtime-selected hit carries a record ID so admission can recheck its body.
    selected_search = PreparedMemorySearch(
        query=search.query, result="", local_hits=[{"record_id": 29, "score": 0.9}],
    )
    request = request.model_copy(
        update={"resource": request.resource.model_copy(update={"memory_search": selected_search})},
    )

    async def hydrate(payload, signed_actor, materialize):
        assert payload == request and signed_actor == actor and materialize is prepared_run.prepare_run_snapshot
        return await asyncio.to_thread(materialize, payload, signed_actor)

    async def runner(info, **_kwargs):
        assert info.runtime_metadata == {"project": "demo"} and info.runtime_metadata_version == 4
        assert info.model_config_list[0].api_key == "synthetic-provider-secret"
        profile = info.model_config_list[0].resolved_profile
        assert profile.parameter_values["temperature"] == 0.45
        assert profile.parameter_values["enable_thinking"] is True
        assert all(entry["path"] != "/temperature" for entry in profile.extra_api_parameters)
        assert [item.id for item in info.context_input.items][-2:] == ["history_summary:51", "conversation_turn:21:22"]
        assert info.context_input.items[-1].content["execution_records"] == [
            {"unit_index": None, "execution_event": None} | record for record in execution_records
        ]
        memory_item = next(item for item in info.context_input.items if item.id == "memory:agent_short_term")
        assert "authorized preference" in memory_item.content["memory"]
        assert all(item.id != "memory:0" for item in info.context_input.items)
        store, = info.agent_config.tools
        tool = StoreMemoryTool(**store.metadata)
        assert "Stored successfully" in await asyncio.to_thread(tool.forward, "remembered")
        local_store.assert_awaited_once()
        scoped, owner = local_store.await_args.args
        assert (owner, scoped.agent_id, scoped.conversation_id, scoped.content) == (actor, 7, 42, "remembered")
        calls.append("started")
        yield '{"type":"thought","content":"step"}'
        yield '{"type":"final_answer","content":"answer"}'

        assert info.workspace_run_id == reference.run_id
        workspace = Path(info.workspace_path)
        output = workspace / "outputs" / "report.txt"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"report")
        published = []

        def save_fileobj(file_obj, key):
            uploaded.append((file_obj.read(), key))
            return True, "stored"

        agent = NexentAgent.__new__(NexentAgent)
        agent.workspace_path = str(workspace)
        agent.workspace_mapping = None
        uploader = UploadToS3Tool(
            workspace_path=str(workspace), user_id=actor.user_id, run_id=info.workspace_run_id,
            minio_client=SimpleNamespace(upload_fileobj=save_fileobj, default_bucket="bucket"),
        )
        agent.agent = SimpleNamespace(tools={"upload_to_s3": uploader})
        script = RunSkillScriptTool(
            observer=SimpleNamespace(add_message=lambda _agent, kind, content: published.append({
                "type": kind.value, "content": content,
            })),
            artifact_uploader=agent._upload_skill_artifacts, artifact_path_resolver=agent._resolve_skill_artifact_path,
        )
        script.skill_manager = Mock()
        script.skill_manager.load_skill.return_value = {"script_outputs": {"report.py": {"kind": "file"}}}
        script.skill_manager.run_skill_script.return_value = json.dumps({"status": "success", "artifacts": [{
            "kind": "file", "absolute_path": str(output), "file_name": "report.txt",
            "mime_type": "text/plain", "file_size_bytes": 6,
        }]})
        result = script.execute("skill", "report.py")
        assert "absolute_path" not in result and len(published) == 1
        yield json.dumps(published[0])
        yield json.dumps({"type": "history_summary", "content": json.dumps({
            "status": "accepted", "persist_status": "not_configured", "summary": {"markdown": "compact"},
            "covered_through_message_id": 22, "previous_summary_unit_id": 51,
        })})

    from tools.local.registry import LocalExecutionRegistry
    registry = LocalExecutionRegistry()
    monkeypatch.setattr(prepared_run, "agent_run_manager", registry)
    monkeypatch.setattr(prepared_run, "release_prepared_run", lambda info, cid, uid, status:
                        registry.unregister_agent_run(cid, uid, status, info))
    monkeypatch.setattr(prepared_run, "begin_execution", begin)
    monkeypatch.setattr(prepared_run, "track_execution", lambda _identity: None)
    def mark_running(identity, versions):
        assert identity.run_id == reference.run_id
        assert versions["runtime_metadata_version"] == 4 and versions["agent_version_no"] == 3
        return True

    monkeypatch.setattr(prepared_run, "mark_running", mark_running)
    monkeypatch.setattr(prepared_run, "finish_execution", lambda _identity, status: status == "completed")
    monkeypatch.setattr(prepared_run, "run_blocking", control_io)
    monkeypatch.setattr(prepared_run, "_wait_for_stop", lambda _identity: asyncio.Event().wait())
    monkeypatch.setattr(prepared_run, "load_prepared_run", hydrate)
    monkeypatch.setattr(prepared_run, "agent_run", runner)
    monkeypatch.setattr(resume, "conversation_belongs_to", owns)
    async def prepared_io(task, function, *args, lane, owner, **kwargs):
        finalizing = task in {"agentos-prepared-finish", "agentos-prepared-reject"}
        assert lane == ("run-finalization" if finalizing else "control-io")
        assert owner == "runtime"
        return function(*args, **kwargs)

    monkeypatch.setattr(prepared_run, "run_blocking", prepared_io)
    monkeypatch.setattr(resume, "_control_io", control_io)
    for module in (prepared_run, resume):
        monkeypatch.setattr(module, "runtime_state_service", SimpleNamespace(enabled=True))
        monkeypatch.setattr(module, "AsyncRunJournal", Journal)

    runtime = FastAPI(root_path="/api")
    runtime.add_middleware(GatewayIdentityMiddleware, audience="runtime", required=True)
    runtime.add_middleware(AgentOSMiddleware)
    runtime.include_router(prepared_run.create_prepared_run_router())
    runtime.include_router(resume.create_run_lifecycle_router())

    ingested = AsyncMock()
    memory_policy = Mock(return_value=True)
    monkeypatch.setattr(memory_callback, "run_blocking", control_io)
    monkeypatch.setattr(memory_callback, "conversation_belongs_to", owns)
    monkeypatch.setattr(memory_callback, "can_write_automatic_memory", memory_policy)
    monkeypatch.setattr(memory_callback, "_fanout_external_ingest", ingested)

    def read_memory(memory_id, tenant):
        if (memory_id, tenant) != (17, actor.tenant_id):
            return None
        local_store.assert_awaited_once()
        return {
            "tenant_id": tenant, "user_id": actor.user_id, "agent_id": "7", "layer": "agent",
            "memory_type": "short_term", "status": "active", "content": "committed memory",
        }

    monkeypatch.setattr(memory_callback, "get_memory_record", read_memory)

    def read_owned_memory(tenant_id, user_id, agent_id, conversation_id, memory_id, *, agent_version_no):
        assert (tenant_id, user_id, agent_id, conversation_id, agent_version_no) == (
            actor.tenant_id, actor.user_id, 7, 42, 3,
        )
        return read_memory(memory_id, tenant_id)

    delivered = AsyncMock()
    monkeypatch.setattr(memory_delivery, "run_blocking", control_io)
    monkeypatch.setattr(memory_delivery, "read_owned_stored_memory", read_owned_memory)
    monkeypatch.setattr(memory_delivery, "ingestion_service", lambda: SimpleNamespace(send_ingest_all_enabled=delivered))
    callback_app = FastAPI(root_path="/api")
    callback_app.add_middleware(GatewayIdentityMiddleware, audience="management", required=True)
    callback_app.include_router(memory_api.router)
    with serve(runtime) as runtime_url, serve(callback_app) as callback_url:
        operation = ManagementOperation.MEMORY_STORED
        notice = AgentMemoryStored(memory_id=17, agent_id=7, conversation_id=42)
        body = notice.model_dump_json().encode()
        token = sign_call(operation, body, actor)
        other_actor = ServicePrincipal(actor.user_id, "tenant-b")
        async with httpx.AsyncClient(base_url=callback_url, trust_env=False) as raw:
            for callback_body, credential, expected in (
                (body, None, 401),
                (body.replace(b"17", b"18"), token, 401),
                (body, sign_call(operation, body, other_actor), 404),
            ):
                headers = {"Authorization": f"Bearer {credential}"} if credential else {}
                rejected = await raw.post(f"/api{operation.value}", content=callback_body, headers=headers)
                assert rejected.status_code == expected
        ingested.assert_not_awaited()
        agentos = AgentOSClient(runtime_url, lambda **kwargs: _local_http_client(**kwargs))
        with pytest.raises(RuntimeUpstreamError) as foreign:
            await agentos.start_prepared_run(request, actor.user_id, "tenant-b")
        assert foreign.value.status_code == 404 and not admissions
        async with httpx.AsyncClient(base_url=runtime_url, trust_env=False) as raw:
            unauthorized = await raw.post(f"/api{AgentOperation.RUN.value}", json=request.model_dump(mode="json"))
            assert unauthorized.status_code == 401
        stored_run = {
            "run_id": 51, "runtime_run_id": reference.run_id, "status": "RUNNING",
            "task_id": 1, "trigger_type": "MANUAL", "conversation_id": 42,
            "user_id": actor.user_id, "tenant_id": actor.tenant_id,
            "started_at": datetime.now(timezone.utc),
        }
        task = {**stored_run, "status": "ACTIVE", "agent_id": 7, "instruction": "question"}
        recorded = []
        def record(run_id, values, user_id, *, expected_statuses, tenant_id):
            assert (run_id, user_id, tenant_id, expected_statuses) == (51, actor.user_id, actor.tenant_id, ["RUNNING"])
            recorded.append(values)
            stored_run.update(values)
            return stored_run.copy()

        async def prepare_automation(request_input, run_reference, user_id, tenant_id, **options):
            assert run_reference == reference and (user_id, tenant_id) == (actor.user_id, actor.tenant_id)
            assert options["current_user_message_id"] == 23
            assert recorded == [{"generated_prompt": "question", "user_message_id": 23}]
            assert stored_run.get("projection_message_index") is None
            return request

        real_start = agentos.start_prepared_run
        async def start_then_drop_ack(payload, user_id, tenant_id):
            assert stored_run["projection_message_index"] == 1 and stored_run["user_message_id"] == 23
            assert stored_run["projection_memory_agent_id"] == 7
            assert await real_start(payload, user_id, tenant_id) == reference
            raise RuntimeServiceUnavailableError("Synthetic dropped acknowledgement")

        monkeypatch.setattr(agentos, "start_prepared_run", start_then_drop_ack)
        def read_automation_conversation(conversation_id, *, user_id, tenant_id):
            assert (conversation_id, user_id, tenant_id) == (42, actor.user_id, actor.tenant_id)
            return {**read_conversation(conversation_id, user_id=user_id, tenant_id=tenant_id),
                    "selected_model_id": model_record["model_id"]}

        def validate_automation_model(model_id, tenant_id):
            assert (model_id, tenant_id) == (model_record["model_id"], actor.tenant_id)

        monkeypatch.setattr(automation, "run_blocking", control_io)
        monkeypatch.setattr(automation, "get_conversation", read_automation_conversation)
        monkeypatch.setattr(automation, "validate_selected_model", validate_automation_model)
        monkeypatch.setattr(automation, "_agentos_client", lambda: agentos)
        monkeypatch.setattr(automation, "_bound_agent_deleted", lambda agent_id, tenant_id: False)
        monkeypatch.setattr(automation, "prepare_conversation_snapshot", prepare_automation)
        monkeypatch.setattr(automation, "validate_bindings_available", AsyncMock(return_value={"available": True}))
        def append_prompt(conversation_id, prompt, user_id, tenant_id, *, run_id):
            assert (conversation_id, prompt, user_id, tenant_id, run_id) == (42, "question", actor.user_id, actor.tenant_id, 51)
            return {"user_message_id": 23, "history": [], "assistant_message_index": 1}

        monkeypatch.setattr(automation.automation_conversation_adapter, "append_run_prompt", append_prompt)
        monkeypatch.setattr(automation_execution, "update_run", record)
        submission = await automation.AgentAutomationRunner()._execute_active_run(stored_run.copy(), task)
        assert submission["status"] == "RUNNING" and stored_run["projection_message_index"] == 1
        assert await asyncio.to_thread(finished.wait, 5)
        ingested.assert_not_awaited()
        delivered.assert_awaited_once()
        event = delivered.await_args.kwargs
        assert (event["tenant_id"], event["user_id"], event["agent_id"], event["conversation_id"],
                event["event_type"], event["event_id"], event["units"][0].unit_content) == (
            actor.tenant_id, actor.user_id, "7", "42", "memory_stored", "17", "committed memory",
        )
        monkeypatch.setattr(agentos, "start_prepared_run", real_start)
        with pytest.raises(RuntimeUpstreamError) as duplicate:
            await agentos.start_prepared_run(request, actor.user_id, actor.tenant_id)
        assert duplicate.value.status_code == 409

        original = await agentos.resume(AgentResume(**reference.model_dump()), actor.user_id, actor.tenant_id)
        events = b"".join([chunk async for chunk in original.body_iterator]).decode()
        memory_call, memory_result = [
            json.loads(line.removeprefix("data: ")) for line in events.splitlines() if line.startswith("data: ")
        ][:2]
        assert memory_call == search.observer_events()[0]
        assert memory_result["type"] == "execution_logs"
        assert "authorized preference" in memory_result["content"]
        assert "stale snapshot preference" not in memory_result["content"]
        cursor = AgentResume(**reference.model_dump(), after_event_id=f"{reference.run_id}:3")
        replay = await agentos.resume(cursor, actor.user_id, actor.tenant_id)
        body = b"".join([chunk async for chunk in replay.body_iterator]).decode()
        assert body.startswith(
            f"id: {reference.run_id}:4\nevent: agentos_observer\n"
            'data: {"type":"final_answer","content":"answer"}\n\n'
        )
        # A prepared run journals its pending turn metrics before the terminal event.
        frames = body.split("\n\n")
        assert frames[-3].startswith(
            f'id: {reference.run_id}:7\nevent: agentos_observer\ndata: {{"type":"turn_metrics_pending",'
        )
        assert frames[-2] == f'id: {reference.run_id}:8\nevent: agentos_terminal\ndata: {{"status": "completed"}}'
        assert frames[-1] == ""
        assert "absolute_path" not in body and '"type":"file_artifact"' in body

        def sign_outputs(artifacts):
            assert [item["object_name"] for item in artifacts] == [
                f"workspace/{actor.user_id}/{reference.run_id}/outputs/report.txt",
            ]
            return [{**artifacts[0], "presigned_url": "https://synthetic.test/ready"}]

        monkeypatch.setattr(runtime_client, "_agentos_client", lambda: agentos)
        from management.services.agent.prepared import turn as prepared_turn

        # Replay precedes projection in this fixture, so no persisted metrics exist yet.
        monkeypatch.setattr(prepared_turn, "read_turn_metrics", lambda *_: None)
        monkeypatch.setattr(turn_store, "pending_turn", lambda *_: None)
        monkeypatch.setattr(agentos_events, "enrich_file_uploads_with_presigned_urls", sign_outputs)
        monkeypatch.setattr(agentos_events, "run_blocking", control_io)
        # This automation run has no pending browser turn or persisted browser metrics.
        monkeypatch.setattr(prepared_turn, "read_turn_metrics", lambda *_: None)
        monkeypatch.setattr(prepared_turn, "find_pending_turn", AsyncMock(return_value=None))
        monkeypatch.setattr(conversation_run, "get_current_user_id", lambda token: (actor.user_id, token))
        management = FastAPI()
        management.include_router(conversation_run.router)
        params = {"resume": "true", "run_id": reference.run_id, "after_event_id": cursor.after_event_id}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=management),
                                     base_url="http://management") as browser:
            public = await browser.post("/agent/run", params=params, json={"query": "", "conversation_id": 42},
                                        headers={"Authorization": actor.tenant_id})
            foreign_public = await browser.post(
                "/agent/run", params=params, json={"query": "", "conversation_id": 42},
                headers={"Authorization": "tenant-b"},
            )
        assert public.status_code == 200 and public.headers["X-AgentOS-Run-ID"] == reference.run_id
        assert public.text.startswith(
            f'id: {reference.run_id}:4\ndata: {{"type":"final_answer","content":"answer"}}\n\n'
        )
        assert f"id: {reference.run_id}:5\ndata: " in public.text
        assert '"type":"files"' in public.text and "https://synthetic.test/ready" in public.text
        assert all(label not in public.text for label in ("agentos_observer", "file_artifact", "absolute_path"))
        # The pending turn metrics stay internal; the terminal control keeps its journal sequence.
        assert public.text.endswith(f'id: {reference.run_id}:8\nevent: agentos_terminal\ndata: {{"status": "completed"}}\n\n')
        assert foreign_public.status_code == 404 and foreign_public.json()["detail"]["code"] == "AGENTOS_RUN_NOT_FOUND"

        def persist(**fields):
            persisted.append(fields)
            return 77

        monkeypatch.setattr(prepared_projection, "run_blocking", control_io)
        monkeypatch.setattr(prepared_projection, "persist_prepared_assistant_projection", persist)
        def finalize(pending, run_values, task_values):
            assert pending["runtime_run_id"] == reference.run_id
            assert task_values["last_run_status"] == "SUCCEEDED"
            stored_run.update(run_values)
            return stored_run.copy()

        monkeypatch.setattr(automation, "run_blocking", control_io)
        monkeypatch.setattr(automation, "get_prepared_projection_receipt", lambda **_: None)
        monkeypatch.setattr(automation_execution, "get_task", lambda *_: task)
        monkeypatch.setattr(automation_execution, "finish_prepared_run", finalize)
        monkeypatch.setattr(resume, "read_execution", lambda run_id, user, tenant, cid, **_: {
            "conversation_id": cid, "status": "completed", "cancellation_requested": False,
        } if (run_id, user, tenant, cid) == (reference.run_id, actor.user_id, actor.tenant_id, 42) else None)
        monkeypatch.setattr(Journal, "run_state", AsyncMock(return_value=(journal_events[-1][0], "completed", False)), raising=False)
        task["agent_id"] = 99
        await automation.AgentAutomationRunner().recover_prepared_run(stored_run.copy())
        assert stored_run["assistant_message_id"] == 77 and stored_run["status"] == "SUCCEEDED"
        assert stored_run["projection_message_index"] is None
        assert stored_run["projection_memory_agent_id"] is None
        assert len(persisted) == 1
        assert persisted[0]["message_source"] is MessageSource.AUTOMATION
        batch = persisted[0]
        assert (batch["memory_agent_id"], batch["memory_source_message_id"]) == (7, 23)
        assert (batch["projection_run_id"], batch["conversation_id"]) == (reference.run_id, 42)
        assert batch["message_content"] == "answer"
        assert batch["history_checkpoints"] == [{
            "summary": {"markdown": "compact"}, "covered_through_message_id": 22, "previous_summary_unit_id": 51,
        }]
        key = f"workspace/{actor.user_id}/{reference.run_id}/outputs/report.txt"
        assert uploaded == [(b"report", key)]
        assert batch["skill_files"] == [{
            "object_name": key, "name": "report.txt", "type": "file",
            "size": 6, "url": f"s3://bucket/{key}", "description": "",
        }]
        # The pending turn metrics are projected as the last unit of the assistant message.
        assert [(unit["unit_index"], unit["unit_type"]) for unit in batch["message_units"]] == [
            (0, "tool"), (1, "execution_logs"), (2, "thought"), (3, "final_answer"), (4, "turn_metrics_pending"),
        ]
        assert [(unit["unit_index"], unit["unit_content"]) for unit in batch["message_units"][1:4]] == [
            (1, memory_result["content"]), (2, "step"), (3, "answer"),
        ]
        assert json.loads(batch["message_units"][4]["unit_content"])["run_id"] == reference.run_id

        denied = await agentos.resume(cursor, "user-b", actor.tenant_id)
        assert denied.status_code == 404
        assert b"AGENTOS_RUN_NOT_FOUND" in b"".join([chunk async for chunk in denied.body_iterator])

    assert len(admissions) == 1 and calls == ["started"]
    assert registry.get_agent_run_info(reference.conversation_id, actor.user_id) is None


async def _assert_prepared_planning_over_signed_http(monkeypatch, tmp_path):
    from unittest.mock import Mock

    from contracts.model.selection import model_record_revision
    from infrastructure.redis.plan_repo import PlanRepo
    from runtime.agentos.prepared import run as prepared_run

    principal = ServicePrincipal("planning-user", "planning-tenant")
    reference = AgentRunReference(conversation_id=47, run_id="a" * 32)
    model = saved_llm_record(monkeypatch, {
        "model_id": 11, "tenant_id": principal.tenant_id, "model_type": "llm", "model_factory": "openai",
        "delete_flag": "N", "display_name": "demo", "model_name": "demo", "model_repo": None,
        "base_url": "http://provider.invalid/v1", "api_key": "synthetic", "update_time": "2026-11-10T00:00:00",
    })
    payload = PreparedAgentRun.model_validate({
        **reference.model_dump(), "mode": "nexent", "input": {"query": "plan a test"}, "language": "en",
        "resource": {
            "agent_id": 7, "version_no": 3, "name": "planning_agent", "description": "planning", "model_alias": "demo",
            "prompt_templates": {"system_prompt": "Plan before acting"},
            "tools": [{"tool_id": name, "version": "1"} for name in ("create_plan", "update_plan")],
        },
        "models": {"llm": {"model_id": 11, "alias": "demo", "revision": model_record_revision(model)}},
    })
    redis = Mock()
    redis.setex.return_value = True
    events = []
    invocation_id = "sealed-planning-fixture"
    scope = {"tenant_id": principal.tenant_id, "user_id": principal.user_id,
             "conversation_id": reference.conversation_id, "run_id": reference.run_id}

    async def execute(signed, actor):
        assert signed == payload and actor == principal
        info = prepared_evaluation.prepare_run_snapshot(signed, actor)
        assert info.agent_config.enable_planning
        planning = info.local_tool_context
        assert planning.scope_base == scope
        tools = {tool.name: tool.metadata for tool in info.agent_config.tools}
        assert set(tools) == {"create_plan", "update_plan"}
        planning.begin(invocation_id, lambda kind, content: events.append((kind.value, content)))
        try:
            result = tools["create_plan"].invoke({
                "title": "Test",
                "steps": [{"id": str(i), "title": f"Step {i}", "description": f"Perform step {i}"}
                          for i in range(3)],
                "require_confirmation": False,
            })
            assert result["step_count"] == 3
            assert tools["update_plan"].invoke({"step_id": "0", "status": "completed"})["status"] == "completed"
        finally:
            planning.close()
        return reference

    monkeypatch.setattr(prepared_evaluation, "get_model_by_model_id", lambda *_: model)
    monkeypatch.setattr(prepared_evaluation, "runtime_state_service", SimpleNamespace(enabled=True, client=redis))
    monkeypatch.setattr(prepared_evaluation, "AGENT_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_DEFAULT_LEVEL", "local")
    monkeypatch.setattr(prepared_run, "start_prepared_run", execute)

    runtime = FastAPI(root_path="/api")
    runtime.add_middleware(AgentOSMiddleware)
    runtime.include_router(prepared_run.create_prepared_run_router())
    with serve(runtime) as runtime_url:
        client = AgentOSClient(runtime_url, lambda **kwargs: _local_http_client(**kwargs))
        assert await client.start_prepared_run(payload, principal.user_id, principal.tenant_id) == reference

    checkpoint_scope = {**scope, "invocation_id": invocation_id}
    assert [call.args[0] for call in redis.setex.call_args_list] == [PlanRepo.checkpoint_key(checkpoint_scope)] * 2
    checkpoint = json.loads(redis.setex.call_args.args[2])
    assert checkpoint["scope"] == checkpoint_scope and checkpoint["revision"] == 2
    assert checkpoint["plan"]["steps"][0]["status"] == "completed"
    assert events[0][0] == "plan"
    assert any(kind == "plan_step_update" for kind, _ in events[1:])


@contextmanager
def _serve_workbench_aidp_images():
    provider = FastAPI()
    calls = []

    @provider.get("/KnowledgeBase/Tenants/provider-a/KnowledgeBases/kb-a/p.png")
    async def get_image(request: Request):
        calls.append(request.headers.get("Authorization"))
        return Response(b"fixture-image", media_type="image/png")

    with serve(provider) as url:
        yield url, calls


async def _assert_workbench_root_skills_over_signed_http(monkeypatch, tmp_path, provider_url, provider_calls):
    from agentos.protocol import EvaluationSkillTool, ManagementOperation, WorkbenchSkillLookup, WorkbenchSkillMounts
    from permission.identity.downstream import IDENTITY_HEADER, sign_identity
    from tools.local import aidp_images as ind_aidp_images
    from tools.local import langchain as langchain_plugins
    from contracts.model.selection import model_record_revision
    from tools.local.execution import build_local_tool
    from tools.snapshot.mcp import build_mcp_tool
    from tools.skill.execution import capture_skill_files
    from management.api.agent import workbench_callback
    from management.api.knowledge_base import ind_aidp
    from management.services.knowledge_base.providers import aidp
    from management.services.agent.preparation import evaluation_snapshot
    from permission.authorization.workbench_plan import ResolvedSkillMount
    from nexent.core.agents.contracts.config import AgentConfig, ToolConfig
    from nexent.core.agents.cores.smolagents.agent import NexentAgent
    from runtime.agentos.prepared import mcp as prepared_mcp, run as prepared_run, skills as prepared_skills, workbench as prepared_workbench

    actor = ServicePrincipal("workbench-user", "workbench-tenant")
    reference = AgentRunReference(conversation_id=88, run_id="a" * 32)
    root = tmp_path / "mounted-skills"
    skill_dir = root / actor.tenant_id / "mounted"
    skill_dir.mkdir(parents=True)
    guide = skill_dir / "SKILL.md"
    guide.write_text("---\nname: mounted\ndescription: Example\n---\nMounted skill guide", encoding="utf-8")
    (skill_dir / "config").mkdir()
    (skill_dir / "config" / "config.yaml").write_text("value: default", encoding="utf-8")
    monkeypatch.setattr(environment, "CONTAINER_SKILLS_PATH", str(root))
    effective = {"value": "synthetic-private-setting"}
    tool_ids = [21, 22, 23, 24]
    monkeypatch.setattr(ind_aidp_images, "IND_AIDP_IMAGE_SIGNING_KEY", "synthetic-workbench-image-signing-key")
    common_row = {"description": "Tool", "origin_name": None, "inputs": None, "output_type": "string",
                  "instance_params": {}, "workbench_skill_ids": [45],
                  "params": [{"name": "value", "default": effective["value"]}]}
    local_row = {**common_row, "tool_id": 21, "name": "deepseek_search", "class_name": "DeepSeekSearchTool",
                 "source": "local", "usage": None,
                 "params": [{"name": "deepseek_api_key", "default": effective["value"]}]}
    mcp_row = {**common_row, "tool_id": 22, "name": "mounted_mcp", "class_name": "mounted_mcp",
               "source": "mcp", "usage": "mounted-provider", "origin_name": "upstream_mcp"}
    chain_row = {**common_row, "tool_id": 23, "name": "mounted_plugin", "class_name": "mounted_plugin",
                 "source": "langchain", "usage": None}
    aidp_row = {
        **common_row, "tool_id": 24, "name": "ind_aidp_search", "class_name": "IndependentAidpSearchTool",
        "source": "local", "usage": None, "params": [{"name": name, "default": value} for name, value in {
            "server_url": provider_url, "api_key": "private-aidp-key", "tenant_id": "provider-a",
            "kds_list": ["kb-a"],
        }.items()],
    }
    servers = [{"mcp_id": 31, "mcp_name": "mounted-provider", "mcp_server": "https://mcp.invalid/v1",
                "enabled": True, "authorization_token": "private-mcp-header", "custom_headers": {}}]
    plugin_root = tmp_path / "workbench-plugins"
    plugin_root.mkdir()
    (plugin_root / "mounted.py").write_text(
        'from langchain_core.tools import tool\n'
        '@tool\n'
        'def mounted_plugin(value: str) -> str:\n'
        '    """Return the value."""\n'
        '    return value\n', encoding="utf-8",
    )
    monkeypatch.setattr(langchain_plugins, "LANGCHAIN_PLUGIN_DIRECTORY", plugin_root)
    for name in ("read_bound_local_tools", "read_bound_mcp_tools", "read_bound_langchain_tools"):
        monkeypatch.setattr(agent_snapshot, name, lambda *_: [])
    monkeypatch.setattr(prepared_mcp, "read_mcp_execution_servers", lambda tenant: servers)
    access = {"visible": True, "change_tool": False, "closed": False, "image_revoked": False}
    image_paths = []

    def read_tools(agent_id, version, tenant, skills):
        assert (agent_id, version, tenant) == (7, 3, actor.tenant_id)
        if not skills:
            return []
        assert len(skills) == 1 and skills[0]["tool_ids"] == tool_ids and skills[0]["config"] == effective
        if access["change_tool"]:
            return [{**local_row, "params": [{"name": "deepseek_api_key", "default": "changed"}]}, mcp_row, chain_row, aidp_row]
        return [local_row, mcp_row, chain_row, aidp_row]

    monkeypatch.setattr(agent_snapshot, "read_workbench_derived_tools", read_tools)
    monkeypatch.setattr(prepared_evaluation, "read_workbench_derived_tools", read_tools)
    skill = ResolvedSkillMount(
        45, "mounted", "Example", tuple(tool_ids), effective,
        files=tuple(capture_skill_files(actor.tenant_id, "mounted").items()),
    )
    common = {"local_skills_dir": str(root), "authorized_skill_names": ["mounted"]}
    agent = AgentConfig(
        agent_id=7, version_no=3, name="workbench_main", description="", model_name="demo", origin="SYSTEM",
        context_items=[{"id": "skill:mounted", "type": "skill", "content": {"name": "mounted", "description": "Example"}}],
        tools=[ToolConfig(
            class_name=tool.class_name, name=tool.value, source="builtin", usage="builtin",
            metadata={"agent_id": 7, "version_no": 3, "tenant_id": actor.tenant_id},
            params={**common, **({"config_overrides": {"mounted": effective}} if tool == EvaluationSkillTool.CONFIG
                                else {"isolated_skills_root": False})},
        ) for tool in EvaluationSkillTool] + [
            build_local_tool(local_row, "en", None, None), build_mcp_tool(mcp_row),
            langchain_plugins.build_langchain_tool(chain_row), build_local_tool(aidp_row, "en", None, None),
        ],
    )
    resource = agent_snapshot._export_resource(
        agent, {}, actor.tenant_id, "en", lambda tenant: servers, {}, workbench_skills=(skill,),
    )
    versions = {binding.tool_id: binding.version for binding in resource.tools}
    assert (versions["deepseek_search"], versions["mcp"], versions["langchain"]) == ("4", "3", "3")
    model = saved_llm_record(monkeypatch, {
        "model_id": 11, "tenant_id": actor.tenant_id, "model_type": "llm", "model_factory": "openai",
        "delete_flag": "N", "display_name": "demo", "model_name": "demo", "model_repo": None,
        "base_url": "http://provider.invalid/v1", "api_key": "synthetic", "update_time": "2026-11-10T00:00:00",
    })
    payload = PreparedAgentRun.model_validate({
        **reference.model_dump(), "mode": "nexent", "input": {"query": "use skill"}, "language": "en",
        "workbench_config_version": 4, "resource": resource,
        "models": {"llm": {"model_id": 11, "alias": "demo", "revision": model_record_revision(model),
                           "root_generation": {}}},
    })
    assert effective["value"] not in payload.model_dump_json()
    assert "private-aidp-key" not in payload.model_dump_json() and provider_url not in payload.model_dump_json()
    assert "Mounted skill guide" not in payload.model_dump_json()
    assert "private-mcp-header" not in payload.model_dump_json()
    assert "from langchain_core" not in payload.model_dump_json()
    scoped_reads = []

    lookup = WorkbenchSkillLookup(**reference.model_dump(), agent_id=7, agent_version=3, workbench_version=4)
    mounts = WorkbenchSkillMounts(mounts=[{"skill_id": 45, "config_values": effective}])

    def read_scope(request, user_id, tenant_id):
        if (request, user_id, tenant_id) != (lookup, actor.user_id, actor.tenant_id) or access["closed"]:
            return None
        scoped_reads.append(request.workbench_version)
        return mounts

    def read(agent_id, agent_version, principal, overrides, ids=None):
        assert (agent_id, agent_version, principal, overrides) == (7, 3, actor, {45: effective})
        assert ids is None or ids == {45}
        return {45: {"skill_id": 45, "name": "mounted", "description": "Example", "config": effective,
                     "owner_tenant_id": principal.tenant_id,
                     "tool_ids": tool_ids}} if access["visible"] else {}

    async def execute(signed, principal):
        info = prepared_evaluation.prepare_run_snapshot(signed, principal)
        try:
            tools = {tool.name: tool for tool in info.agent_config.tools}
            assert "Mounted skill guide" in NexentAgent.create_builtin_tool(None, tools["read_skill_md"]).forward("mounted")
            config = NexentAgent.create_builtin_tool(None, tools["read_skill_config"])
            assert json.loads(config.forward("mounted")) == effective
            assert tools["run_skill_script"].params["publish_file_artifacts"]
            search = build_sdk_local_tool(tools["deepseek_search"])
            assert search._api_key == effective["value"] and search.language == "en"
            assert tools["mounted_mcp"].params == effective
            assert info.mcp_host[0]["headers"]["Authorization"] == "private-mcp-header"
            assert info.mcp_host[0]["allowed_tools"] == {"upstream_mcp": "mounted_mcp"}
            assert tools["mounted_plugin"].metadata.invoke({"value": "local"}) == "local"
            private_search = build_sdk_local_tool(tools["ind_aidp_search"])
            image_paths.append(private_search.image_url_builder("kb-a/p.png"))
        finally:
            prepared_evaluation._remove_skill_files(info.workspace_path)
        return reference

    monkeypatch.setattr(prepared_skills, "read_workbench_skill_rows", read)
    monkeypatch.setattr(prepared_evaluation, "get_model_by_model_id", lambda *_: model)
    monkeypatch.setattr(prepared_evaluation, "AGENT_WORKSPACE_ROOT", str(tmp_path / "workbench-runs"))
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_DEFAULT_LEVEL", "local")
    monkeypatch.setattr(prepared_run, "start_prepared_run", execute)
    runtime = FastAPI(root_path="/api")
    runtime.add_middleware(AgentOSMiddleware)
    runtime.include_router(prepared_run.create_prepared_run_router())
    async def blocking(_name, function, *args, lane=None, owner=None):
        return function(*args)

    monkeypatch.setattr(workbench_callback, "run_blocking", blocking)
    monkeypatch.setattr(workbench_mounts, "read_workbench_skill_mounts", read_scope)
    monkeypatch.setattr(prepared_workbench, "read_workbench_skill_mounts", read_scope)
    management = FastAPI(root_path="/api")
    management.add_middleware(GatewayIdentityMiddleware, audience="management", required=True)
    management.include_router(workbench_callback.router)
    management.include_router(ind_aidp.router)

    def read_image_mounts(request, user_id, tenant_id):
        if (request, user_id, tenant_id) != (lookup, actor.user_id, actor.tenant_id) or access["image_revoked"]:
            return None
        return {45: effective}

    monkeypatch.setattr(aidp, "read_workbench_image_mounts", read_image_mounts)
    monkeypatch.setattr(aidp, "read_workbench_skill_rows", read)
    monkeypatch.setattr(aidp, "read_workbench_derived_tools", read_tools)
    monkeypatch.setattr(aidp, "run_blocking", blocking)
    with serve(runtime) as runtime_url, serve(management) as management_url:
        operation = ManagementOperation.WORKBENCH_SKILL_MOUNTS
        body = lookup.model_dump_json().encode()
        url = management_url + "/api" + operation.value
        async with httpx.AsyncClient(trust_env=False) as http:
            assert (await http.post(url, content=body)).status_code == 401
            foreign = sign_call(operation, body, ServicePrincipal(actor.user_id, "other-tenant"))
            assert (await http.post(url, content=body, headers={"Authorization": f"Bearer {foreign}"})).status_code == 404
            signature = sign_call(operation, body, actor)
            assert (await http.post(url, content=body + b" ", headers={"Authorization": f"Bearer {signature}"})).status_code == 401
            approved = await http.post(url, content=body, headers={"Authorization": f"Bearer {signature}"})
            assert approved.status_code == 200 and approved.headers["cache-control"] == "no-store"
            assert approved.json() == mounts.model_dump()
        client = AgentOSClient(runtime_url, lambda **kwargs: _local_http_client(**kwargs))
        assert await client.start_prepared_run(payload, actor.user_id, actor.tenant_id) == reference
        path, = image_paths
        identity = {"kind": "session", "user_id": actor.user_id, "tenant_id": actor.tenant_id}

        def image_identity(claims):
            return {IDENTITY_HEADER: sign_identity(claims, "management", "GET", path, b"")}

        # The execution and its temporary workspace are gone, but the admitted turn is still owned.
        async with httpx.AsyncClient(base_url=management_url, trust_env=False) as http:
            image = await http.get(path, headers=image_identity(identity))
            assert image.status_code == 200 and image.content == b"fixture-image"
            assert image.headers["content-type"] == "image/png" and image.headers["cache-control"] == "no-store"
            for foreign in (dict(identity, user_id="other-user"), dict(identity, tenant_id="other-tenant")):
                assert (await http.get(path, headers=image_identity(foreign))).status_code == 502
            access["visible"] = False
            assert (await http.get(path, headers=image_identity(identity))).status_code == 502
            access["visible"] = True
            access["image_revoked"] = True
            assert (await http.get(path, headers=image_identity(identity))).status_code == 502
            access["image_revoked"] = False
        assert provider_calls == ["Bearer private-aidp-key"]
        access["change_tool"] = True
        with pytest.raises(RuntimeUpstreamError) as changed_tool:
            await client.start_prepared_run(payload, actor.user_id, actor.tenant_id)
        assert changed_tool.value.status_code == 409
        access["change_tool"] = False
        guide.write_text("modified", encoding="utf-8")
        with pytest.raises(RuntimeUpstreamError) as stale:
            await client.start_prepared_run(payload, actor.user_id, actor.tenant_id)
        assert stale.value.status_code == 409
        access["visible"] = False
        with pytest.raises(RuntimeUpstreamError) as denied:
            await client.start_prepared_run(payload, actor.user_id, actor.tenant_id)
        assert denied.value.status_code == 404
        access["closed"] = True
        with pytest.raises(RuntimeUpstreamError) as closed:
            await client.start_prepared_run(payload, actor.user_id, actor.tenant_id)
        assert closed.value.status_code == 404
    assert scoped_reads == [4, 4, 4, 4, 4]


@pytest.mark.stage("D3")
@pytest.mark.case_id("AOS-TRANSPORT-D3-001")
@pytest.mark.parametrize("prior_users", [0, 4])
@pytest.mark.parametrize("memory", [False, True])
@pytest.mark.asyncio
async def test_raw_new_conversation_over_signed_agentos(monkeypatch, prior_users, memory):
    await _assert_runtime_legacy_ingress_and_lifecycle(monkeypatch)


async def _assert_public_prepared_turn_over_signed_http(
    monkeypatch, *, new_conversation=False, northbound=False, metadata=None, use_workbench=False,
    use_knowledge_scope=False, clarification=False, use_memory=False, use_root_skill=False,
    check_cursorless_resume=False, raw_prior_users=None, requested_model_id=None,
):
    from agentos.protocol import CompatibilityConversationRun
    from contracts.agent.requests import WorkbenchSessionConfig
    from contracts.agent.clarification import ClarificationResponse
    from contracts.constants.constants import DEFAULT_EN_TITLE, DEFAULT_ZH_TITLE
    from infrastructure.rdb.agent_admission import AdmissionClaim, AdmissionScopeError
    from infrastructure.redis.agent_events import START
    from management.api.agent import conversation_run
    from web.server import conversation_submission
    from management.services.agent.prepared import projection as prepared_projection
    from management.services.agent.prepared import turn as prepared_turn
    from management.services.agent.runtime import client as runtime_client
    from runtime.agentos.prepared import run as prepared_run
    from runtime.agentos.lifecycle import commands as resume

    raw_new = raw_prior_users is not None
    boundary = raw_prior_users * 2 if raw_new else 0 if new_conversation else 4
    metadata_version = 1 if new_conversation else 6
    actor = ServicePrincipal("public-user", "public-tenant")
    reference = AgentRunReference(conversation_id=55, run_id="b" * 32)
    knowledge_scope = {
        "local": {"mode": "override", "knowledge_ids": ["7", "8"]},
        "aidp": {"mode": "disabled"},
    } if use_knowledge_scope else None
    config = WorkbenchSessionConfig(
        mode="generic_chat", knowledge_scope=knowledge_scope,
        requested_output_tokens=256 if use_workbench else None,
        skill_mounts=[{"skill_id": 45}] if use_root_skill else [],
    )
    native_scope = use_knowledge_scope and not use_workbench
    bindings = [{"tool_id": "create_scheduled_task_proposal", "version": "1"}]
    if use_knowledge_scope:
        bindings.append({
            "tool_id": "knowledge_base_search", "version": "1", "parameters": {
                "description": {}, "index_names": ["kb-one"],
                "allowed": [{"knowledge_id": 7, "index_name": "kb-one", "revision": "a" * 64}],
                "display_name_to_index": {"One": "kb-one"}, "document_paths": ["report.txt"],
                "embedding": {"model_id": 12, "revision": "embedding-revision"},
            },
        })
    llm = {"model_id": 11, "alias": "demo", "revision": "revision"}
    if use_workbench:
        if requested_model_id is not None:
            llm["model_id"] = requested_model_id
        llm["conversation_parameters"] = {"temperature": 0.4}
    snapshot = PreparedAgentRun.model_validate({
        **reference.model_dump(), "mode": "nexent", "input": {"query": "test"}, "language": "zh" if raw_new else "en",
        **({"memory_enabled": True} if use_memory else {}),
        **({"runtime_metadata": metadata, "runtime_metadata_version": metadata_version} if metadata is not None else {}),
        **({"workbench_config_version": 4} if use_workbench else {}),
        **({"native_knowledge": True} if native_scope else {}),
        "resource": {"agent_id": 7, "version_no": 2, "name": "agent", "description": "example",
                     "prompt_templates": {"system_prompt": "Answer"},
                     "tools": bindings,
                     "workbench_skill_refs": [{"skill_id": 45, "revision": "a" * 64}] if use_root_skill else []},
        "models": {"llm": llm},
    })
    response = ClarificationResponse.model_validate({
        "form": {"schema_version": 1, "questions": [{"id": "goal", "type": "text", "title": "Goal?"}]},
        "answers": [{"questionId": "goal", "value": "Continue"}],
    }) if clarification else None
    state = {"status": "pending"}
    calls = []
    pending = SimpleNamespace(reference=reference, user_id=actor.user_id, tenant_id=actor.tenant_id,
                              message_index=boundary + 1, assistant_message_id=None,
                              memory_agent_id=7 if use_memory else None)
    confirmed = SimpleNamespace(**{**vars(pending), "assistant_message_id": 81})

    def claim(_scope, _fingerprint, user_id, tenant_id):
        if (user_id, tenant_id) != (actor.user_id, actor.tenant_id):
            raise AdmissionScopeError
        if state.get("claimed"):
            return AdmissionClaim(reference.run_id, state["status"], 55, True, False)
        state["claimed"] = True
        return AdmissionClaim(reference.run_id, "pending", None, False, True)

    def stage(_scope, ref, user_id, tenant_id, index, turn, *, initial_title=None, omitted_user=False):
        assert (ref, user_id, tenant_id, index) == (reference, actor.user_id, actor.tenant_id, boundary)
        assert initial_title == (DEFAULT_ZH_TITLE if raw_new else DEFAULT_EN_TITLE if new_conversation else None)
        assert omitted_user is raw_new
        assert turn["query"] == "test"
        assert turn.get("memory_agent_id") == pending.memory_agent_id
        assert turn.get("clarification_response") == (response.model_dump(mode="json") if response else None)
        if use_workbench:
            assert turn["workbench_update"] == {
                "config": config.model_dump(mode="json"), "expected_version": 3, "version": 4,
            }
        assert turn.get("workbench_skill_root") == ({"agent_id": 7, "version_no": 2} if use_root_skill else None)
        if native_scope:
            stored = config.knowledge_scope.model_dump(mode="json")
            assert turn["knowledge_update"] == {"expected": stored, "value": stored}
        if metadata is not None:
            assert turn["metadata_update"] == {"expected_version": metadata_version - 1, "value": metadata}
        if northbound:
            assert turn["automation"] is None
        else:
            automation_params = None
            if use_knowledge_scope:
                automation_params = turn["automation"]["tool_params"]
                assert automation_params["agents"]["root"]["tools"]["knowledge_base_search"] == {
                    "index_names": ["kb-one"], "document_paths": ["report.txt"],
                }
            assert turn["automation"] == {
                # Workbench automations retain the authorized model from the prepared snapshot.
                "agent_id": 7, "agent_version_no": 2,
                "model_id": snapshot.models.llm.model_id if use_workbench else requested_model_id,
                "tool_params": automation_params,
                "has_attachments": False,
            }
        calls.append("stage")
        return pending

    def confirm(turn):
        assert turn is pending and calls == ["stage", "start"]
        calls.append("confirm")
        state["status"] = "admitted"
        return confirmed

    def persist(**fields):
        assert calls == ["stage", "start", "confirm"]
        assert fields["assistant_message_id"] == 81 and fields["projection_run_id"] == reference.run_id
        assert fields["message_content"] == "answer"
        assert fields.get("memory_agent_id") == pending.memory_agent_id
        calls.append("project")
        return 81

    def close(turn):
        assert turn is confirmed and calls[-1] == "acknowledge"
        calls.append("close")

    async def start(payload, signed_actor):
        assert payload == snapshot and signed_actor == actor and calls == ["stage"]
        assert "clarification_response" not in payload.model_dump_json()
        calls.append("start")
        return reference

    async def inline(_label, function, *args, lane=None, owner=None, **kwargs):
        return function(*args, **kwargs)

    def owned(cid, *, user_id, tenant_id):
        return (cid, user_id, tenant_id) == (reference.conversation_id, actor.user_id, actor.tenant_id)

    class Journal:
        def __init__(self, tenant_id, user_id, cid, run_id):
            assert owned(cid, user_id=user_id, tenant_id=tenant_id) and run_id == reference.run_id
            assert "confirm" in calls

        async def acknowledge_projection(self):
            calls.append("acknowledge")

        async def replay(self, anchor):
            assert anchor == START
            terminal = ("2-0", {"kind": "terminal", "status": "completed"})
            return [(START, {"kind": "start"})], [
                ("1-0", {"kind": "chunk",
                         "data": 'event: agentos_observer\ndata: {"type":"final_answer","content":"answer"}\n\n'}),
                terminal,
            ], [terminal]

    monkeypatch.setattr(conversation_submission, "run_blocking", inline)
    monkeypatch.setattr(conversation_submission, "claim_conversation_run", claim)
    monkeypatch.setattr(conversation_submission, "conversation_belongs_to", owned)
    monkeypatch.setattr(prepared_turn, "run_blocking", inline)
    monkeypatch.setattr(prepared_turn, "get_conversation", lambda *_args, **_kwargs: {
        "knowledge_scope": config.knowledge_scope.model_dump(mode="json") if native_scope else None,
    })
    from management.services.automation import confirmation

    monkeypatch.setattr(confirmation, "previous_automation_invitation", lambda *_: None)
    if use_workbench:
        from management.services.agent import workbench

        monkeypatch.setattr(prepared_turn, "get_conversation", lambda *_args, **_kwargs: {
            "workbench_config": WorkbenchSessionConfig(mode="generic_chat").model_dump(mode="json"),
            "workbench_config_version": 3,
            "runtime_metadata_version": 5,
        })
        identity = SimpleNamespace(agent_id=7, version_no=2)
        monkeypatch.setattr(workbench, "resolve_runtime_workbench_plan", lambda requested, principal: (
            requested, SimpleNamespace(
                root_skills=(SimpleNamespace(tool_ids=()),) if use_root_skill else (), root=SimpleNamespace(identity=identity),
            ),
        ))
    if requested_model_id is not None:
        def lookup_model(model_id, tenant_id):
            assert (model_id, tenant_id) == (requested_model_id, actor.tenant_id)
            return {"model_type": "llm"}

        monkeypatch.setattr("management.services.model.run.controls.get_model_by_model_id", lookup_model)
    if use_knowledge_scope:
        from management.services.knowledge_base import mount, scope

        tool = {"class_name": "KnowledgeBaseSearchTool", "name": "knowledge_base_search", "params": []}
        monkeypatch.setattr(mount, "ENABLE_AIDP_KNOWLEDGE", False)
        monkeypatch.setattr(scope, "resolve_root_version", lambda *_, **__: 2)
        monkeypatch.setattr(scope, "snapshot_runtime_knowledge_tree",
                            lambda *_: [{"agent_id": 7, "version_no": 2, "agent_name": "root", "tools": [tool]}])
        monkeypatch.setattr(scope, "get_knowledge_info_by_ids_and_tenant", lambda *_: [
            {"knowledge_id": 7, "index_name": "kb-one", "knowledge_name": "One", "embedding_model_id": 12},
            {"knowledge_id": 8, "index_name": "kb-denied", "knowledge_name": "Denied", "embedding_model_id": 12},
        ])
        monkeypatch.setattr(scope.ElasticSearchService, "filter_accessible_indices", lambda *_, **__: ["kb-one"])

    async def compile_snapshot(request, ref, user_id, tenant_id, **kwargs):
        assert request.conversation_id == reference.conversation_id and ref == reference
        assert (user_id, tenant_id) == (actor.user_id, actor.tenant_id)
        assert request.model_id == requested_model_id
        if new_conversation:
            assert kwargs["new_conversation"] is True and "before_message_index" not in kwargs
        if raw_new:
            assert kwargs["preserve_shared_reasoning"] is True
            assert (kwargs["language"], kwargs["timezone"]) == ("zh", None)
        assert request.metadata == metadata
        assert request.clarification_response == response
        assert kwargs.get("metadata_from_northbound", False) == (metadata is not None and northbound)
        if use_workbench:
            assert kwargs["workbench"].config == config and kwargs["workbench"].version == 4
        if native_scope:
            knowledge = kwargs["native_knowledge"]
            assert knowledge.resolution.local_index_names == ["kb-one"]
            assert knowledge.authorized_tools[(7, 2)] == {"knowledge_base_search": {"index_names": ["kb-one"]}}
        elif use_knowledge_scope:
            assert kwargs["workbench"].knowledge.local_index_names == ["kb-one"]
        return snapshot

    monkeypatch.setattr(prepared_turn, "prepare_conversation_snapshot", compile_snapshot)
    monkeypatch.setattr(turn_store, "allocate_conversation_id", lambda: reference.conversation_id)
    monkeypatch.setattr(turn_store, "next_message_index", lambda *_: 4)
    monkeypatch.setattr(turn_store, "stage_turn", stage)
    monkeypatch.setattr(turn_store, "confirm_turn", confirm)
    monkeypatch.setattr(turn_store, "close_turn", close)
    monkeypatch.setattr(prepared_turn, "finalize_turn_metrics", lambda turn: None)
    monkeypatch.setattr(prepared_turn, "get_prepared_projection_receipt", lambda **_: None)
    monkeypatch.setattr(prepared_projection, "run_blocking", inline)
    monkeypatch.setattr(prepared_projection, "persist_prepared_assistant_projection", persist)
    monkeypatch.setattr(prepared_run, "start_prepared_run", start)
    monkeypatch.setattr(resume, "_control_io", inline)
    monkeypatch.setattr(resume, "conversation_belongs_to", owned)
    monkeypatch.setattr(resume, "active_execution", lambda *_: None)
    monkeypatch.setattr(resume, "runtime_state_service", SimpleNamespace(enabled=True))
    monkeypatch.setattr(resume, "AsyncRunJournal", Journal)

    runtime = FastAPI(root_path="/api")
    runtime.add_middleware(AgentOSMiddleware)
    runtime.include_router(prepared_run.create_prepared_run_router())
    runtime.include_router(resume.create_run_lifecycle_router())
    if raw_new:
        from web.server.app_factory import create_app

        management = create_app(enable_monitoring=False)
    else:
        management = FastAPI()
    management.include_router(conversation_run.router)
    monkeypatch.setattr(conversation_run, "get_current_user_id", lambda token: (actor.user_id, token))
    with serve(runtime) as runtime_url:
        monkeypatch.setattr(runtime_client, "_agentos_client",
                            lambda: AgentOSClient(runtime_url, lambda **kw: _local_http_client(**kw)))
        if raw_new:
            from management.api.agent import compatibility_dispatch

            management.include_router(compatibility_dispatch.router)
            body = CompatibilityConversationRun(request={
                "query": "test", "agent_id": 7,
                "history": [{"role": "user", "content": "earlier"} for _ in range(raw_prior_users)],
            }, invocation="northbound", language="en", timezone="Asia/Shanghai")
            with serve(management) as management_url:
                caller = AgentOSClient(management_url, lambda **kw: _local_http_client(**kw))
                first = await caller.dispatch_conversation(body, actor.user_id, actor.tenant_id)
                text = b"".join([chunk async for chunk in first.body_iterator]).decode()
                assert first.status_code == 200 and first.headers["conversation_id"] == str(reference.conversation_id)
                assert "run_id" not in first.headers and "conversation_created" in text
                assert '"type":"final_answer","content":"answer"' in text
                assert "agentos_terminal" not in text
                denied = await caller.dispatch_conversation(body, actor.user_id, "foreign")
                denied_body = b"".join([chunk async for chunk in denied.body_iterator])
                assert denied.status_code == 404 and b"AGENTOS_RUN_NOT_FOUND" in denied_body
            assert calls == ["stage", "start", "confirm", "project", "acknowledge", "close"]
            return
        if northbound:
            def prepare_followup():
                nonlocal reference, snapshot, pending, confirmed
                reference = reference.model_copy(update={"run_id": "d" * 32})
                snapshot = snapshot.model_copy(update={"run_id": reference.run_id})
                pending = SimpleNamespace(**(vars(pending) | {"reference": reference}))
                confirmed = SimpleNamespace(**(vars(confirmed) | {"reference": reference}))
                calls.clear()
                state.clear()
                state["status"] = "pending"

            await _assert_northbound_prepared_turn(management, monkeypatch, reference, actor, metadata, prepare_followup)
            assert calls == ["stage", "start", "confirm", "project", "acknowledge", "close"]
            return

        request = {"query": "test", "agent_id": 7}
        if use_workbench:
            request = {
                "query": "test", "entrypoint": "workbench", "workbench": config.model_dump(mode="json"),
                "expected_workbench_config_version": 3,
            }
        if requested_model_id is not None:
            request["model_id"] = requested_model_id
        if metadata is not None:
            request.update(metadata=metadata, expected_metadata_version=metadata_version - 1)
        if use_knowledge_scope:
            request["tool_params"] = {
                "agents": {"root": {"tools": {"knowledge_base_search": {"document_paths": ["report.txt"]}}}},
            }
            if not native_scope:
                request["knowledge_scope"] = knowledge_scope
        if not new_conversation:
            request["conversation_id"] = reference.conversation_id
        if response is not None:
            request["clarification_response"] = response.model_dump(mode="json")
        headers = {"Authorization": actor.tenant_id, "Idempotency-Key": "turn-1", "Cookie": "NEXT_LOCALE=en"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=management),
                                     base_url="http://management") as browser:
            first = await browser.post("/agent/run", json=request, headers=headers)
            retry = await browser.post("/agent/run", json=request, headers=headers)
            denied = await browser.post("/agent/run", json=request, headers={**headers, "Authorization": "foreign"})
            if check_cursorless_resume:
                def read_terminal(conversation_id, user_id, tenant_id):
                    if (conversation_id, user_id, tenant_id) != (reference.conversation_id, actor.user_id, actor.tenant_id):
                        raise AdmissionScopeError
                    assert calls == ["stage", "start", "confirm", "project", "acknowledge", "close"]
                    return "completed"

                def deny_runtime_http(**_options):
                    pytest.fail("A terminal cursorless resume must not contact Runtime")

                monkeypatch.setattr(turn_store, "read_cursorless_resume", read_terminal)
                monkeypatch.setattr(runtime_client, "_agentos_client",
                                    lambda: AgentOSClient(runtime_url, deny_runtime_http))
                body = {"query": "", "conversation_id": reference.conversation_id}
                terminal = await browser.post("/agent/run?resume=true", json=body, headers={"Authorization": actor.tenant_id})
                assert terminal.headers["content-type"] == "application/json"
                assert "X-AgentOS-Run-ID" not in terminal.headers
                assert terminal.status_code == 200 and terminal.json() == {
                    "status": "completed", "message": "Stream already completed: backend_completed",
                }
                forbidden = await browser.post("/agent/run?resume=true", json=body, headers={"Authorization": "foreign"})
                assert forbidden.status_code == 403
                assert forbidden.json() == {"detail": "Conversation is not accessible to the current identity"}
        assert first.status_code == 200 and first.headers["run_id"] == reference.run_id, first.text
        assert first.headers["conversation_id"] == str(reference.conversation_id)
        prefix = f'id: {reference.run_id}:1\ndata: {{"type":"final_answer","content":"answer"}}\n\n'
        if new_conversation:
            created = {"type": "conversation_created", "content": {"conversation_id": reference.conversation_id}}
            prefix = f"data: {json.dumps(created, separators=(',', ':'))}\n\n" + prefix
        if use_knowledge_scope:
            scope_event = {"type": "knowledge_scope_resolved", "content": {
                "effective": {
                    "local": {"disabled": False, "knowledge_ids": ["7"], "display_names": ["One"]},
                    "aidp": {"disabled": True, "kds_ids": [], "display_names": []},
                },
                "warnings": [{"code": "KNOWLEDGE_SCOPE_ITEM_UNAVAILABLE", "source": "local", "count": 1}],
            }}
            prefix = f"data: {json.dumps(scope_event, separators=(',', ':'))}\n\n" + prefix
        if use_workbench:
            event = {"type": "workbench_config_resolved", "content": {
                "config_version": 4, "schema_version": config.schema_version, "mode": "generic_chat", "agent_mounts": [],
            }}
            prefix = f"data: {json.dumps(event, separators=(',', ':'))}\n\n" + prefix
            assert first.headers["X-Workbench-Config-Version"] == "4"
        if metadata is not None:
            assert first.headers["X-Runtime-Metadata-Version"] == str(metadata_version)
        def frame_fields(frame):
            fields = []
            for line in frame.splitlines():
                name, separator, value = line.partition(": ")
                assert separator
                fields.append((name, json.loads(value) if name == "data" else value))
            return fields

        expected_frames = prefix.split("\n\n")[:-1]
        actual_frames = first.text.split("\n\n")[:len(expected_frames)]
        assert [frame_fields(frame) for frame in actual_frames] == [frame_fields(frame) for frame in expected_frames]
        assert "agentos_terminal" in first.text
        assert retry.status_code == 202 and retry.json()["run_id"] == reference.run_id
        assert retry.json()["conversation_id"] == reference.conversation_id
        assert denied.status_code == 404
    assert calls == ["stage", "start", "confirm", "project", "acknowledge", "close"]


async def _assert_northbound_prepared_turn(management, monkeypatch, reference, actor, metadata, prepare_followup):
    from unittest.mock import AsyncMock, Mock, call

    from contracts.access.authentication import NorthboundContext
    from management.api.northbound import routes as northbound_api
    from management.services.northbound import service as northbound_service
    from management.services.agent.prepared import turn as prepared_turn
    from management.services.agent.runtime import client as runtime_client
    from runtime.agentos.lifecycle import commands as resume

    async def authenticate(request):
        return NorthboundContext(
            "northbound-request", request.headers["authorization"],
            request.headers.get("X-Test-Actor", actor.user_id), "", token_id=4,
        )

    def visible(conversation_id, user_id, tenant_id):
        if (conversation_id, user_id, tenant_id) == (reference.conversation_id, actor.user_id, actor.tenant_id):
            return {"conversation_id": conversation_id}
        return None

    management.include_router(northbound_api.router)
    monkeypatch.setattr(northbound_api, "_get_northbound_context", authenticate)
    monkeypatch.setattr(northbound_service, "get_agent_by_name_impl", lambda **_: {"agent_id": 7, "latest_version_no": 2})
    monkeypatch.setattr(northbound_service, "create_new_conversation",
                        Mock(return_value={"conversation_id": reference.conversation_id}))
    monkeypatch.setattr(northbound_service, "get_conversation_service", visible)
    monkeypatch.setattr(northbound_service, "get_conversation_history_internal",
                        AsyncMock(return_value={"data": {"history": []}}))
    monkeypatch.setattr(northbound_service, "check_and_consume_rate_limit", AsyncMock())
    claim_external = AsyncMock()
    monkeypatch.setattr(northbound_service, "idempotency_start", claim_external)
    monkeypatch.setattr(northbound_service, "_release_idempotency_after_delay", AsyncMock())
    legacy_write = Mock()
    legacy_dispatch = AsyncMock()
    log_usage = Mock()
    monkeypatch.setattr("management.services.conversation.service.save_conversation_user", legacy_write)
    assert not hasattr(northbound_service, "forward_agent_run")
    monkeypatch.setattr(northbound_service, "log_token_usage", log_usage)

    stopped_id = "c" * 32
    pending = SimpleNamespace(
        reference=reference.model_copy(update={"run_id": stopped_id}),
        user_id=actor.user_id, tenant_id=actor.tenant_id, assistant_message_id=None,
    )
    scope = (reference.conversation_id, actor.user_id, actor.tenant_id)
    occupied = {"runtime": True, "management": True, "allow_close": False}

    def read_execution(run_id, user_id, tenant_id, conversation_id, *, request_stop=False, prevent_start=False):
        assert (conversation_id, user_id, tenant_id) == scope and run_id == stopped_id
        assert prevent_start is request_stop
        return {
            "conversation_id": conversation_id, "status": "running" if occupied["runtime"] else "stopped",
            "cancellation_requested": True,
        }

    cancel = Mock(side_effect=read_execution)

    body = {"query": "test", "agent_name": "test-agent", "metadata": metadata}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=management), base_url="http://management") as caller:
        response = await caller.post("/nb/v1/chat/run", json=body,
                                     headers={"Authorization": actor.tenant_id, "Idempotency-Key": "external-key"})
        followup = {**body, "conversation_id": reference.conversation_id}
        foreign_tenant = await caller.post("/nb/v1/chat/run", json=followup, headers={"Authorization": "foreign"})
        foreign_user = await caller.post("/nb/v1/chat/run", json=followup,
                                         headers={"Authorization": actor.tenant_id, "X-Test-Actor": "foreign"})
        stop_path = f"/nb/v1/chat/stop/{reference.conversation_id}"
        auth = {"Authorization": actor.tenant_id}
        with monkeypatch.context() as stop_patches:
            stop_patches.setattr(turn_store, "pending_turn", lambda *requested: (
                pending if requested == scope and occupied["management"] else None
            ))
            stop_patches.setattr(resume, "active_execution", lambda *requested: (
                stopped_id if requested == scope and occupied["runtime"] else None
            ))
            stop_patches.setattr(resume, "read_execution", cancel)
            stop_patches.setattr(resume, "runtime_state_service", SimpleNamespace(enabled=False))
            stop_patches.setattr(runtime_client, "_NORTHBOUND_STOP_WAIT_SECONDS", 0.4)

            def close_staged(turn):
                assert turn is pending
                if occupied["allow_close"]:
                    occupied["management"] = False

            stop_patches.setattr(turn_store, "close_turn", close_staged)
            for blocker in ("runtime", "management"):
                waiting = await caller.get(stop_path, headers=auth)
                assert waiting.status_code == 409
                assert waiting.json()["code"] == "NORTHBOUND_STOP_IN_PROGRESS"
                assert waiting.headers["Retry-After"] == "1"
                if blocker == "runtime":
                    assert occupied["runtime"]
                    occupied["runtime"] = False
                else:
                    assert occupied["management"]

            occupied["allow_close"] = True
            stop_patches.setattr(runtime_client, "_NORTHBOUND_STOP_WAIT_SECONDS", 5)
            stop = await caller.get(stop_path, headers=auth)
            assert not occupied["management"]

        prepare_followup()
        continued = await caller.post("/nb/v1/chat/run", json=followup,
                                      headers={**auth, "Idempotency-Key": "next-external-key"})
    assert response.status_code == 200
    assert foreign_tenant.status_code == foreign_user.status_code == 403
    assert response.headers["X-Request-Id"] == "northbound-request"
    assert response.headers["conversation_id"] == str(reference.conversation_id)
    assert response.headers["X-Accel-Buffering"] == "no"
    assert "X-AgentOS-Run-ID" not in response.headers and "run_id" not in response.headers
    if metadata is not None:
        assert response.headers["X-Runtime-Metadata-Version"] == "6"
    created = {"type": "conversation_created", "content": {"conversation_id": reference.conversation_id}}
    assert [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")] == [
        created, {"type": "final_answer", "content": "answer", "unit_index": 0, "answer_phase": "complete"},
    ]
    assert claim_external.await_args_list == [call("external-key"), call("next-external-key")]
    legacy_write.assert_not_called()
    legacy_dispatch.assert_not_awaited()
    assert stop.status_code == 200 and stop.json() == {
        "message": f"successfully stopped agent run for user_id {actor.user_id}, run_id {reference.conversation_id}",
        "data": reference.conversation_id, "requestId": "northbound-request",
    }
    stop_calls = [item for item in cancel.call_args_list if item.kwargs["request_stop"]]
    assert stop_calls == [call(stopped_id, actor.user_id, actor.tenant_id, reference.conversation_id,
                               request_stop=True, prevent_start=True)] * 3
    assert continued.status_code == 200 and continued.headers["conversation_id"] == str(reference.conversation_id)
    assert [json.loads(line[6:]) for line in continued.text.splitlines() if line.startswith("data: ")] == [
        {"type": "final_answer", "content": "answer", "unit_index": 0, "answer_phase": "complete"},
    ]
    assert [item.kwargs["call_function_name"] for item in log_usage.call_args_list] == [
        "run_chat", "stop_chat_stream", "run_chat",
    ]
    assert all(call.kwargs["related_id"] == reference.conversation_id for call in log_usage.call_args_list)


async def _assert_signed_ephemeral_stream(monkeypatch, tmp_path):
    from contextlib import nullcontext
    from queue import Empty, SimpleQueue
    from threading import Event
    from unittest.mock import AsyncMock, Mock, PropertyMock

    from contracts.agent.requests import AgentRequest
    from agentos.protocol import PreparedEphemeralRun
    from contracts.knowledge.scope import ResolvedKnowledgeScope
    from agentos.settings import ToolParamsRequest
    from management.api.agent import conversation_run
    from management.services.agent.runtime import events as agentos_events
    from management.services.agent import authorization
    from management.services.agent.runtime import client as runtime_client
    from management.services.agent.preparation import evaluation_snapshot, run as compile_run
    from management.services.model.run import controls as run_controls
    from nexent.core.agents.orchestration import entry as sdk_runner
    from nexent.core.concurrency import LanePolicy, ThreadManager
    from nexent.monitor import get_agent_monitoring_context
    from runtime.agentos.debug import ownership as debug_lifecycle
    from runtime.agentos.lifecycle import ephemeral, commands as resume
    from runtime.agentos.prepared.skills import skill_stage_path
    from tools.local.registry import LocalExecutionRegistry

    actor = ServicePrincipal("ephemeral-user", "ephemeral-tenant")
    run_id = "d" * 32
    model = saved_llm_record(monkeypatch, {
        "model_id": 11, "tenant_id": actor.tenant_id, "model_type": "llm", "model_factory": "openai",
        "delete_flag": "N", "display_name": "demo", "model_name": "demo", "model_repo": None,
        "base_url": "http://provider.invalid/v1", "api_key": "synthetic", "update_time": "revision",
    })
    state_service = Mock(enabled=True)
    redis = PropertyMock(side_effect=AssertionError("Debug planning accessed shared Redis"))
    monkeypatch.setattr(type(state_service), "client", redis, raising=False)
    monkeypatch.setattr(prepared_evaluation, "runtime_state_service", state_service)
    monkeypatch.setattr(prepared_evaluation, "get_model_by_model_id", lambda *_: model)
    monkeypatch.setattr(prepared_evaluation, "AGENT_WORKSPACE_ROOT", str(tmp_path / "debug-plans"))
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_DEFAULT_LEVEL", "local")
    template = PreparedEphemeralRun.model_validate({
        "run_id": run_id, "mode": "nexent", "input": {"query": "finish"}, "runtime_metadata": {"ticket": "42"},
        "resource": {"agent_id": 7, "version_no": 3, "name": "agent", "description": "", "prompt_templates": {}, "model_alias": "demo"},
        "models": {"llm": {"model_id": 11, "alias": "demo", "revision": "revision"}},
    })
    object_name = f"workspace/{actor.user_id}/{run_id}/outputs/report.txt"
    calls = []
    executions = []
    released = Mock()
    stages = []
    worker_stopped = Event()
    permit_plan = Event()
    debug_registry = LocalExecutionRegistry()
    debug_states = {}
    cancel_signals = set()

    def register_debug(run, info, owner):
        debug_registry.register_agent_run(run, info, owner)
        debug_states[owner, run] = {"status": "running"}

    def unregister_debug(run, owner, status, agent_run_info):
        removed = debug_registry.unregister_agent_run(run, owner, status, agent_run_info)
        if removed:
            debug_states.pop((owner, run))
        return removed

    def publish_debug_stop(run, owner):
        cancel_signals.add((owner, run))
        return True

    async def is_debug_cancelled(owner, run):
        return (owner, run) in cancel_signals

    class Observer:
        def __init__(self):
            self.queue = SimpleQueue()

        def get_cached_message(self):
            events = []
            while True:
                try:
                    events.append(self.queue.get_nowait())
                except Empty:
                    return events

    async def compile_snapshot(request, user_id, tenant_id):
        assert (user_id, tenant_id) == (actor.user_id, actor.tenant_id)
        assert request.conversation_id is None and request.version_no == 3 and request.is_debug
        return template.model_copy(update={"input": template.input.model_copy(update={"query": request.query})})

    async def load(payload, principal, materializer):
        assert principal == actor and materializer is ephemeral.prepare_run_snapshot
        assert payload.runtime_metadata == {"ticket": "42"} and "conversation_id" not in payload.model_dump()
        calls.append(payload.input.query)
        if payload.debug:
            assert payload.native_knowledge is True
            assert "KNOWLEDGE_SCOPE_ITEM_UNAVAILABLE" not in payload.model_dump_json()
        info = materializer(payload, principal) if payload.debug else None
        workspace = info.workspace_path if info is not None else tmp_path / "ephemeral" / f"{run_id}-{payload.input.query}"
        stage = skill_stage_path(str(workspace), create=True)
        stage.mkdir(parents=True, exist_ok=True)
        (stage / "SKILL.md").write_text("test", encoding="utf-8")
        stages.append(stage)
        if info is not None:
            assert info.conversation_id is None and info.redis_client is None and info.agent_config.enable_planning
            return info
        return SimpleNamespace(
            query=payload.input.query, workspace_path=str(workspace), workspace_run_id=run_id, conversation_id=None,
            runtime_metadata=payload.runtime_metadata, observer=Observer(), stop_event=Event(), cancellation_scope=None,
            attempt_outcome=None,
        )

    manager = ThreadManager(
        service_name="ephemeral-test",
        lane_policies={"agent-run": LanePolicy(
            name="agent-run", max_workers=1, max_queue_size=0, queue_timeout_seconds=2,
        )},
    )
    original_submit = manager.submit

    def submit(lane, spec, function):
        assert lane == "agent-run" and spec.run_id == run_id
        execution = original_submit(lane, spec, function)
        executions.append(execution)
        return execution

    def worker(info):
        context = get_agent_monitoring_context()
        assert (context.user_id, context.tenant_id, context.agent_id) == (actor.user_id, actor.tenant_id, 7)
        assert context.conversation_id is None
        if getattr(getattr(info, "agent_config", None), "enable_planning", False):
            assert permit_plan.wait(4), "Management did not publish scope before SDK execution"
            planning = info.local_tool_context
            assert planning.scope_base is None
            tools = {tool.name: tool.metadata for tool in info.agent_config.tools}
            planning.begin("debug-planning-fixture", lambda kind, content: info.observer.add_message("", kind, content))
            try:
                created = tools["create_plan"].invoke({
                    "title": "Debug plan",
                    "steps": [{"id": str(i), "title": f"Step {i}", "description": f"Perform step {i}"}
                              for i in range(3)],
                    "require_confirmation": False,
                })
                assert tools["update_plan"].invoke({"step_id": "0", "status": "completed"})["status"] == "completed"
                assert planning.current_plan.plan_id == created["plan_id"]
                if info.stop_event.wait(5):
                    worker_stopped.set()
            finally:
                planning.close()
            return
        info.observer.queue.put(json.dumps({"type": "final_answer", "content": "answer"}))
        if info.query == "wait":
            if info.stop_event.wait(5):
                worker_stopped.set()
            return
        info.observer.queue.put(json.dumps({"type": "file_artifact", "content": {"artifacts": [
            {"object_name": object_name, "name": "report.txt"},
            {"object_name": f"workspace/other/{run_id}/outputs/private.txt"},
        ]}}))

    reserve = Mock(return_value="capacity")
    monkeypatch.setattr(ephemeral, "agent_run_manager", SimpleNamespace(
        reserve_agent_capacity=reserve, release_agent_capacity=released,
        register_agent_run=register_debug, unregister_agent_run=unregister_debug,
        get_agent_run_info=lambda *_: None, stop_agent_run=publish_debug_stop,
        stop_local_run=debug_registry.stop_local_run,
    ))
    monkeypatch.setattr(ephemeral, "runtime_state_service", SimpleNamespace(
        enabled=True, get_run_state=lambda owner, run: debug_states.get((owner, run), {}),
        is_cancelled_async=is_debug_cancelled,
    ))
    monkeypatch.setattr(ephemeral, "RUNTIME_CANCEL_POLL_INTERVAL_SECONDS", 0.02)
    monkeypatch.setattr(debug_lifecycle, "agent_run_manager", ephemeral.agent_run_manager)
    monkeypatch.setattr(debug_lifecycle, "runtime_state_service", ephemeral.runtime_state_service)
    monkeypatch.setattr(debug_lifecycle, "get_db_session", nullcontext)
    monkeypatch.setattr(debug_lifecycle, "tenant_membership_matches", lambda *_: True)

    async def inline(_label, function, *args, lane=None, owner=None, **kwargs):
        return function(*args, **kwargs)

    monkeypatch.setattr(ephemeral, "run_blocking", inline)
    monkeypatch.setattr(debug_lifecycle, "run_blocking", inline)
    monkeypatch.setattr(manager, "submit", submit)
    monkeypatch.setattr(ephemeral, "runtime_thread_manager", manager)
    monkeypatch.setattr(ephemeral, "load_prepared_run", load)
    monkeypatch.setattr(sdk_runner, "agent_run_thread", worker)
    monkeypatch.setattr(evaluation_snapshot, "prepare_a2a_snapshot", compile_snapshot)

    async def compile_debug(**options):
        assert (options["user_id"], options["tenant_id"], options["language"]) == (actor.user_id, actor.tenant_id, "en")
        assert options["is_debug"] and options["override_version_no"] == 0 and options["enable_planning"]
        assert "wait" in options["query"] and "conversation_id" not in options
        from agentos.protocol import ToolBinding

        resource = template.resource.model_copy(update={
            "version_no": 0,
            "tools": [ToolBinding(tool_id=name, version="1") for name in ("create_plan", "update_plan")],
        })
        fields = template.model_dump(exclude={"run_id", "runtime_metadata"})
        return PreparedEvaluationRun.model_validate(fields | {
            "resource": resource, "input": template.input.model_copy(update={"query": options["query"]}),
            "conversation_id": 0,
        })

    def scoped_knowledge(request, conversation, user_id, tenant_id):
        assert request.conversation_id == 123 and conversation is None
        assert request.knowledge_scope is not None
        assert (user_id, tenant_id) == (actor.user_id, actor.tenant_id)
        knowledge = ResolvedKnowledgeScope(
            desired_scope=request.knowledge_scope.model_dump(), tool_params=ToolParamsRequest(agents={}),
            local_knowledge_ids=["7"], local_display_names=["Allowed"], aidp_disabled=True,
            warnings=[{"code": "KNOWLEDGE_SCOPE_ITEM_UNAVAILABLE", "source": "local", "count": 1}],
        )
        return evaluation_snapshot.PreparedNativeKnowledge(knowledge, 0, {(7, 0): {}})

    authorize = Mock(return_value={})
    conversation_read = Mock(side_effect=AssertionError("Debug accessed the correlated conversation"))
    from permission.authorization import agent_debug as agent_debug_access
    monkeypatch.setattr(agent_debug_access, "authorize_debug_version", authorize)
    monkeypatch.setattr(run_controls, "preflight_turn_controls", Mock())
    monkeypatch.setattr(evaluation_snapshot, "get_conversation", conversation_read)
    monkeypatch.setattr(evaluation_snapshot, "run_blocking", inline)
    monkeypatch.setattr(evaluation_snapshot, "_authorize_prepared_metadata", AsyncMock())
    monkeypatch.setattr(evaluation_snapshot, "prepare_native_knowledge", scoped_knowledge)
    monkeypatch.setattr(evaluation_snapshot, "uuid4", lambda: SimpleNamespace(hex=run_id))
    monkeypatch.setattr(compile_run, "create_agent_run_info", compile_debug)
    assert not hasattr(runtime_client, "forward_agent_run")
    signer = AsyncMock(return_value=[{"object_name": object_name, "presigned_url": "https://signed.invalid/report"}])
    monkeypatch.setattr(agentos_events, "run_blocking", signer)

    app = FastAPI(root_path="/api")
    app.add_middleware(AgentOSMiddleware)
    app.include_router(ephemeral.create_ephemeral_run_router())
    app.include_router(resume.create_run_lifecycle_router())
    management = FastAPI()
    management.include_router(conversation_run.router)
    monkeypatch.setattr(conversation_run, "get_current_user_id", lambda tenant: (actor.user_id, tenant))
    manager.start()
    try:
        with serve(app) as base:
            client = AgentOSClient(base, lambda **kwargs: _local_http_client(**kwargs))
            monkeypatch.setattr(runtime_client, "_agentos_client", lambda: client)
            async with httpx.AsyncClient(trust_env=False) as unauthenticated:
                rejected = await unauthenticated.post(
                    f"{base}/api{AgentOperation.RUN_EPHEMERAL.value}", json=template.model_dump(mode="json"),
                )
            assert rejected.status_code == 401 and not executions

            request = AgentRequest(query="finish", agent_id=7, version_no=3, is_debug=True)
            success = await runtime_client.forward_a2a_run(request, actor.user_id, actor.tenant_id)
            frames = [json.loads(frame[6:]) async for frame in success.body_iterator]
            assert frames[0] == {"type": "final_answer", "content": "answer"}
            assert frames[1]["type"] == "files" and len(frames) == 2
            assert json.loads(frames[1]["content"])["file_uploads"][0]["object_name"] == object_name
            assert signer.await_args.args[2] == [{"object_name": object_name, "file_name": "report.txt", "status": "success"}]

            live = await runtime_client.forward_a2a_run(
                request.model_copy(update={"query": "wait"}), actor.user_id, actor.tenant_id,
            )
            assert live.status_code == 200
            assert json.loads((await anext(live.body_iterator))[6:]) == frames[0]
            await live.body_iterator.aclose()
            deadline = asyncio.get_running_loop().time() + 3
            while any(stage.exists() for stage in stages) or released.call_count != 2:
                if asyncio.get_running_loop().time() >= deadline:
                    break
                await asyncio.sleep(0.02)
            assert calls == ["finish", "wait"] and len(stages) == 2 and not any(stage.exists() for stage in stages)
            assert worker_stopped.is_set()
            assert all(item.future.done() for item in executions)
            assert released.call_count == reserve.call_count == 2

            reserve.side_effect = ephemeral.AgentRunConcurrencyExceededError
            overloaded = await runtime_client.forward_a2a_run(request, actor.user_id, actor.tenant_id)
            assert overloaded.status_code == 429 and overloaded.headers["Retry-After"] == "1"
            error = json.loads(b"".join([chunk async for chunk in overloaded.body_iterator]))
            assert error["code"] == "THREAD_POOL_CAPACITY_FULL" and error["retryable"] is True
            assert len(executions) == 2 and released.call_count == 2

            reserve.side_effect = None
            worker_stopped.clear()
            headers = {"Authorization": actor.tenant_id, "Cookie": "NEXT_LOCALE=en"}
            with serve(management) as public_url:
                async with httpx.AsyncClient(base_url=public_url, trust_env=False, timeout=4) as browser:
                    async with browser.stream("POST", "/agent/run", headers=headers, json={
                        "query": "wait", "agent_id": 7, "is_debug": True, "enable_plan": True, "conversation_id": 123,
                        "metadata": {"ticket": "42"},
                        "knowledge_scope": {"local": {"mode": "override", "knowledge_ids": ["7", "8"]},
                                            "aidp": {"mode": "disabled"}},
                    }) as debug:
                        assert debug.status_code == 200 and debug.headers["run_id"] == f"debug-{run_id}"
                        assert debug.headers["conversation_id"] == "123"
                        lines = debug.aiter_lines()
                        scope_event = json.loads((await anext(lines))[6:])
                        assert scope_event["type"] == "knowledge_scope_resolved"
                        assert scope_event["content"]["effective"]["local"]["knowledge_ids"] == ["7"]
                        assert scope_event["content"]["warnings"] == [
                            {"code": "KNOWLEDGE_SCOPE_ITEM_UNAVAILABLE", "source": "local", "count": 1},
                        ]
                        permit_plan.set()
                        debug_events = []
                        async for line in lines:
                            if line.startswith("data: "):
                                debug_events.append(json.loads(line[6:]))
                                if len(debug_events) == 3:
                                    break
                        assert [event["type"] for event in debug_events] == [
                            "plan", "plan_step_update", "plan_step_update",
                        ]
                        created = json.loads(debug_events[0]["content"])
                        assert created["title"] == "Debug plan"
                        assert [json.loads(event["content"]) for event in debug_events[1:]] == [
                            {"step_id": "0", "status": "completed"},
                            {"step_id": "1", "status": "in_progress"},
                        ]
                        stop_url = f"/agent/stop/{debug.headers['run_id']}"
                        foreign = await browser.get(stop_url, headers={"Authorization": "foreign"})
                        assert foreign.json()["already_stopped"] is True and not cancel_signals
                        stopped = await browser.get(stop_url, headers=headers)
                        assert stopped.status_code == 200 and "already_stopped" not in stopped.json()
                        assert cancel_signals == {(debug_lifecycle.debug_owner(actor), f"debug-{run_id}")}
                        assert not [line async for line in lines if line]
            assert worker_stopped.is_set() and len(executions) == 3 and all(item.future.done() for item in executions)
            assert not debug_states and not stages[-1].exists()
            assert released.call_count == 3 and reserve.call_count == 4
            redis.assert_not_called()
            authorize.assert_called_once_with(7, 0, actor.user_id, actor.tenant_id)
            conversation_read.assert_not_called()
    finally:
        await manager.shutdown(timeout=2)


async def _assert_automation_proposal_callback(monkeypatch):
    from unittest.mock import AsyncMock, Mock

    from agentos.protocol import AgentResource, ManagementOperation, ToolBinding
    from nexent.core.agents.orchestration.builtin_tools import AUTOMATION_PROPOSAL_TOOL
    from management.api.automation import agentos_callback as callback_api
    from management.services.automation import agentos_callback, proposal
    from nexent.core.agents.cores.smolagents.agent import NexentAgent
    from runtime.agentos.automation import context as automation_context, proposals as automation_proposals
    from runtime.agentos.lifecycle import commands as resume
    from runtime.agentos.prepared.automation import materialize_automation_tool

    actor = ServicePrincipal("proposal-user", "proposal-tenant")
    reference = AgentRunReference(conversation_id=56, run_id="c" * 32)
    turn = SimpleNamespace(reference=reference, user_id=actor.user_id, tenant_id=actor.tenant_id,
                           assistant_message_id=None)
    confirmed = SimpleNamespace(**{**vars(turn), "assistant_message_id": 91})
    observations = Mock()
    sources = []

    def owned_turn(ref, user_id, tenant_id):
        return turn if (ref, user_id, tenant_id) == (reference, actor.user_id, actor.tenant_id) else None

    def inspect(run_id, user_id, tenant_id, conversation_id, **_):
        assert (run_id, user_id, tenant_id, conversation_id) == (
            reference.run_id, actor.user_id, actor.tenant_id, reference.conversation_id,
        )
        return {"conversation_id": conversation_id, "status": "running", "cancellation_requested": False}

    async def inline(_name, fn, *args, lane=None, owner=None, **kwargs):
        return fn(*args, **kwargs)

    async def create(request, tenant_id, user_id, **options):
        assert (tenant_id, user_id) == (actor.tenant_id, actor.user_id)
        assert request.message == "Remind me every Monday" and request.agent_version_no == 3
        assert options["persist_conversation_exchange"] is False and options["force_llm"] is True
        sources.append(options["source_message_id"])
        return {"proposal_id": 84, "title": "Weekly reminder"}

    monkeypatch.setattr(agentos_callback, "run_blocking", inline)
    monkeypatch.setattr(conversation_admission_state, "automation_turn", owned_turn)
    confirm = Mock(return_value=confirmed)
    monkeypatch.setattr(turn_store, "confirm_turn", confirm)
    def read_source(current):
        if current is not confirmed:
            return None
        return {"agent_id": 7, "agent_version_no": 3, "source_message_id": 92,
                "user_message": "Remind me every Monday"}

    monkeypatch.setattr(conversation_admission_state, "automation_source", read_source)
    monkeypatch.setattr(proposal.agent_automation_facade, "create_proposal", AsyncMock(side_effect=create))
    monkeypatch.setattr(automation_context, "run_blocking", inline)
    monkeypatch.setattr(conversation_admission_state, "automation_turn", owned_turn)
    monkeypatch.setattr(conversation_admission_state, "automation_source", read_source)
    local_confirmation = Mock(return_value=confirmed)
    monkeypatch.setattr(conversation_admission_state, "confirm_admitted_turn", local_confirmation)
    monkeypatch.setattr(automation_proposals, "_create_from_turn", create)
    monkeypatch.setattr(resume, "_control_io", inline)
    monkeypatch.setattr(resume, "read_execution", inspect)
    monkeypatch.setattr(resume, "runtime_state_service", SimpleNamespace(enabled=False))

    runtime = FastAPI(root_path="/api")
    runtime.add_middleware(AgentOSMiddleware)
    runtime.include_router(resume.create_run_lifecycle_router())
    management = FastAPI(root_path="/api")
    management.add_middleware(GatewayIdentityMiddleware, audience="management", required=True)
    management.include_router(callback_api.router)
    with serve(runtime) as runtime_url, serve(management) as management_url:
        monkeypatch.setattr(agentos_callback, "_agentos_client",
                            lambda: AgentOSClient(runtime_url, lambda **kw: _local_http_client(**kw)))
        resource = AgentResource(
            agent_id=7, version_no=3, name="agent", description="", prompt_templates={},
            tools=[ToolBinding(tool_id=AUTOMATION_PROPOSAL_TOOL, version="1")],
        )
        config = materialize_automation_tool(resource, actor, reference)[AUTOMATION_PROPOSAL_TOOL]
        tool = NexentAgent.create_builtin_tool(SimpleNamespace(observer=observations), config)
        response = await asyncio.to_thread(tool.forward, "Untrusted text supplied by the model")
        assert "scheduled-task proposal is ready" in response
        assert observations.add_message.call_args.args[1].value == "automation_proposal"
        assert json.loads(observations.add_message.call_args.args[2])["proposal_id"] == 84

        operation = ManagementOperation.AUTOMATION_PROPOSAL
        path = f"/api{operation.value}"
        body = reference.model_dump_json().encode()
        async with httpx.AsyncClient(base_url=management_url, trust_env=False) as client:
            raw = await client.post(path, content=body)
            forward = sign_call(AgentOperation.RUN, body, actor)
            rejected = await client.post(path, content=body, headers={"Authorization": f"Bearer {forward}"})
            foreign = sign_call(operation, body, ServicePrincipal(actor.user_id, "other"))
            denied = await client.post(path, content=body, headers={"Authorization": f"Bearer {foreign}"})
            valid = sign_call(operation, body, actor)
            tampered = await client.post(path, content=body + b" ", headers={"Authorization": f"Bearer {valid}"})
            another = reference.model_copy(update={"run_id": "d" * 32}).model_dump_json().encode()
            cross_run = sign_call(operation, another, actor)
            forbidden = await client.post(path, content=another, headers={"Authorization": f"Bearer {cross_run}"})
        assert (raw.status_code, rejected.status_code, denied.status_code, tampered.status_code) == (401, 401, 404, 401)
        assert forbidden.status_code == 404
    assert sources == [92]
    local_confirmation.assert_called_once_with(reference, actor.user_id, actor.tenant_id)
    confirm.assert_not_called()


@pytest.mark.stage("D3")
@pytest.mark.case_id("AOS-TRANSPORT-D3-001")
@pytest.mark.asyncio
async def test_nl2skill_creation_over_signed_agentos(monkeypatch):
    from unittest.mock import AsyncMock, Mock

    from contracts.agent.requests import SystemAgentRef
    from management.api.skill import creation
    from management.services.agent.runtime import client as runtime_client
    from management.services.conversation.creator import checkpoints as creator_checkpoints
    from management.services.conversation.creator import execution as creator_execution
    from management.services.conversation import model_preferences
    from management.services.skill import creation as skill_service
    from management.services.model import creator_snapshot
    from nexent.core.agents.orchestration import entry as sdk_runner
    from nexent.core.concurrency import LanePolicy, ThreadManager
    from nexent.core.utils.observer import ProcessType
    from runtime.agentos.creator import definition as creator_definition
    from runtime.agentos.lifecycle import ephemeral

    actor = ServicePrincipal("skill-owner", "skill-tenant")
    monkeypatch.setattr(environment, "JWT_SECRET", "synthetic-skill-transport-secret")
    monkeypatch.setattr(creation, "ENABLE_AGENT_WORKBENCH", True)
    monkeypatch.setattr(creation, "get_current_user_info", lambda _: (actor.user_id, actor.tenant_id, "en"))

    def owns(conversation_id, *, user_id, tenant_id):
        return (conversation_id, user_id, tenant_id) == (42, actor.user_id, actor.tenant_id)

    starts, checkpoints = [], []

    def save(request, **scope):
        starts.append((request, scope))
        return 43

    ref = SystemAgentRef("shared", "nl2skill_main", 77, 0)
    monkeypatch.setattr(creator_execution.system_agent_provider, "get_creator_ref", lambda *_: ref)
    monkeypatch.setattr(creator_execution, "get_conversation_history", lambda cid, user: (
        {"agent_id": ref.agent_id, "message_records": []} if owns(cid, user_id=user, tenant_id=actor.tenant_id) else None
    ))
    monkeypatch.setattr(creator_execution, "prepare_creation_history", lambda **_: (42, 1))
    monkeypatch.setattr(creator_execution, "save_message", save)
    monkeypatch.setattr(model_preferences, "read_model_preferences", lambda *_: {
        "model_parameter_preferences": {"11": {"temperature": 0.3}},
    })
    monkeypatch.setattr(creator_execution, "claim_creator", AsyncMock(return_value="reservation"))
    monkeypatch.setattr(creator_execution, "CreatorControl", lambda: SimpleNamespace(
        generation="skill-test-run", admit=AsyncMock(), cancel=Mock(), guard_preparation=lambda *_: None,
    ))
    monkeypatch.setattr(creator_execution, "launch_creator", AsyncMock(side_effect=lambda stream, **_: stream))
    monkeypatch.setattr(creator_checkpoints, "checkpoint_creator_message", lambda *args: checkpoints.append(args))
    monkeypatch.setattr(creator_definition, "read_system_creator", lambda agent, version, key: (
        {"agent_id": agent, "version_no": version, "max_steps": 5} if (agent, version, key) == (77, 0, "nl2skill_main") else None
    ))
    record = saved_llm_record(monkeypatch, {
        "model_id": 11, "tenant_id": actor.tenant_id, "model_type": "llm", "model_factory": "openai",
        "delete_flag": "N", "display_name": "creator", "model_name": "demo", "model_repo": None,
        "base_url": "http://provider.invalid/v1", "api_key": "synthetic-private-model-key", "update_time": "2026-11-10T00:00:00",
    })

    def read_model(model_id, tenant_id):
        return record if (model_id, tenant_id) == (11, actor.tenant_id) else None

    monkeypatch.setattr(creator_snapshot, "get_model_by_model_id", read_model)
    monkeypatch.setattr(creator_snapshot, "preflight_turn_controls", lambda *_: None)
    monkeypatch.setattr(creator_snapshot, "_resolve_input_budget", lambda _: (8192, {}, None))
    monkeypatch.setattr(creator_snapshot, "_resolve_context_budget", lambda **_: None)
    monkeypatch.setattr(prepared_evaluation, "get_model_by_model_id", read_model)
    calls = []
    stopped = threading.Event()

    def worker(info):
        calls.append(info)
        assert info.agent_config.output_protocol == "final_envelope" and not info.agent_config.tools
        assert info.conversation_id is None and info.sandbox_config is None
        assert info.model_config_list[0].resolved_profile.parameter_values["temperature"] == 0.3
        assert info.model_config_list[0].api_key == record["api_key"]
        if "failing request" in info.query:
            info.observer.add_message("", ProcessType.FINAL_ANSWER, "private provider details")
            raise RuntimeError("private provider details")
        output = (
            '<skill_metadata>\n{"name":"example","description":"Example Skill","tags":["sample"]}\n'
            '</skill_metadata>\n<file path="scripts/run.py">\nprint(1)\n</file>\n<summary>Updated</summary>'
        )
        info.observer.add_message(info.agent_config.name, ProcessType.FINAL_ANSWER, output)
        if "wait for disconnect" in info.query and info.stop_event.wait(5):
            stopped.set()

    monkeypatch.setattr(sdk_runner, "agent_run_thread", worker)
    manager = ThreadManager("skill-transport", {
        "agent-run": LanePolicy(name="agent-run", max_workers=1, max_queue_size=0, queue_timeout_seconds=2),
    })
    monkeypatch.setattr(ephemeral, "runtime_thread_manager", manager)

    async def blocking(_name, function, *args, lane=None, owner=None, **kwargs):
        return await asyncio.to_thread(function, *args, **kwargs)

    for module in (creation, prepared_evaluation, creator_execution, creator_checkpoints):
        monkeypatch.setattr(module, "run_blocking", blocking)
    runtime = FastAPI(root_path="/api")
    runtime.add_middleware(AgentOSMiddleware)
    runtime.include_router(ephemeral.create_ephemeral_run_router())
    management = FastAPI()
    management.include_router(creation.skill_creator_router, prefix="/api")
    management.dependency_overrides[creation.require_skill_create_permission] = lambda: None

    body = {"query": 'Update <use_script path="scripts/run.py" />', "model_id": 11,
            "conversation_id": 42, "persist_history": True,
            "draft_snapshot": {"files": [{"path": "scripts/run.py", "content": "old"}]}}
    path = "/api/skills/nl2skill/run"
    manager.start()
    try:
        with serve(runtime) as upstream, serve(management) as public:
            client = AgentOSClient(upstream, lambda **kwargs: _local_http_client(**kwargs))
            monkeypatch.setattr(runtime_client, "_agentos_client", lambda: client)
            async with httpx.AsyncClient(trust_env=False, timeout=8) as http:
                rejected = await http.post(f"{upstream}/api{AgentOperation.RUN_EPHEMERAL.value}", json={})
                assert rejected.status_code == 401
                snapshot = skill_service.prepare_nl2skill_snapshot(
                    creation.NL2SkillRunRequest.model_validate(body), actor.user_id, actor.tenant_id, "en",
                )
                foreign_model = await client.run_ephemeral(snapshot, actor.user_id, "foreign-tenant")
                assert foreign_model.status_code == 404
                _ = [chunk async for chunk in foreign_model.body_iterator]
                assert not calls
                foreign = await http.post(public + path, json={**body, "conversation_id": 99})
                assert foreign.status_code == 400 and not calls and not starts
                response = await http.post(public + path, json=body)
                assert response.status_code == 200 and response.headers["conversation_id"] == "42", response.text
                events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
                assert events[0]["paths"] == ["scripts/run.py"] and events[-1]["type"] == "done"
                assert any(item["type"] == "file_content" and item["path"] == "scripts/run.py" for item in events)
                metadata, = [item for item in events if item["type"] == "skill_metadata"]
                assert metadata["name"] == "example" and metadata["description"] == "Example Skill"
                assert metadata["tags"] == ["sample"]
                assert metadata["sequence"] < next(item["sequence"] for item in events
                                                   if item["type"] == "file_content")
                message, scope = starts[0]
                assert message.conversation_id == 42 and message.role == "assistant"
                assert scope == {"user_id": actor.user_id, "tenant_id": actor.tenant_id,
                                 "status": "streaming", "streaming_owner": "management"}
                assert checkpoints[-1][:3] == (43, 42, actor.user_id)
                assert checkpoints[-1][-1] == "completed"
                stored_metadata, = [
                    json.loads(unit["unit_content"]) for checkpoint in checkpoints
                    for unit in checkpoint[3] if unit["unit_type"] == "skill_metadata"
                ]
                assert stored_metadata["type"] == "skill_metadata" and stored_metadata["name"] == "example"
                assert stored_metadata["description"] == "Example Skill" and stored_metadata["tags"] == ["sample"]
                failure = await http.post(public + path, json={**body, "query": "failing request"})
                assert "NL2Skill execution failed." in failure.text and "private provider details" not in failure.text
                assert '"type": "done"' not in failure.text and checkpoints[-1][-1] == "failed"
                async with http.stream("POST", public + path, json={
                    **body, "query": "wait for disconnect", "persist_history": False,
                    "conversation_id": None, "model_parameter_preferences": {"11": {"temperature": 0.3}},
                }) as streaming:
                    async for line in streaming.aiter_lines():
                        if line.startswith("data: "):
                            break
                assert await asyncio.to_thread(stopped.wait, 4)
    finally:
        await manager.shutdown(timeout=5)


@pytest.mark.stage("D3")
@pytest.mark.case_id("AOS-TRANSPORT-D3-001")
@pytest.mark.asyncio
async def test_nl2agent_run_and_signed_draft_callback(monkeypatch):
    from contextlib import nullcontext

    from agentos.protocol import ManagementOperation, NL2AgentToolCall
    from tools.nl2agent.tool_config import NL2A_WRAPPER_NAME, SAVE_AGENT_DRAFT_FIELDS_NAME
    from management.api.agent.creator import routes as creator
    from management.api.agent.creator import tools_callback as callback_api
    from management.services.agent.creator import run as creator_run
    from management.services.agent.nl2agent import callback as nl2agent_callback
    from management.services.agent.nl2agent import drafts as nl2agent
    from management.services.agent.runtime import client as runtime_client
    from management.services.model import creator_snapshot
    from nexent.core.agents.orchestration import entry as sdk_runner
    from nexent.core.agents.cores.smolagents.agent import NexentAgent
    from nexent.core.concurrency import LanePolicy, ThreadManager
    from nexent.core.utils.observer import ProcessType
    from runtime.agentos.lifecycle import ephemeral
    from runtime.agentos.nl2agent import draft_tools as nl2agent_draft_tools

    actor = ServicePrincipal("creator-user", "creator-tenant")
    monkeypatch.setattr(environment, "JWT_SECRET", "synthetic-nl2agent-transport-secret")
    monkeypatch.setattr(creator, "get_current_user_info", lambda *_: (actor.user_id, actor.tenant_id, "en"))
    grants = {}

    def set_grant(key, value, *, ex, nx):
        assert ex > 0 and nx
        if key in grants:
            return None
        grants[key] = value
        return True

    monkeypatch.setattr(nl2agent_callback, "get_redis_client", lambda: SimpleNamespace(
        set=set_grant, get=grants.get, delete=lambda key: grants.pop(key, None),
    ))
    monkeypatch.setattr(nl2agent_callback, "get_db_session", lambda: nullcontext(object()))
    monkeypatch.setattr(nl2agent_callback, "tenant_membership_matches", lambda _, user, tenant: (
        user, tenant,
    ) == (actor.user_id, actor.tenant_id))

    async def verified(**scope):
        assert scope == {"agent_id": 7, "user_id": actor.user_id, "tenant_id": actor.tenant_id}
        return SimpleNamespace(content={"text": "Verified editable draft"})

    monkeypatch.setattr(creator_run, "build_verified_bound_resources_context", verified)
    record = saved_llm_record(monkeypatch, {
        "model_id": 11, "tenant_id": actor.tenant_id, "model_type": "llm", "model_factory": "openai",
        "delete_flag": "N", "display_name": "creator", "model_name": "demo", "model_repo": None,
        "base_url": "http://provider.invalid/v1", "api_key": "synthetic-model-key", "update_time": "2026-11-10T00:00:00",
    })
    monkeypatch.setattr(creator_snapshot, "preflight_turn_controls", lambda *_: None)
    monkeypatch.setattr(creator_snapshot, "get_model_by_model_id", lambda *_: record)
    monkeypatch.setattr(creator_snapshot, "_resolve_input_budget", lambda _: (8192, {}, None))
    monkeypatch.setattr(creator_snapshot, "_resolve_context_budget", lambda **_: None)
    monkeypatch.setattr(prepared_evaluation, "get_model_by_model_id", lambda *_: record)
    writes = []
    observed_runs = []
    stopped = threading.Event()

    def save(**args):
        writes.append(args)
        return {"status": "success", "agent_id": 7, "created": False, "updated_fields": ["description"]}

    def authorize(**scope):
        assert scope == {"agent_id": 7, "user_id": actor.user_id, "tenant_id": actor.tenant_id}

    def save_local(agent_id, fields, tenant_id, user_id):
        return save(agent_id=agent_id, fields=fields, tenant_id=tenant_id, user_id=user_id)

    monkeypatch.setattr(nl2agent, "save_agent_draft_fields_impl", save)
    from management.services.agent.creator import draft_commands
    monkeypatch.setattr(draft_commands, "save_creator_draft_fields", save_local)
    monkeypatch.setattr(nl2agent_draft_tools, "authorize_creator_draft",
                        lambda agent_id, tenant_id, user_id: authorize(
                            agent_id=agent_id, tenant_id=tenant_id, user_id=user_id))
    from functools import partial
    monkeypatch.setattr(nl2agent_draft_tools, "load_nl2agent_tool_grant", partial(
        nl2agent_draft_tools.load_nl2agent_tool_grant,
        redis_client=nl2agent_callback.get_redis_client, sessions=nl2agent_callback.get_db_session,
        membership_matches=nl2agent_callback.tenant_membership_matches,
    ))
    monkeypatch.setattr(draft_commands, "load_nl2agent_tool_grant", nl2agent_draft_tools.load_nl2agent_tool_grant)
    from management.services.agent import authorization
    monkeypatch.setattr(authorization, "require_agent_draft_edit", authorize)

    def worker(info):
        observed_runs.append(info.workspace_run_id)
        assert info.agent_config.context_items[-1].content["text"] == "Verified editable draft"
        assert info.mcp_host is None and info.model_config_list[0].api_key == record["api_key"]
        configs = {tool.name: tool for tool in info.agent_config.tools}
        if "clarification card" in info.query:
            tool = NexentAgent.create_langchain_tool(None, configs[NL2A_WRAPPER_NAME])
            content = tool.forward(agent_id=7, subtype="requirement_clarification", resource_result=None,
                                   questions=[{"question_id": "intent", "question_type": "text", "title": "What is needed?"}])
            info.observer.add_message("creator", ProcessType.EXECUTION_LOGS, content)
            info.observer.add_message("creator", ProcessType.FINAL_ANSWER, "must not follow the card")
        elif "wait for disconnect" in info.query:
            info.observer.add_message("creator", ProcessType.FINAL_ANSWER, "started")
            if info.stop_event.wait(5):
                stopped.set()
        else:
            tool = NexentAgent.create_langchain_tool(None, configs[SAVE_AGENT_DRAFT_FIELDS_NAME])
            forbidden = tool.forward(agent_id=8, fields={"description": "bad scope"})
            assert forbidden["code"] == "agent_context_mismatch" and not writes
            content = tool.forward(agent_id=7, fields={"description": "new description"})
            assert '"status":"success"' in content
            info.observer.add_message("creator", ProcessType.FINAL_ANSWER, "saved")

    monkeypatch.setattr(sdk_runner, "agent_run_thread", worker)
    manager = ThreadManager("agent-creator-transport", {
        "agent-run": LanePolicy(name="agent-run", max_workers=2, max_queue_size=0, queue_timeout_seconds=2),
    })
    monkeypatch.setattr(ephemeral, "runtime_thread_manager", manager)

    async def blocking(_name, function, *args, lane=None, owner=None, **kwargs):
        return await asyncio.to_thread(function, *args, **kwargs)

    for module in (creator, creator_run, nl2agent_callback, draft_commands, nl2agent_draft_tools, prepared_evaluation):
        monkeypatch.setattr(module, "run_blocking", blocking)
    runtime = FastAPI(root_path="/api")
    runtime.add_middleware(AgentOSMiddleware)
    runtime.include_router(ephemeral.create_ephemeral_run_router())
    management = FastAPI(root_path="/api")
    management.include_router(creator.router)
    management.include_router(callback_api.router)
    management.dependency_overrides[creator.require_agent_create_permission] = lambda: None
    manager.start()
    try:
        with serve(runtime) as upstream, serve(management) as public:
            monkeypatch.setattr(environment, "MANAGEMENT_AGENTOS_URL", public)
            client = AgentOSClient(upstream, lambda **kwargs: _local_http_client(**kwargs))
            monkeypatch.setattr(runtime_client, "_agentos_client", lambda: client)
            async with httpx.AsyncClient(trust_env=False, timeout=8) as http:
                body = {"agent_id": 7, "model_id": 11, "persist_history": False}
                path = public + "/api/agent/nl2agent/run"
                response = await http.post(path, json={**body, "query": "Update the draft"})
                assert response.status_code == 200 and "saved" in response.text, response.text
                assert len(writes) == 1 and not grants
                assert writes[0]["agent_id"] == 7 and writes[0]["tenant_id"] == actor.tenant_id
                assert writes[0]["user_id"] == actor.user_id and writes[0]["fields"].description == "new description"
                operation = ManagementOperation.NL2AGENT_TOOL
                callback = NL2AgentToolCall(run_id=observed_runs[0], agent_id=7, tool="save_agent_draft_fields",
                                           arguments={"fields": {"description": "closed grant"}}).model_dump_json().encode()
                denied = await http.post(public + "/api" + operation.value, content=callback, headers={
                    "Authorization": "Bearer " + sign_call(operation, callback, actor),
                })
                assert denied.status_code == 404 and len(writes) == 1
                card = await http.post(path, json={**body, "query": "Ask for a clarification card"})
                events = [json.loads(line[6:]) for line in card.text.splitlines() if line.startswith("data: ")]
                assert [item["type"] for item in events][-1:] == ["nl2a"], card.text
                assert "must not follow the card" not in card.text and not grants
                async with http.stream("POST", path, json={**body, "query": "wait for disconnect"}) as stream:
                    async for line in stream.aiter_lines():
                        if "started" in line:
                            break
                assert await asyncio.to_thread(stopped.wait, 4)
                for _ in range(40):
                    if not grants:
                        break
                    await asyncio.sleep(0.05)
                assert not grants
    finally:
        await manager.shutdown(timeout=5)


@pytest.mark.stage("D3")
@pytest.mark.case_id("AOS-TRANSPORT-D3-001")
@pytest.mark.parametrize("fallback", [False, True])
@pytest.mark.asyncio
async def test_saved_user_compatibility_over_signed_http(monkeypatch, fallback):
    await _assert_runtime_legacy_ingress_and_lifecycle(monkeypatch)


@pytest.mark.stage("D3")
@pytest.mark.case_id("AOS-TRANSPORT-D3-001")
@pytest.mark.parametrize("mode", [
    "prepared", "unsupported", "unrecorded", "disconnect", "recovered", "source-race", "newer-history",
])
@pytest.mark.asyncio
async def test_background_management_handoff_over_signed_http(monkeypatch, mode):
    from contracts.errors.exceptions import AgentBackgroundError
    from web.server.app_factory import create_app
    from agentos.protocol import BODY_KEY, PRINCIPAL_KEY, ManagementOperation
    from infrastructure.rdb.conversation_admission_state import SavedUserTurn
    from management.services.agent.background import dispatch as background
    from management.services.agent.runtime import client as runtime_client
    from contracts.conversation.messages import HistoryItem

    actor = ServicePrincipal("background-user", "background-tenant")
    reference = AgentRunReference(run_id="8" * 32, conversation_id=42)
    monkeypatch.setattr(environment, "JWT_SECRET", "synthetic-background-http-key")
    record = {
        "run_id": 5, "runtime_run_id": reference.run_id, "conversation_id": 42,
        "user_id": actor.user_id, "tenant_id": actor.tenant_id, "status": "RUNNING",
        "generated_prompt": None if mode in {"recovered", "source-race", "newer-history"} else "hello",
        "user_message_id": None if mode in {"unrecorded", "recovered", "source-race", "newer-history"} else 23,
    }
    snapshot = PreparedAgentRun.model_validate({
        **reference.model_dump(), "mode": "nexent", "input": {"query": "hello"},
        "resource": {"agent_id": 2, "version_no": 3, "name": "background_agent", "description": "test",
                     "prompt_templates": {"system_prompt": "Answer"}, "tools": []},
        "models": {"llm": {"model_id": 7, "alias": "llm", "revision": "fixture"}},
    })
    prepared, legacy, projected, stopped, writes = [], [], [], [], []
    projecting, stop_received = threading.Event(), threading.Event()
    state = {}

    async def control(_task, function, *args, **kwargs):
        kwargs.pop("lane", None)
        kwargs.pop("owner", None)
        return function(*args, **kwargs)

    def owned(_conversation, *, user_id, tenant_id):
        return (user_id, tenant_id) == (actor.user_id, actor.tenant_id)

    def lookup(run_id, tenant, user, *, conversation_id):
        assert (run_id, tenant, user, conversation_id) == (
            reference.run_id, actor.tenant_id, actor.user_id, 42,
        )
        return record.copy()

    def update(run_id, values, user, *, expected_statuses, tenant_id, expected_source=None):
        assert (run_id, user, tenant_id, expected_statuses) == (5, actor.user_id, actor.tenant_id, ["RUNNING"])
        if expected_source is not None:
            assert expected_source == {"generated_prompt": None, "user_message_id": None}
            if mode == "source-race":
                record.update(generated_prompt="newer", user_message_id=24)
                return None
        writes.append(values.copy())
        record.update(values)
        return record.copy()

    def source(conversation, user, tenant, message, query, files):
        assert (conversation, user, tenant, message, query, files) == (
            42, actor.user_id, actor.tenant_id, 23, "hello", None,
        )
        return SavedUserTurn(23, 8, "AUTOMATION")

    def head(conversation, user, tenant, query, files):
        if mode == "unrecorded":
            raise background.turns.PreparedTurnConflict
        return source(conversation, user, tenant, 23, query, files)

    async def compile_snapshot(request, ref, user, tenant, **options):
        if mode == "recovered":
            assert writes == [{"generated_prompt": "hello", "user_message_id": 23}]
        assert (ref, user, tenant) == (reference, actor.user_id, actor.tenant_id)
        assert request.model_id == 7 and request.enable_automation_tool is False
        assert request.tool_params.agents["root"].tools == {"search": {"top_k": 5}}
        assert options["current_user_message_id"] == 23
        assert options["automation_execution"] is True
        assert options["token_origin"].source == "scheduled_task"
        assert options["token_origin"].source_id is None
        return None if mode == "unsupported" else snapshot

    async def project(client, ref, row):
        assert ref == reference and row["projection_message_index"] == 9
        projecting.set()
        if mode == "disconnect":
            await asyncio.Future()
        if not projected:
            projected.append(61)
        return TrackedBackgroundResult(**ref.model_dump(), assistant_message_id=61, chunks=2)

    async def legacy_stream(**options):
        request = options["agent_request"]
        assert options["skip_user_save"] is True and request.model_id == 7
        assert (options["user_id"], options["tenant_id"]) == (actor.user_id, actor.tenant_id)
        assert request._projection_run_id == reference.run_id and request._message_source == "AUTOMATION"
        assert request.tool_params.agents["root"].tools == {"search": {"top_k": 5}}
        legacy.append(reference.run_id)

        async def events():
            yield b"data: answer\n\n"
            state.update(status="completed", assistant_message_id=61)
        return StreamingResponse(events())

    def read_state(run_id, user, tenant, conversation, **kwargs):
        assert (run_id, user, tenant, conversation) == (reference.run_id, actor.user_id, actor.tenant_id, 42)
        return state.copy() or None

    def forbidden_finish(*_args, **_kwargs):
        raise AssertionError("callback finalized the scheduler task")

    monkeypatch.setattr(background, "_io", control)
    monkeypatch.setattr(background, "conversation_belongs_to", owned)
    monkeypatch.setattr(automation_repository, "get_run_by_runtime_id", lookup)
    monkeypatch.setattr(automation_execution, "update_run", update)
    monkeypatch.setattr(automation_execution, "update_task", forbidden_finish)
    monkeypatch.setattr(background.turns, "read_saved_user_turn_by_id", source)
    monkeypatch.setattr(background.turns, "read_saved_user_turn_head", head)
    def source_history(conversation, message, query, user, tenant):
        assert (conversation, message, query, user, tenant) == (42, 23, "hello", actor.user_id, actor.tenant_id)
        return {
            "user_message_id": 23, "assistant_message_index": 9,
            "history": [HistoryItem(role="user", content="later turn")] if mode == "newer-history" else [],
        }

    monkeypatch.setattr(background.automation_conversation_adapter, "load_run_prompt", source_history)
    monkeypatch.setattr(background, "prepare_conversation_snapshot", compile_snapshot)
    async def unsupported_background(*_args):
        return None

    monkeypatch.setattr(background, "run_compatible_background", unsupported_background)
    monkeypatch.setattr(background, "_project", project)
    monkeypatch.setattr("infrastructure.rdb.conversation_state.conversation_belongs_to", owned)
    runtime = create_app(enable_monitoring=False)
    runtime.add_middleware(AgentOSMiddleware)

    @runtime.post(AgentOperation.RUN.value)
    async def start(request: Request):
        assert request.scope[PRINCIPAL_KEY] == actor
        assert PreparedAgentRun.model_validate_json(request.scope[BODY_KEY]) == snapshot
        assert record["projection_message_index"] == 9
        prepared.append(reference.run_id)
        return reference.model_dump()

    @runtime.post(AgentOperation.STOP.value)
    async def stop(request: Request):
        assert request.scope[PRINCIPAL_KEY] == actor
        call = AgentStop.model_validate_json(request.scope[BODY_KEY])
        assert call == AgentStop(**reference.model_dump(), prevent_start=True)
        stopped.append(call.run_id)
        stop_received.set()
        return {**reference.model_dump(), "status": "stopped", "latest_event_id": None, "cancellation_requested": True}

    with serve(runtime) as runtime_url:
        factory = _local_http_client
        client = AgentOSClient(runtime_url, factory)
        monkeypatch.setattr(runtime_client, "_agentos_client", lambda: client)
        payload = BackgroundRun(run_id=reference.run_id, request={
            "query": "hello", "agent_id": 2, "conversation_id": 42, "model_id": 7,
            "tool_params": {"agents": {"root": {"tools": {"search": {"top_k": 5}}}}},
        })
        async with factory() as raw:
            unsigned = await raw.post(f"{runtime_url}/api{'/internal/agentos/v1/agent/background'}", json=payload.model_dump())
            assert unsigned.status_code == 404
        with pytest.raises(AgentBackgroundError) as foreign:
            await background.dispatch_background(payload, ServicePrincipal(actor.user_id, "foreign-tenant"))
        assert foreign.value.status_code == 404
        if mode == "source-race":
            with pytest.raises(AgentBackgroundError) as raced:
                await background.dispatch_background(payload, actor)
            assert raced.value.status_code == 409
        elif mode == "disconnect":
            task = asyncio.create_task(background.dispatch_background(payload, actor))
            try:
                assert await asyncio.to_thread(projecting.wait, 5)
            finally:
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            assert await asyncio.to_thread(stop_received.wait, 5)
        elif mode in {"unsupported", "unrecorded", "newer-history"}:
            with pytest.raises(AgentBackgroundError) as rejected:
                await background.dispatch_background(payload, actor)
            assert rejected.value.status_code == 422
        else:
            result = await background.dispatch_background(payload, actor)
            assert (result.run_id, result.conversation_id, result.assistant_message_id) == (reference.run_id, 42, 61)
            if mode in {"prepared", "recovered"}:
                assert await background.dispatch_background(payload, actor) == result
    assert record["status"] == "RUNNING"
    if mode == "source-race":
        assert not prepared and not legacy and not projected and not writes
        assert record["user_message_id"] == 24 and record["generated_prompt"] == "newer"
    elif mode in {"prepared", "disconnect", "recovered"}:
        assert prepared == [reference.run_id] and not legacy
        assert record["projection_message_index"] == 9
        assert projected == ([61] if mode in {"prepared", "recovered"} else [])
        assert stopped == ([reference.run_id] if mode == "disconnect" else [])
        if mode == "recovered":
            assert writes == [{"generated_prompt": "hello", "user_message_id": 23}, {
                "projection_message_index": 9, "projection_memory_agent_id": None,
            }]
    else:
        assert not legacy and not prepared and not projected
        assert "projection_message_index" not in record
        if mode == "newer-history":
            assert not writes and record["user_message_id"] is None and record["generated_prompt"] is None


@pytest.mark.stage("D3")
@pytest.mark.case_id("AOS-TRANSPORT-D3-001")
@pytest.mark.parametrize("unsupported", [False, True])
@pytest.mark.asyncio
async def test_raw_northbound_preparation_over_signed_http(monkeypatch, unsupported):
    await _assert_runtime_legacy_ingress_and_lifecycle(monkeypatch)


@pytest.mark.stage("D3")
@pytest.mark.case_id("AOS-TRANSPORT-D3-001")
@pytest.mark.parametrize("workbench", [False, True])
@pytest.mark.asyncio
async def test_raw_scoped_preparation_over_signed_http(monkeypatch, workbench):
    await _assert_runtime_legacy_ingress_and_lifecycle(monkeypatch)


@pytest.mark.stage("D3")
@pytest.mark.case_id("AOS-TRANSPORT-D3-001")
@pytest.mark.parametrize("sampling", [False, True])
@pytest.mark.asyncio
@pytest.mark.parametrize("child_level", [None, "local", "docker"])
async def test_raw_model_profile_reaches_sdk_provider_over_signed_http(monkeypatch, tmp_path, sampling, child_level):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    from web.server.app_factory import create_app
    from agentos.protocol import BODY_KEY, PRINCIPAL_KEY, PreparedEphemeralRun
    from tools.snapshot import model_bindings as agent_model_config
    from tools.snapshot.model_bindings import create_model_config_from_record
    from management.services.agent.preparation import run as preparation
    from management.services.model.run import controls as run_controls
    from nexent.core.agents.contracts.config import AgentConfig
    from nexent.core.agents.cores.smolagents.agent import NexentAgent
    from nexent.core.model_service.profiles.runtime_parameters import merge_runtime_parameters

    actor = ServicePrincipal("profile-user", "profile-tenant")
    monkeypatch.setattr(environment, "JWT_SECRET", "synthetic-raw-profile-key")
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_DEFAULT_LEVEL", "local")
    monkeypatch.setattr(prepared_evaluation, "AGENT_WORKSPACE_ROOT", str(tmp_path / "profiles"))
    monkeypatch.setattr(agent_model_config, "_resolve_reasoning_capability", lambda *_args, **_kwargs: {
        "status": "supported", "control": "effort", "levels": ["low", "high"],
    })
    requests, snapshots = [], []
    provider = FastAPI()

    @provider.post("/v1/chat/completions")
    async def completion(request: Request):
        body = await request.json()
        assert request.headers["Authorization"] == "Bearer synthetic-runtime-key"
        assert body["stream"] is True
        requests.append(body)

        async def chunks():
            for delta, finish in [({"role": "assistant", "content": "answer"}, None), ({}, "stop")]:
                frame = {"id": "profile-completion", "object": "chat.completion.chunk", "created": 1,
                         "model": "provider-model", "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
                yield "data: " + json.dumps(frame) + "\n\n"
            yield "data: [DONE]\n\n"
        return StreamingResponse(chunks(), media_type="text/event-stream")

    async def control(_name, function, *args, **kwargs):
        kwargs.pop("lane", None)
        kwargs.pop("owner", None)
        return function(*args, **kwargs)

    monkeypatch.setattr(run_controls, "validate_agent_model_selection", lambda *_args: None)
    monkeypatch.setattr(run_controls, "preflight_agent_turn_controls", lambda *_args: None)
    monkeypatch.setattr(preparation, "_ensure_agent_reasoning_snapshot", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(preparation, "search_agent_info_by_agent_id", lambda *_args, **_kwargs: {"model_params_override": {}})
    with serve(provider) as provider_url:
        record = saved_llm_record(monkeypatch, {
            "model_id": 11, "tenant_id": actor.tenant_id, "delete_flag": "N", "model_type": "llm",
            "model_name": "provider-model", "model_repo": None, "display_name": "model-a", "model_factory": "OpenAI-API-Compatible",
            "api_key": "synthetic-runtime-key", "base_url": provider_url + "/v1", "update_time": "revision-1",
            "temperature": 0.8, "top_p": 0.9, "extra_params": {"enable_thinking": True, "reasoning_effort": "low"},
        }, reasoning_capability={"status": "supported", "control": "effort", "levels": ["low", "high"]})
        base = create_model_config_from_record(record)
        preferences = {"reasoning_effort": "high"}
        if sampling:
            preferences.update(temperature=0.3, top_p=0.7)
        expected = base.model_copy(update={
            "resolved_profile": merge_runtime_parameters(base.resolved_profile, {}, preferences),
        })

        def models(tenant, *, versions):
            assert tenant == actor.tenant_id
            versions[base.cite_name] = (11, "revision-1")
            return [base.model_copy(deep=True)]

        async def agent(**_kwargs):
            return AgentConfig(agent_id=7, version_no=0, name="root", description="", model_name=base.cite_name, tools=[],
                               worker_agents=[AgentConfig(agent_id=8, version_no=1, name="child", description="",
                                                         model_name=base.cite_name, tools=[],
                                                         sandbox_policy={"level": child_level, "auto_sync_outputs": False} if child_level else None)])

        monkeypatch.setattr(preparation, "load_agent_model_catalog", models)
        monkeypatch.setattr(preparation, "create_agent_config", agent)
        monkeypatch.setattr(agent_snapshot_models, "get_model_records", lambda filters, tenant: [record] if filters["display_name"] == base.cite_name else [])
        monkeypatch.setattr(prepared_evaluation, "get_model_by_model_id", lambda model_id, tenant: record if (model_id, tenant) == (11, actor.tenant_id) else None)
        runtime = create_app(enable_monitoring=False)
        runtime.add_middleware(AgentOSMiddleware)


        @runtime.post(AgentOperation.RUN_EPHEMERAL.value)
        async def invoke(request: Request):
            assert request.scope[PRINCIPAL_KEY] == actor
            payload = PreparedEphemeralRun.model_validate_json(request.scope[BODY_KEY])
            assert record["api_key"] not in payload.model_dump_json()
            snapshots.append(payload)
            info = prepared_evaluation.prepare_run_snapshot(payload, actor)
            by_alias = {model.cite_name: model for model in info.model_config_list}
            root = by_alias[info.agent_config.model_name]
            child = by_alias[info.agent_config.worker_agents[0].model_name]
            assert root.model_copy(update={"cite_name": expected.cite_name}) == expected
            assert child == base
            assert info.agent_config.worker_agents[0].sandbox_policy == (
                {"level": child_level, "auto_sync_outputs": False} if child_level else None
            )
            assert info.sandbox_config is None

            def call(config, role):
                sdk = NexentAgent(info.observer, [config], info.stop_event, tenant_id=actor.tenant_id)
                model = sdk.create_model(config.cite_name)
                return model([{"role": "user", "content": role}]).content

            try:
                for original, restored, role in [(expected, root, "root"), (base, child, "child")]:
                    assert await asyncio.to_thread(call, original, role) == "answer"
                    assert await asyncio.to_thread(call, restored, role) == "answer"
            finally:
                prepared_evaluation.discard_prepared_workspace(info)
            return StreamingResponse(iter([b'data: {"type":"final_answer","content":"answer"}\n\n']),
                                     headers={"run_id": "debug-" + payload.run_id})

        with serve(runtime) as runtime_url:
            client = AgentOSClient(runtime_url, _local_http_client)
            compiled = await preparation.create_agent_run_info(
                agent_id=7, minio_files=None, query="hello", history=None,
                tenant_id=actor.tenant_id, user_id=actor.user_id, is_debug=True, override_version_no=0,
                allow_memory_search=False, model_parameter_preferences={"11": preferences},
            )
            payload = PreparedEphemeralRun(**compiled.model_dump(exclude={"conversation_id"}), run_id="f"*32, debug=True)
            response = await client.run_ephemeral(payload, actor.user_id, actor.tenant_id)
            assert response.status_code == 200, b"".join([part async for part in response.body_iterator])
            assert b"answer" in b"".join([part async for part in response.body_iterator])
    assert len(snapshots) == 1 and len(requests) == 4
    assert requests[0] == requests[1] and requests[2] == requests[3]
    assert requests[1]["temperature"] == (0.3 if sampling else 0.8)
    assert requests[3]["temperature"] == 0.8
    assert requests[1]["reasoning_effort"] == "high" and requests[3]["reasoning_effort"] == "low"


@pytest.mark.stage("D3")
@pytest.mark.case_id("AOS-TRANSPORT-D3-001")
@pytest.mark.parametrize("disconnect", [False, True])
@pytest.mark.parametrize("source_record", [False, True])
@pytest.mark.asyncio
async def test_background_without_automation_record_over_signed_agentos(monkeypatch, disconnect, source_record):
    from contracts.errors.exceptions import AgentBackgroundError
    from web.server.app_factory import create_app
    from agentos.protocol import BODY_KEY, PRINCIPAL_KEY
    from infrastructure.rdb.agent_admission import AdmissionClaim, AdmissionRequestConflict
    from management.services.agent.background import dispatch as background
    from management.services.agent.background import standard as compatible
    from management.services.agent.prepared import projection as prepared_projection
    from management.services.agent.runtime import client as runtime_client
    from runtime.agentos.prepared import run as prepared_run

    actor = ServicePrincipal("compat-user", "compat-tenant")
    reference = AgentRunReference(conversation_id=42, run_id="7" * 32)
    monkeypatch.setattr(environment, "JWT_SECRET", "synthetic-compat-background-key")
    snapshot = PreparedAgentRun.model_validate({
        **reference.model_dump(), "mode": "nexent", "input": {"query": "hello"},
        "resource": {"agent_id": 7, "version_no": 2, "name": "agent", "description": "fixture",
                     "prompt_templates": {"system_prompt": "Answer"}, "tools": []},
        "models": {"llm": {"model_id": 11, "alias": "llm", "revision": "fixture"}},
    })
    staged = SimpleNamespace(reference=reference, user_id=actor.user_id, tenant_id=actor.tenant_id,
                             message_index=9, assistant_message_id=None, memory_agent_id=None)
    confirmed = SimpleNamespace(**{**vars(staged), "assistant_message_id": 61})
    state, calls, receipts = {}, [], {}
    reading, stopped = threading.Event(), threading.Event()

    async def inline(_task, function, *args, **kwargs):
        kwargs.pop("lane", None)
        kwargs.pop("owner", None)
        return function(*args, **kwargs)

    def owned(conversation, *, user_id, tenant_id):
        return (conversation, user_id, tenant_id) == (42, actor.user_id, actor.tenant_id)

    def claim(scope, fingerprint, user, tenant, *, requested_run_id):
        assert (user, tenant, requested_run_id) == (actor.user_id, actor.tenant_id, reference.run_id)
        if state:
            if fingerprint != state["fingerprint"]:
                raise AdmissionRequestConflict
            return AdmissionClaim(reference.run_id, "admitted", 42, True, False)
        state.update(fingerprint=fingerprint)
        return AdmissionClaim(reference.run_id, "pending", None, False, True)

    def stage(scope, ref, user, tenant, index, turn, **options):
        assert (ref, user, tenant, index) == (reference, actor.user_id, actor.tenant_id, 8)
        assert options == {"omitted_user": True, "background_run": True}
        assert turn["query"] == "hello" and turn["automation"] is None
        calls.append("stage")
        return staged

    def confirm(turn):
        assert turn is staged and calls == ["stage", "start"]
        calls.append("confirm")
        return confirmed

    async def compile_run(request, ref, user, tenant, **options):
        assert request.model_id == 11 and request.enable_automation_tool is False
        assert options["preserve_shared_reasoning"] is True
        assert (ref, user, tenant) == (reference, actor.user_id, actor.tenant_id)
        return snapshot

    async def start(payload, principal):
        assert payload == snapshot and principal == actor and calls == ["stage"]
        calls.append("start")
        return reference

    def persist(**fields):
        assert fields["assistant_message_id"] == 61 and fields["message_source"] == "AUTOMATION"
        assert fields["message_index"] == 9 and fields["message_content"] == "answer"
        receipts[reference.run_id] = (61, "completed")
        calls.append("project")
        return 61

    def forbidden(*_args, **_kwargs):
        raise AssertionError("old SDK execution or schedule finalization")

    for module in (background, compatible):
        monkeypatch.setattr(module, "_io", inline)
    monkeypatch.setattr(background, "conversation_belongs_to", owned)
    record = {"run_id": 5, "runtime_run_id": reference.run_id, "conversation_id": 42, "status": "RUNNING",
              "generated_prompt": None, "user_message_id": None} if source_record else None
    monkeypatch.setattr(automation_repository, "get_run_by_runtime_id", lambda *_args, **_kw: record.copy() if record else None)
    def unproven_source(*_args):
        raise turn_store.PreparedTurnConflict

    monkeypatch.setattr(background.turns, "read_saved_user_turn_head", unproven_source)
    monkeypatch.setattr(automation_execution, "update_run", forbidden)
    monkeypatch.setattr(automation_execution, "update_task", forbidden)
    monkeypatch.setattr(compatible, "get_conversation", lambda *_args, **_kw: {})
    monkeypatch.setattr(compatible, "get_current_run_user_message_id", lambda *_args: None)
    monkeypatch.setattr(compatible, "prepare_conversation_snapshot", compile_run)
    monkeypatch.setattr(compatible, "claim_conversation_run", claim)
    monkeypatch.setattr(turn_store, "stage_turn", stage)
    monkeypatch.setattr(turn_store, "confirm_turn", confirm)
    monkeypatch.setattr(turn_store, "read_background_turn", lambda *_args: confirmed)
    monkeypatch.setattr(turn_store, "close_turn", lambda *_args: calls.append("close"))
    monkeypatch.setattr(compatible, "get_prepared_projection_receipt", lambda **_kw: receipts.get(reference.run_id))
    monkeypatch.setattr(prepared_projection, "run_blocking", inline)
    monkeypatch.setattr(prepared_projection, "persist_prepared_assistant_projection", persist)
    monkeypatch.setattr("infrastructure.rdb.conversation_state.conversation_belongs_to", owned)
    monkeypatch.setattr(prepared_run, "start_prepared_run", start)
    runtime = create_app(enable_monitoring=False)
    runtime.add_middleware(AgentOSMiddleware)
    runtime.include_router(prepared_run.create_prepared_run_router())

    @runtime.post(AgentOperation.RESUME.value)
    async def resume(request: Request):
        assert request.scope[PRINCIPAL_KEY] == actor
        call = AgentResume.model_validate_json(request.scope[BODY_KEY])
        assert call == AgentResume(**reference.model_dump())

        async def frames():
            reading.set()
            yield f'id: {reference.run_id}:1\nevent: agentos_observer\ndata: {{"type":"final_answer","content":"answer"}}\n\n'
            if disconnect:
                await asyncio.Future()
            yield f'id: {reference.run_id}:2\nevent: agentos_terminal\ndata: {{"status":"completed"}}\n\n'

        return StreamingResponse(frames())

    @runtime.post(AgentOperation.STOP.value)
    async def stop(request: Request):
        assert request.scope[PRINCIPAL_KEY] == actor
        assert AgentStop.model_validate_json(request.scope[BODY_KEY]) == AgentStop(**reference.model_dump(), prevent_start=True)
        stopped.set()
        return {**reference.model_dump(), "status": "stopped", "latest_event_id": None, "cancellation_requested": True}

    with serve(runtime) as runtime_url:
        factory = _local_http_client
        client = AgentOSClient(runtime_url, factory)
        monkeypatch.setattr(runtime_client, "_agentos_client", lambda: client)
        payload = BackgroundRun(run_id=reference.run_id, request={
            "query": "hello", "agent_id": 7, "conversation_id": 42, "model_id": 11,
            "history": [{"role": "user", "content": "earlier"} for _ in range(4)],
        })
        if disconnect:
            task = asyncio.create_task(background.dispatch_background(payload, actor))
            try:
                assert await asyncio.to_thread(reading.wait, 5)
            finally:
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            assert await asyncio.to_thread(stopped.wait, 5)
            assert calls == ["stage", "start", "confirm"]
        else:
            result = await background.dispatch_background(payload, actor)
            retry = await background.dispatch_background(payload, actor)
            assert result.assistant_message_id == retry.assistant_message_id == 61 and retry.chunks == 0
            changed = payload.model_copy(update={"request": {**payload.request, "query": "changed"}})
            with pytest.raises(AgentBackgroundError) as conflict:
                await background.dispatch_background(changed, actor)
            assert conflict.value.status_code == 409
            assert calls.count("start") == calls.count("project") == 1
        with pytest.raises(AgentBackgroundError) as foreign:
            await background.dispatch_background(payload, ServicePrincipal(actor.user_id, "foreign"))
        assert foreign.value.status_code == 404
    if record is not None:
        assert record["status"] == "RUNNING" and record["user_message_id"] is None and record["generated_prompt"] is None


@pytest.mark.stage("D3")
@pytest.mark.case_id("AOS-TRANSPORT-D3-001")
@pytest.mark.parametrize("phase", ["headers", "body", "open_deadline", "admitted_stream"])
@pytest.mark.asyncio
async def test_agentos_validation_transport_timeouts(monkeypatch, phase):
    from agentos.errors import RuntimeServiceTimeoutError

    monkeypatch.setattr(environment, "JWT_SECRET", "synthetic-timeout-key")
    monkeypatch.setattr(sys.modules[__name__], "_LOCAL_HTTP_TIMEOUT", httpx.Timeout(0.1))
    if phase in {"open_deadline", "admitted_stream"}:
        monkeypatch.setattr(environment, "AGENTOS_STREAM_OPEN_TIMEOUT_SECONDS", 0.1)
        monkeypatch.setattr(sys.modules[__name__], "_LOCAL_HTTP_TIMEOUT", httpx.Timeout(1.0, read=None))
    app = FastAPI()
    clients = []

    @app.post("/api" + AgentOperation.RESUME.value)
    async def stalled():
        if phase in {"headers", "open_deadline"}:
            await asyncio.sleep(0.5)
            return Response(content="late")
        async def stream():
            yield b"data: first\n\n"
            await asyncio.sleep(0.5)
            yield b"data: late\n\n"
        return StreamingResponse(stream())

    def create(**kwargs):
        client = _local_http_client(**kwargs)
        clients.append(client)
        return client

    with serve(app) as url:
        client = AgentOSClient(url, create)
        if phase in {"headers", "open_deadline"}:
            with pytest.raises(RuntimeServiceTimeoutError):
                await asyncio.wait_for(client.resume(AgentResume(conversation_id=42, run_id="a"*32), "user-a", "tenant-a"), 1)
        elif phase == "admitted_stream":
            response = await asyncio.wait_for(client.resume(AgentResume(conversation_id=42, run_id="a"*32), "user-a", "tenant-a"), 1)
            chunks = [chunk async for chunk in response.body_iterator]
            assert b"".join(chunks) == b"data: first\n\ndata: late\n\n"
        else:
            response = await asyncio.wait_for(client.resume(AgentResume(conversation_id=42, run_id="a"*32), "user-a", "tenant-a"), 1)
            with pytest.raises(httpx.ReadTimeout):
                async for _chunk in response.body_iterator:
                    pass
        assert len(clients) == 1 and clients[0].is_closed


@pytest.mark.stage("D3")
@pytest.mark.case_id("AOS-TRANSPORT-D3-001")
def test_independent_package_calls_both_hosts(tmp_path, monkeypatch):
    """Run a client with only the distribution sources and installed third-party dependencies."""
    import shutil
    import subprocess
    from pathlib import Path

    import agentos
    from management.api.system.agentos_request import read_agentos_callback
    from agentos.protocol import BODY_KEY, PRINCIPAL_KEY, CreatorRunStop, ManagementOperation

    secret = "standalone-synthetic-only-agentos-test-key"
    monkeypatch.setattr(environment, "JWT_SECRET", secret)
    runtime = FastAPI()
    runtime.add_middleware(AgentOSMiddleware)
    management = FastAPI()
    calls = []

    @runtime.post("/api" + AgentOperation.ACTIVE.value)
    async def active(request: Request):
        actor = request.scope[PRINCIPAL_KEY]
        data = CompatibilityStop.model_validate_json(request.scope[BODY_KEY])
        calls.append(("active", actor, data.conversation_id))
        return {"run_id": "a" * 32}

    @management.post("/api" + ManagementOperation.CREATOR_RUN_STOP.value)
    async def stop(request: Request):
        data, actor = await read_agentos_callback(request, ManagementOperation.CREATOR_RUN_STOP, CreatorRunStop)
        calls.append(("stop", actor, data.conversation_id))
        return {"cancellation_requested": True}

    shutil.copytree(Path(agentos.__file__).parent, tmp_path / "agentos",
                    ignore=shutil.ignore_patterns("__pycache__", "build", "*.egg-info"))
    program = """
import asyncio
import sys
sys.path.insert(0, sys.argv[1])
import httpx
from agentos.client import AgentOSClient
from agentos.protocol import CreatorRunStop

async def exercise():
    def local(**kwargs):
        return httpx.AsyncClient(trust_env=False, **kwargs)
    runtime = AgentOSClient(sys.argv[2], local, secret=sys.argv[4])
    management = AgentOSClient(sys.argv[3], local, secret=sys.argv[4])
    assert await runtime.find_active_run(42, "user", "tenant") == "a" * 32
    result = await management.stop_creator_run(CreatorRunStop(conversation_id=42), "user", "tenant")
    assert result.cancellation_requested is True
    assert not {"runtime", "management", "contracts", "gateway", "nexent", "infrastructure"} & sys.modules.keys()

asyncio.run(exercise())
"""
    with serve(runtime) as runtime_url, serve(management) as management_url:
        subprocess.run([sys.executable, "-I", "-c", program, str(tmp_path), runtime_url, management_url, secret],
                       cwd=tmp_path, check=True, timeout=30)
    principal = ServicePrincipal("user", "tenant")
    assert calls == [("active", principal, 42), ("stop", principal, 42)]


@pytest.mark.stage("D3")
@pytest.mark.case_id("AOS-TRANSPORT-D3-001")
@pytest.mark.asyncio
async def test_durable_creator_stop_crosses_the_owner_boundary(monkeypatch):
    from unittest.mock import AsyncMock
    from management.api.agent.creator import stop_callback as creator_stop_callback
    from management.services.conversation.creator import runtime as creator_runtime
    from runtime.api.agent import stop as agent_stop

    actor = ServicePrincipal("operator", "tenant")
    generation = "a" * 32
    monkeypatch.setattr(environment, "NEXENT_RECOVERY_MODE", "fixed_replicas")
    monkeypatch.setattr(environment, "JWT_SECRET", "synthetic-management-creator-test-secret")
    management = FastAPI(root_path="/api")
    management.include_router(creator_stop_callback.router)
    sender = AsyncMock(side_effect=[True, ("management", generation)] * 2)
    receiver = AsyncMock(side_effect=[True, ("management", generation), True, ("runtime", "b" * 32)])
    monkeypatch.setattr(agent_stop, "run_blocking", sender)
    monkeypatch.setattr(creator_runtime, "run_blocking", receiver)
    stop = AsyncMock(return_value=True)
    monkeypatch.setattr(creator_runtime, "stop_creator", stop)
    with serve(management) as url:
        monkeypatch.setattr(environment, "MANAGEMENT_AGENTOS_URL", url)
        assert await agent_stop._stop_legacy_creator(42, None, actor) is True
        assert await agent_stop._stop_legacy_creator(42, generation, actor) is False
    stop.assert_awaited_once_with(42, "operator", generation)
    assert sender.await_count == receiver.await_count == 4


@pytest.mark.stage("D3")
@pytest.mark.case_id("AOS-TRANSPORT-D3-001")
@pytest.mark.asyncio
async def test_draft_and_prompt_use_signed_owner_commands(monkeypatch):
    from unittest.mock import AsyncMock, Mock

    from agentos.protocol import NL2AgentToolCall
    from agentos.errors import RuntimeUpstreamError
    from permission.authorization.nl2agent_tool_scope import NL2AgentToolScope
    from infrastructure.redis.nl2agent_state import ResourceScope, ResourceStateError
    from management.api.agent.creator import tools_callback as nl2agent_callback
    from management.services.agent.creator import draft_commands
    from runtime.agentos.nl2agent.draft_tools import execute_draft_tool
    from runtime.agentos.nl2agent.prompt import apply_creator_prompt_action

    actor = ServicePrincipal("owner", "tenant")
    run_id = "d" * 32
    grant = NL2AgentToolScope(7, "owner", "tenant", False, run_id, "42")
    scope = ResourceScope("tenant", "owner", 7, "42", run_id)
    monkeypatch.setattr(environment, "JWT_SECRET", "synthetic-management-draft-test-secret")
    management = FastAPI(root_path="/api")
    management.include_router(nl2agent_callback.router)

    async def inline(_name, fn, *args):
        return fn(*args)

    load = Mock(side_effect=[grant, None])
    save = Mock(return_value={"status": "success", "agent_id": 7, "created": False, "updated_fields": ["description"]})
    result = {"card": {}, "saved": True, "resume": False}
    confirm = AsyncMock(side_effect=[result, ResourceStateError("stale_prompt")])
    monkeypatch.setattr(draft_commands, "_draft_io", inline)
    monkeypatch.setattr(draft_commands, "load_nl2agent_tool_grant", load)
    monkeypatch.setattr(draft_commands, "save_creator_draft_fields", save)
    monkeypatch.setattr(nl2agent_callback, "apply_owned_prompt", confirm)
    call = NL2AgentToolCall(
        run_id=run_id, agent_id=7, tool="save_agent_draft_fields", arguments={"fields": {"description": "Example"}},
    )
    with serve(management) as url:
        monkeypatch.setattr(environment, "MANAGEMENT_AGENTOS_URL", url)
        assert (await execute_draft_tool(call, actor))["agentos_tool_result"]
        with pytest.raises(RuntimeUpstreamError) as revoked:
            await execute_draft_tool(call, actor)
        assert revoked.value.status_code == 404
        assert await apply_creator_prompt_action(scope, "approve", {}) == result
        with pytest.raises(ResourceStateError) as stale:
            await apply_creator_prompt_action(scope, "approve", {})
        assert stale.value.code == "stale_prompt"
    assert load.call_args.args[1] == actor
    save.assert_called_once()
    assert save.call_args.args[2:] == ("tenant", "owner")
    confirm.assert_awaited_with(scope, "approve", {}, resume_confirmation=False)
