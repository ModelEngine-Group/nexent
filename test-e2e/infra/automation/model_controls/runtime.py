# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Real services, SDK and MCP/HTTP runtime backed by disposable PostgreSQL."""

import asyncio
import json
import socket
import sys
import threading
import time
from contextlib import contextmanager
from functools import partial
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from management.api.agent import creator as agent_creator_api, nl2agent_callback as callback_api
from management.services.agent import nl2agent_callback
from runtime.agentos import nl2agent_draft_tools, prepared_agent_creator
from contracts.constants import environment
from management.api.skill import creation as skill_app_creation
from management.clients.agentos import AgentOSClient
from management.services.agent import runtime_client
from runtime.agentos import ephemeral
from runtime.agentos.middleware import AgentOSMiddleware
from management.services.agent.preparation import run as agent_preparation
from model_controls.api import install_fixture_gateway_session
from model_controls.database import database_fixture
from model_controls.provider import Provider
from runtime.thread_management import runtime_thread_manager
from nexent.core.concurrency.helpers import shutdown_fallback_thread_manager
from nexent.core.concurrency import ThreadManager
from tool_collection.mcp.local_mcp_service import local_mcp_service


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
        from management.db.model.models import ModelRecord
        from management.services.model.adapter import restore_model_snapshot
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
    agent_app_execution = None
    if not creator_only:
        from runtime.api.agent import execution as agent_app_execution
    from infrastructure.system_configuration import runtime as configuration

    config = configuration.SystemConfigurationRuntime(loader=AsyncMock(return_value={}))
    config.store_snapshot(configuration.DEFAULT_CATALOG.defaults)
    monkeypatch.setattr(configuration, "_process_runtime", config)
    provider = Provider()
    try:
        with database_fixture(monkeypatch, provider) as storage, mcp_server() as mcp_url, TemporaryDirectory(prefix="model-controls-workspaces-") as workspace:
            from runtime.agentos import prepared_evaluation
            monkeypatch.setattr(prepared_evaluation, "AGENT_WORKSPACE_ROOT", workspace)
            manager = ThreadManager("model-controls-case", runtime_thread_manager._policies)
            manager.start()
            if agent_app_execution is not None:
                monkeypatch.setattr(agent_app_execution, "runtime_thread_manager", manager)
            monkeypatch.setattr(ephemeral, "runtime_thread_manager", manager)
            monkeypatch.setattr(nl2agent_draft_tools, "runtime_thread_manager", manager)
            for name, module in list(sys.modules.items()):
                if name.startswith(("services.", "management.", "tool_collection.")) and getattr(module, "runtime_thread_manager", None) is runtime_thread_manager:
                    monkeypatch.setattr(module, "runtime_thread_manager", manager)
            owner, tenant = storage["owner"], storage["tenant"]
            # Authentication is an external issuer boundary. RBAC, DAC, storage,
            # model resolution, capacity policy, services and SDK remain real.
            for name, module in list(sys.modules.items()):
                if name.startswith(("gateway.", "services.", "management.", "runtime.", "permissions.", "tool_collection.")):
                    if hasattr(module, "get_current_user_id"):
                        monkeypatch.setattr(module, "get_current_user_id", lambda *a, **k: (owner, tenant))
                    if hasattr(module, "get_current_user_info"):
                        monkeypatch.setattr(module, "get_current_user_info", lambda *a, **k: (owner, tenant, "en"))
                    if hasattr(module, "get_current_user_context"):
                        monkeypatch.setattr(module, "get_current_user_context", lambda *a, **k: (owner, tenant, "DEV"))
            from permissions import rbac
            old_permissions, old_initialized = rbac._ROLE_PERMISSIONS.copy(), rbac._INITIALIZED
            rbac.init_rbac()
            # Ordinary Agent preparation resolves MCP through this imported
            # boundary as well. Never fall back to a developer's deployment URL.
            if not creator_only:
                _bind_case_mcp(monkeypatch, mcp_url, agent_preparation)
            monkeypatch.setattr(agent_creator_api, "ENABLE_AGENT_WORKBENCH", True)
            monkeypatch.setattr(skill_app_creation, "ENABLE_AGENT_WORKBENCH", True)
            modules = [ephemeral]
            if not creator_only:
                from management.services.agent import execution as ordinary
                modules.append(ordinary)
            runs = []
            for module in modules:
                original = module.agent_run
                async def observe(run_info, *args, _original=original, **kwargs):
                    runs.append(run_info)
                    async for event in _original(run_info, *args, **kwargs):
                        yield event
                monkeypatch.setattr(module, "agent_run", observe)
            if agent_app_execution is not None:
                original_run = agent_app_execution.run_agent_stream
                async def traced_run(*args, **kwargs):
                    try:
                        return await original_run(*args, **kwargs)
                    except Exception:
                        import traceback
                        traceback.print_exc()
                        raise
                monkeypatch.setattr(agent_app_execution, "run_agent_stream", traced_run)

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
            install_fixture_gateway_session(app, owner, tenant)
            if agent_app_execution is not None:
                app.include_router(agent_app_execution.agent_runtime_router, prefix="/api")
            app.include_router(agent_creator_api.router, prefix="/api")
            app.include_router(callback_api.router, prefix="/api")
            grants = {}
            monkeypatch.setattr(nl2agent_callback, "get_db_session", storage["sessions"])
            grant_client = SimpleNamespace(
                set=lambda key, value, **_: grants.setdefault(key, value),
                get=grants.get, delete=lambda key: grants.pop(key, None),
            )
            monkeypatch.setattr(nl2agent_callback, "get_redis_client", lambda: grant_client)
            monkeypatch.setattr(nl2agent_draft_tools, "load_nl2agent_tool_grant", partial(
                nl2agent_draft_tools.load_nl2agent_tool_grant,
                redis_client=lambda: grant_client, sessions=storage["sessions"],
            ))
            app.include_router(skill_app_creation.skill_creator_router, prefix="/api")
            runtime = FastAPI(root_path="/api")
            runtime.add_middleware(AgentOSMiddleware)
            runtime.include_router(ephemeral.create_ephemeral_run_router())
            monkeypatch.setattr(environment, "JWT_SECRET", "model-controls-fixture-agentos-key")
            with serve_fixture(runtime) as runtime_url, serve_fixture(app) as management_url, TestClient(app) as http:
                monkeypatch.setattr(prepared_agent_creator, "MANAGEMENT_AGENTOS_URL", management_url)
                monkeypatch.setattr(runtime_client, "_agentos_client", lambda: AgentOSClient(
                    runtime_url, lambda **kwargs: httpx.AsyncClient(trust_env=False, **kwargs),
                ))
                try:
                    yield RuntimeFixture(storage, provider, http, runs)
                finally:
                    async def shutdown():
                        await manager.shutdown(timeout=10)
                        await shutdown_fallback_thread_manager(timeout=10)
                    asyncio.run(shutdown())
                    rbac._ROLE_PERMISSIONS, rbac._INITIALIZED = old_permissions, old_initialized
    finally:
        provider.close()
