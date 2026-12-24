# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Runtime application lifecycle owns configuration and dependent task shutdown."""

import asyncio
import importlib.util
import sys
import types
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest


BACKEND_DIR = Path(__file__).resolve().parents[3] / "backend"


def _module(name, **attributes):
    module = types.ModuleType(name)
    for key, value in attributes.items():
        setattr(module, key, value)
    return module


class RecordingApp:
    def __init__(self, lifespan):
        self.lifespan = lifespan
        self.state = SimpleNamespace(thread_manager=None)
        self.middleware = []
        self.routers = []
        self.get_routes = []

    def add_middleware(self, middleware):
        self.middleware.append(middleware)

    def include_router(self, router):
        self.routers.append(router)

    def get(self, path, **_kwargs):
        def register(handler):
            self.get_routes.append((path, handler))
            return handler

        return register


class RuntimeThreadManager:
    def __init__(self):
        self.state = "created"
        self.started = False
        self.shutdown = AsyncMock()
        self.tasks = []

    def start(self):
        self.started = True
        self.state = "running"

    async def run(self, lane, spec, function, *args, **kwargs):
        self.tasks.append((lane, spec.task_name))
        return function(*args, **kwargs)

    def snapshot(self):
        return {"service_name": "runtime", "active_count": 0}


@pytest.mark.parametrize("distributed", [False, True])
@pytest.mark.parametrize("recovery_mode", ["startup", "fixed_replicas"])
@pytest.mark.parametrize("core, warmup_fails", [("smolagents", False), ("jiuwen", False), ("jiuwen", True)])
def test_runtime_lifespan_owns_configuration_recovery_and_shutdown(monkeypatch, recovery_mode, distributed,
                                                                   core, warmup_fails):
    monkeypatch.setitem(sys.modules, "runtime.execution.identity",
                        _module("runtime.execution.identity", uses_distributed_runtime=lambda: distributed))
    start_configuration = AsyncMock()
    stop_configuration = AsyncMock()
    monkeypatch.setitem(
        sys.modules,
        "infrastructure.system_configuration.runtime",
        _module(
            "infrastructure.system_configuration.runtime",
            start_system_configuration=start_configuration,
            stop_system_configuration=stop_configuration,
        ),
    )
    from contracts.constants import environment

    monkeypatch.setattr(environment, "RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS", 1)
    monkeypatch.setattr(environment, "NEXENT_RECOVERY_MODE", recovery_mode)

    @asynccontextmanager
    async def knowledge_lifespan(app):
        yield

    monkeypatch.setitem(
        sys.modules, "runtime.knowledge_base.ingestion.dispatch",
        _module("runtime.knowledge_base.ingestion.dispatch", knowledge_lifespan=knowledge_lifespan),
    )
    monkeypatch.setitem(
        sys.modules,
        "contracts.constants.environment",
        _module(
            "contracts.constants.environment", RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS=1,
            NEXENT_RECOVERY_MODE=recovery_mode, NEXENT_AGENT_CORE=core,
        ),
    )
    manager = RuntimeThreadManager()
    start_proxy = MagicMock()
    stop_proxy = AsyncMock()
    monkeypatch.setitem(
        sys.modules, "runtime.sandbox_proxy_lifecycle",
        _module("runtime.sandbox_proxy_lifecycle", start_sandbox_proxy=start_proxy, stop_sandbox_proxy=stop_proxy),
    )
    shutdown_streams = AsyncMock(return_value=[])
    close_prepared_run_stops = AsyncMock()
    monkeypatch.setitem(
        sys.modules,
        "runtime.agentos.stop_monitor",
        _module("runtime.agentos.stop_monitor", prepared_run_stops=SimpleNamespace(close=close_prepared_run_stops)),
    )
    close_journal_follower = AsyncMock()
    monkeypatch.setitem(
        sys.modules,
        "infrastructure.redis.agent_events",
        _module("infrastructure.redis.agent_events", journal_follower=SimpleNamespace(close=close_journal_follower)),
    )
    monkeypatch.setitem(
        sys.modules,
        "runtime.execution.threads",
        _module("runtime.execution.threads", runtime_thread_manager=manager,
                shutdown_agent_stream_tasks=shutdown_streams),
    )

    for name, attribute in (
        ("runtime.agentos.routers.knowledge", "create_knowledge_router"),
        ("runtime.agentos.routers.automation", "create_automation_router"),
        ("runtime.agentos.routers.tools", "create_tool_router"),
        ("runtime.agentos.memory.router", "create_memory_store_router"),
        ("runtime.agentos.routers.model", "create_model_router"),
        ("runtime.agentos.prepared.run", "create_prepared_run_router"),
        ("runtime.agentos.lifecycle.commands", "create_run_lifecycle_router"),
        ("runtime.agentos.lifecycle.ephemeral", "create_ephemeral_run_router"),
        ("runtime.agentos.evaluation.router", "create_evaluation_router"),
        ("runtime.model.inference", "ModelService"),
        ("runtime.agentos.middleware", "AgentOSMiddleware"),
        ("runtime.agentos.debug.ownership", "stop_agentos_debug"),
        ("runtime.api.agent.stop", "router"),
        ("runtime.api.agent.automation", "router"),
        ("runtime.api.agent.conversation", "router"),
        ("runtime.api.agent.creator", "router"),
        ("runtime.api.agent.evaluation", "router"),
        ("runtime.api.northbound.a2a", "router"),
        ("runtime.api.northbound.chat", "router"),
        ("runtime.api.voice.streaming", "voice_runtime_router"),
        ("runtime.api.sandbox", "router"),
        ("nexent.core.model_service.adapters.factory", "get_adapter_from_config"),
    ):
        monkeypatch.setitem(sys.modules, name, _module(name, **{attribute: MagicMock()}))

    recover_models = MagicMock()
    initialize_sandbox = MagicMock(return_value=None)
    monkeypatch.setitem(
        sys.modules, "runtime.sandbox.ownership",
        _module("runtime.sandbox.ownership", configure_runtime_coordination=initialize_sandbox),
    )
    monkeypatch.setitem(
        sys.modules,
        "infrastructure.rdb.model_records",
        _module("infrastructure.rdb.model_records", fail_detecting_models_on_startup=recover_models,
                get_model_by_model_id=MagicMock()),
    )

    runtime_state = MagicMock()
    monkeypatch.setitem(
        sys.modules,
        "infrastructure.redis.run_state",
        _module("infrastructure.redis.run_state", runtime_state_service=runtime_state),
    )
    monkeypatch.setitem(
        sys.modules,
        "web.server.app_factory",
        _module("web.server.app_factory", create_app=lambda **kwargs: RecordingApp(kwargs["lifespan"])),
    )
    monkeypatch.setitem(
        sys.modules,
        "runtime.api.exception_handler",
        _module("runtime.api.exception_handler", ExceptionHandlerMiddleware=object),
    )
    manager_state = SimpleNamespace(CREATED="created")
    set_default = MagicMock()
    clear_default = MagicMock()
    from nexent.core import concurrency
    monkeypatch.setattr(concurrency, "ManagedTaskSpec", lambda task_name, owner, **kwargs: SimpleNamespace(task_name=task_name, owner=owner, **kwargs))
    monkeypatch.setattr(concurrency, "ManagedThreadSpec", lambda **kwargs: SimpleNamespace(**kwargs))
    monkeypatch.setattr(concurrency, "ManagerState", manager_state)
    monkeypatch.setattr(concurrency, "set_default_thread_manager", set_default)
    monkeypatch.setattr(concurrency, "clear_default_thread_manager", clear_default)

    trajectory_processor = MagicMock()
    monkeypatch.setitem(
        sys.modules,
        "runtime.execution.trajectory",
        _module(
            "runtime.execution.trajectory",
            configure_runtime_trajectory=MagicMock(return_value=trajectory_processor),
        ),
    )

    compaction_events = []

    @asynccontextmanager
    async def compaction_outbox_lifespan():
        compaction_events.append("started")
        try:
            yield
        finally:
            compaction_events.append("stopped")

    monkeypatch.setitem(
        sys.modules, "runtime.compaction_monitoring",
        _module("runtime.compaction_monitoring", compaction_outbox_lifespan=compaction_outbox_lifespan),
    )

    first_turn_events = []
    memory_events = []
    automation_events = []

    async def recover_first_turns():
        first_turn_events.append("started")
        try:
            await asyncio.Future()
        finally:
            first_turn_events.append("stopped")

    async def recover_memory_jobs():
        memory_events.append("started")
        try:
            await asyncio.Future()
        finally:
            memory_events.append("stopped")

    async def recover_pending_manual_projections():
        automation_events.append("started")
        try:
            await asyncio.Future()
        finally:
            automation_events.append("stopped")

    monkeypatch.setitem(
        sys.modules, "runtime.agentos.memory.completion",
        _module("runtime.agentos.memory.completion", recover_memory_jobs=recover_memory_jobs),
    )
    monkeypatch.setitem(
        sys.modules, "runtime.agentos.automation.completion",
        _module("runtime.agentos.automation.completion", recover_pending_manual_projections=recover_pending_manual_projections),
    )
    monkeypatch.setitem(
        sys.modules, "runtime.agentos.conversation.projection",
        _module("runtime.agentos.conversation.projection", recover_pending_turns=AsyncMock()),
    )
    monkeypatch.setitem(
        sys.modules, "runtime.agentos.conversation.first_turn",
        _module("runtime.agentos.conversation.first_turn", recover_first_turns=recover_first_turns),
    )
    recover = MagicMock()
    watch = AsyncMock()
    monkeypatch.setitem(
        sys.modules,
        "runtime.execution.recovery",
        _module("runtime.execution.recovery", recover_streaming_runs=recover, watch_executions=watch),
    )
    cleanup = MagicMock()
    monkeypatch.setitem(
        sys.modules,
        "runtime.execution.workspace_cleanup",
        _module("runtime.execution.workspace_cleanup", cleanup_orphaned_agent_workspaces=cleanup),
    )
    monkeypatch.setitem(
        sys.modules,
        "nexent.core.agents.sandbox.execution",
        _module("nexent.core.agents.sandbox.execution", SandboxPoolManager=SimpleNamespace(_instance=None)),
    )

    module_path = BACKEND_DIR / "runtime" / "api" / "application.py"
    spec = importlib.util.spec_from_file_location("isolated_runtime_application", module_path)
    application = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(application)
    warmup = MagicMock(side_effect=ImportError("missing native dependency") if warmup_fails else None)
    monkeypatch.setattr(application.AgentCoreFactory, "warmup", warmup)

    shutdown_order = MagicMock()
    shutdown_order.attach_mock(shutdown_streams, "agents")
    shutdown_order.attach_mock(trajectory_processor.shutdown, "trajectory")
    shutdown_order.attach_mock(stop_configuration, "configuration")
    shutdown_order.attach_mock(close_prepared_run_stops, "prepared_run_stops")
    shutdown_order.attach_mock(close_journal_follower, "journal_follower")
    shutdown_order.attach_mock(manager.shutdown, "thread_manager")

    async def exercise():
        from runtime.model.embedding_http import current_embedding_pool

        assert current_embedding_pool() is None
        async with application.runtime_lifespan(application.app):
            assert current_embedding_pool() is not None
            warmup.assert_called_once_with(core)
            assert manager.tasks[-2:] == [
                ("control-io", "sandbox-owner-startup"),
                ("control-io", "agent-core-warmup"),
            ]
            policy_io = start_proxy.call_args.args[0]
            source_io = start_proxy.call_args.kwargs["run_source_io"]
            assert await policy_io(lambda: "current") == "current"
            assert await source_io(lambda: "verified") == "verified"
            assert manager.tasks[-2:] == [
                ("sandbox-policy", "sandbox-policy-refresh"),
                ("sandbox-source", "sandbox-source-verify"),
            ]
            await asyncio.sleep(0)
            assert compaction_events == ["started"]
            assert first_turn_events == ["started"]
            assert memory_events == ["started"]
            assert automation_events == ["started"]
        assert current_embedding_pool() is None

    if warmup_fails:
        with pytest.raises(ImportError, match="missing native dependency"):
            asyncio.run(exercise())
        warmup.assert_called_once_with(core)
        application.recover_pending_turns.assert_not_called()
        watch.assert_not_called()
    else:
        asyncio.run(exercise())
        application.recover_pending_turns.assert_awaited_once()

    assert manager.started
    expected_recovery_events = [] if warmup_fails else ["started", "stopped"]
    assert compaction_events == expected_recovery_events
    assert first_turn_events == expected_recovery_events
    assert memory_events == expected_recovery_events
    assert automation_events == expected_recovery_events
    set_default.assert_called_once_with(manager)
    runtime_state.set_thread_manager.assert_called_once_with(manager)
    start_configuration.assert_awaited_once()
    configuration_io = start_configuration.call_args.args[0]
    assert asyncio.run(configuration_io(lambda: "loaded")) == "loaded"
    trajectory_processor.start.assert_called_once()
    assert trajectory_processor.start.call_args.args[0] is manager
    trajectory_processor.request_stop.assert_called_once_with()
    trajectory_processor.shutdown.assert_called_once_with()
    initialize_sandbox.assert_called_once_with(manager, application.app.state)
    start_proxy.assert_called_once()
    stop_proxy.assert_awaited_once_with()
    if recovery_mode == "fixed_replicas":
        recover_models.assert_not_called()
        recover.assert_not_called()
        cleanup.assert_not_called()
    else:
        recover_models.assert_not_called()
        assert recover.call_count == cleanup.call_count == int(not distributed)
    shutdown_streams.assert_awaited_once()
    assert 0 <= shutdown_streams.await_args.kwargs["timeout"] <= 1
    stop_configuration.assert_awaited_once_with()
    close_prepared_run_stops.assert_awaited_once_with()
    close_journal_follower.assert_awaited_once_with()
    manager.shutdown.assert_awaited_once()
    assert 0 <= manager.shutdown.await_args.kwargs["timeout"] <= 1
    assert [call[0] for call in shutdown_order.mock_calls] == [
        "agents", "trajectory", "configuration", "prepared_run_stops", "journal_follower", "thread_manager",
    ]
    clear_default.assert_called_once_with(manager)
