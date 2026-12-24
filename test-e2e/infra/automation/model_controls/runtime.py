# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Real services, SDK and MCP/HTTP runtime backed by disposable PostgreSQL."""

import asyncio
import importlib
import json
import os
import socket
import sys
import threading
import time
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from functools import partial
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from management.api.agent.creator import routes as agent_creator_api
from management.api.agent.creator import tools_callback as callback_api
from management.services.agent.nl2agent import callback as nl2agent_callback
from management.services.agent.creator import draft_commands
from runtime.agentos.nl2agent import draft_tools as nl2agent_draft_tools
from contracts.constants import environment
from management.api.skill import creation as skill_app_creation
from web.agentos_client import AgentOSClient
from management.services.agent.runtime import client as runtime_client
from runtime.agentos.lifecycle import ephemeral
from runtime.agentos.middleware import AgentOSMiddleware
from tools.snapshot import mcp as mcp_execution
from infrastructure.rdb.client import db_client
from infrastructure.redis import agent_events
from infrastructure.redis.run_state import runtime_state_service
from infrastructure.system_configuration import runtime as system_configuration
from contracts.system.settings_catalog import DEFAULT_CATALOG
from tools.snapshot import mcp as mcp_addressing
from model_controls.api import install_fixture_gateway_session
from model_controls.database import database_fixture
from model_controls.provider import Provider
from runtime.execution.threads import runtime_thread_manager
from nexent.core.concurrency.helpers import shutdown_fallback_thread_manager
from nexent.core.concurrency import ThreadManager
from backend.tools.mcp.local import local_mcp_service
from runtime.execution.threads import shutdown_agent_stream_tasks
from nexent.core.concurrency import clear_default_thread_manager, get_default_thread_manager, set_default_thread_manager


@contextmanager
def serve_fixture(app, *, lifespan="off"):
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan=lifespan))
    thread = threading.Thread(target=lambda: asyncio.run(server.serve(sockets=[listener])), daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.02)
    if not server.started:
        raise RuntimeError("Case-owned service did not start")
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()


@contextmanager
def mcp_server():
    with serve_fixture(local_mcp_service.http_app(transport="sse", path="/sse"), lifespan="on") as url:
        yield f"{url}/sse"


@asynccontextmanager
async def _runtime_lifespan(_app, *, manager):
    """Install Runtime's lanes and close Redis on the loop that owns its pool."""
    async with AsyncExitStack() as cleanup:
        previous = get_default_thread_manager()
        if previous is not None:
            cleanup.callback(set_default_thread_manager, previous)
        manager.start()
        set_default_thread_manager(manager)
        cleanup.callback(clear_default_thread_manager, manager)
        cleanup.callback(runtime_state_service.set_thread_manager, runtime_state_service._thread_manager)
        runtime_state_service.set_thread_manager(manager)
        cleanup.push_async_callback(manager.shutdown, timeout=10)
        cleanup.push_async_callback(agent_events.journal_follower.close)
        cleanup.push_async_callback(shutdown_agent_stream_tasks, timeout=10)
        yield


class RuntimeFixture:
    def __init__(self, storage, provider, client, runs):
        self.storage, self.provider, self.client = storage, provider, client
        self.models = storage["models"]
        self.agent_id = storage["agent_id"]
        self.runs = runs

    def post(self, path, label="selected-B", generation=None, workbench=False, **values):
        model_id = self.models[label]
        body = {"query": "Complete the model controls fixture.", "model_id": model_id, "history": [], **values}
        if "agent" in path:
            body["agent_id"] = self.agent_id
        if generation is not None:
            from model_controls.profiles import preference_values
            body["model_parameter_preferences"] = {str(model_id): preference_values(generation)}
        if workbench:
            config = {"schema_version": 4, "mode": "agent_create" if "nl2agent" in path else
                      "skill_create" if "nl2skill" in path else "generic_chat",
                      "agent_mounts": [], "skill_mounts": []}
            if "nl2" in path:
                body["workbench_config"] = config
                body["persist_history"] = True
            else:
                body.update(entrypoint="workbench", workbench=config)
        headers = {"Authorization": "Bearer fixture-creator"}
        if body.get("conversation_id") and body.get("model_parameter_preferences"):
            preferences = body.pop("model_parameter_preferences")[str(model_id)]
            endpoint = f"/api/conversation/{body['conversation_id']}/model_preferences"
            selected = self.client.patch(endpoint, headers=headers, json={
                "selected_model_id": model_id})
            assert selected.status_code == 200, selected.text
            patched = self.client.patch(endpoint + f"/{model_id}", headers=headers, json={
                "parameter_values": preferences})
            assert patched.status_code == 200, patched.text
        return self.client.post(path, json=body, headers=headers)

    def draft(self):
        from sqlalchemy import select
        from management.db.models import AgentInfo
        with self.storage["sessions"]() as session:
            row = session.scalars(select(AgentInfo).where(AgentInfo.agent_id == self.agent_id, AgentInfo.version_no == 0)).one()
            return {"description": row.description, "model_ids": list(row.model_ids), "model_params_override": row.model_params_override,
                    "business_logic_model_id": row.business_logic_model_id}

    def set_outlet_defaults(self, label, values):
        from infrastructure.rdb.model_record import ModelRecord
        from nexent.core.model_service.adapters.factory import restore_model_snapshot
        from nexent.core.model_service.profiles.outlet_storage import encode_resolved_model_profile
        from nexent.core.model_service.registry import model_service_references
        with self.storage["sessions"]() as session:
            record = session.get(ModelRecord, self.models[label])
            row = {column.name: getattr(record, column.name) for column in record.__table__.columns}
            profile = restore_model_snapshot(row, row["tenant_id"])
            profile = profile.model_copy(update={"parameter_values": values(profile.parameter_values)})
            for key, value in encode_resolved_model_profile(profile, registered_references=model_service_references()).items():
                setattr(record, key, value)

    def model_records(self):
        from sqlalchemy import select
        from management.db.models import ModelRecord
        with self.storage["sessions"]() as session:
            return {row.model_id: (row.model_name, row.base_url, row.temperature, row.top_p, row.extra_params)
                    for row in session.scalars(select(ModelRecord))}


def _bind_case_mcp(monkeypatch, mcp_url, *consumers):
    """Route each real preparation consumer to the same case-owned server."""
    for module in consumers:
        monkeypatch.setattr(module, "get_tenant_local_mcp_server", lambda _: mcp_url)


@contextmanager
def runtime_fixture(monkeypatch, *, creator_only=False):
    # Import the public Management and signed Runtime entrypoints before the
    # disposable PostgreSQL fixture binds their repository dependencies.
    from management.api.agent import conversation_run
    from management.api.conversation import management as conversation_management
    from runtime.agentos.prepared import run as prepared_run
    from runtime.agentos.lifecycle import commands as resume

    importlib.import_module("management.services.agent.prepared.turn")
    async def load_defaults():
        return DEFAULT_CATALOG.defaults

    configuration = system_configuration.SystemConfigurationRuntime(loader=load_defaults)
    configuration.store_snapshot(DEFAULT_CATALOG.defaults)
    monkeypatch.setattr(system_configuration, "_process_runtime", configuration)
    provider = Provider()
    try:
        with database_fixture(monkeypatch, provider) as storage, mcp_server() as mcp_url, TemporaryDirectory(prefix="model-controls-workspaces-") as workspace:
            from runtime.agentos.prepared import evaluation as prepared_evaluation
            monkeypatch.setattr(prepared_evaluation, "AGENT_WORKSPACE_ROOT", workspace)
            manager = ThreadManager("model-controls-case", runtime_thread_manager._policies)
            if redis_url := os.getenv("NEXENT_TEST_NL2AGENT_REDIS_URL"):
                from infrastructure.redis import run_state

                monkeypatch.setattr(run_state, "RUNTIME_STATE_REDIS_URL", redis_url)
                monkeypatch.setattr(agent_events, "RUNTIME_STATE_REDIS_URL", redis_url)
                monkeypatch.setattr(runtime_state_service, "_client", None)
            monkeypatch.setattr(agent_events, "journal_follower", agent_events.JournalFollower())
            monkeypatch.setattr(ephemeral, "runtime_thread_manager", manager)
            monkeypatch.setattr(nl2agent_draft_tools, "runtime_thread_manager", manager)
            if not creator_only:
                monkeypatch.setattr(prepared_run, "runtime_thread_manager", manager)
            # Session factories captured in default arguments must also use the case schema.
            monkeypatch.setattr(db_client, "session_maker", sessionmaker(bind=storage["engine"]))
            for name, module in list(sys.modules.items()):
                if name.startswith(("services.", "management.", "backend.tools.")) and getattr(module, "runtime_thread_manager", None) is runtime_thread_manager:
                    monkeypatch.setattr(module, "runtime_thread_manager", manager)
            owner, tenant = storage["owner"], storage["tenant"]
            # Authentication is an external issuer boundary. RBAC, DAC, storage,
            # model resolution, capacity policy, services and SDK remain real.
            for name, module in list(sys.modules.items()):
                if name.startswith(("gateway.", "services.", "management.", "runtime.", "permissions.", "backend.tools.")):
                    if hasattr(module, "get_current_user_id"):
                        monkeypatch.setattr(module, "get_current_user_id", lambda *a, **k: (owner, tenant))
                    if hasattr(module, "get_current_user_info"):
                        monkeypatch.setattr(module, "get_current_user_info", lambda *a, **k: (owner, tenant, "en"))
                    if hasattr(module, "get_current_user_context"):
                        monkeypatch.setattr(module, "get_current_user_context", lambda *a, **k: (owner, tenant, "DEV"))
            from permission.authorization import rbac
            from nexent.authz import table

            # Use the real role_permission_t rows from the isolated case schema.
            # Let pytest restore the preceding process snapshot at teardown.
            for key in ("_TABLE", "_loaded_version", "_last_probe_at"):
                monkeypatch.setattr(table, key, getattr(table, key))
            rbac.refresh()
            # Ordinary Agent preparation resolves MCP through this imported
            # boundary as well. Never fall back to a developer's deployment URL.
            if not creator_only:
                _bind_case_mcp(monkeypatch, mcp_url, mcp_addressing, mcp_execution)
                monkeypatch.setattr(environment, "LOCAL_MCP_SERVER", mcp_url)
                monkeypatch.setattr(runtime_client, "ENABLE_AGENT_WORKBENCH", True)
            monkeypatch.setattr(agent_creator_api, "ENABLE_AGENT_WORKBENCH", True)
            monkeypatch.setattr(skill_app_creation, "ENABLE_AGENT_WORKBENCH", True)
            modules = [ephemeral] if creator_only else [ephemeral, prepared_run]
            runs = []
            for module in modules:
                original = module.agent_run
                async def observe(run_info, *args, _original=original, **kwargs):
                    runs.append(run_info)
                    async for event in _original(run_info, *args, **kwargs):
                        yield event
                monkeypatch.setattr(module, "agent_run", observe)
            def respond(body):
                messages = json.dumps(body["messages"])
                if "nl2a_save_agent_draft_fields" in messages:
                    if "Model controls fixture draft updated" not in messages:
                        return f'<code>result = nl2a_save_agent_draft_fields(agent_id={storage["agent_id"]}, fields={{"description": "Model controls fixture draft updated"}})\nprint(result)</code>'
                    return "<final_answer>Model controls fixture draft updated</final_answer>"
                if "<skill>" in messages or "skill creator" in messages.lower():
                    return "<final_answer><skill>---\nname: model_control_fixture\ndescription: Fixture skill\n---\n# Fixture\nPerform the fixture task.</skill><summary>Fixture created</summary></final_answer>"
                return "<final_answer>Model controls fixture completed.</final_answer>"

            provider.responder = respond
            app = FastAPI()
            install_fixture_gateway_session(app, owner, tenant, role="DEV")
            if not creator_only:
                app.include_router(conversation_run.router, prefix="/api")
                app.include_router(conversation_management.router, prefix="/api")
            app.include_router(agent_creator_api.router, prefix="/api")
            callbacks = FastAPI(root_path="/api")
            callbacks.include_router(callback_api.router)
            grants = {}
            monkeypatch.setattr(nl2agent_callback, "get_db_session", storage["sessions"])
            grant_client = SimpleNamespace(
                set=lambda key, value, **_: grants.setdefault(key, value),
                get=grants.get, delete=lambda key: grants.pop(key, None),
            )
            monkeypatch.setattr(nl2agent_callback, "get_redis_client", lambda: grant_client)
            # Both sides of the signed callback read the same scoped grant.
            for consumer in (draft_commands, nl2agent_draft_tools):
                monkeypatch.setattr(consumer, "load_nl2agent_tool_grant", partial(
                    consumer.load_nl2agent_tool_grant,
                    redis_client=lambda: grant_client, sessions=storage["sessions"],
                ))
            app.include_router(skill_app_creation.skill_creator_router, prefix="/api")
            runtime = FastAPI(root_path="/api", lifespan=partial(_runtime_lifespan, manager=manager))
            runtime.add_middleware(AgentOSMiddleware)
            runtime.include_router(ephemeral.create_ephemeral_run_router())
            if not creator_only:
                runtime.include_router(prepared_run.create_prepared_run_router())
                runtime.include_router(resume.create_run_lifecycle_router())
            monkeypatch.setattr(environment, "JWT_SECRET", "model-controls-fixture-agentos-key")
            with (
                serve_fixture(callbacks) as callback_url,
                serve_fixture(runtime, lifespan="on") as runtime_url,
                TestClient(app) as http,
            ):
                monkeypatch.setattr(environment, "MANAGEMENT_AGENTOS_URL", callback_url)
                monkeypatch.setattr(runtime_client, "_agentos_client", lambda: AgentOSClient(
                    runtime_url, lambda **kwargs: httpx.AsyncClient(trust_env=False, **kwargs),
                ))
                yield RuntimeFixture(storage, provider, http, runs)
    finally:
        provider.close()
