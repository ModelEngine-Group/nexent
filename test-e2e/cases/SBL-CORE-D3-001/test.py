# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify the Jiuwen execution ability against Docker and a real Jupyter Gateway."""

import asyncio
import json
import logging
from dataclasses import replace
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import docker
import pytest
from nexent.core.agents.contracts.config import AgentConfig, ToolConfig
from nexent.core.agents.contracts.run import AgentRunInfo
from nexent.core.agents.cores.jiuwen.adapter import JiuwenAdapter
from nexent.core.agents.cores.smolagents.agent import NexentAgent
from nexent.core.agents.orchestration.children import child_run_info
from nexent.core.agents.resources.provider import AgentResources
from nexent.core.agents.sandbox import execution as sandbox
from nexent.core.concurrency import LanePolicy, RunCancellationScope, ThreadManager
from nexent.core.utils.observer import MessageObserver
from runtime.knowledge_base.tools.search_tool import KnowledgeBaseSearchTool
from shared.sbl_docker import docker_sandbox as _docker_sandbox
from shared.sbl_docker import live_kernels
from smolagents import Model

LOGGER = logging.getLogger(__name__)
pytestmark = [pytest.mark.case_id("SBL-CORE-D3-001"), pytest.mark.stage("D3")]
docker_sandbox = _docker_sandbox


@pytest.fixture
async def jiuwen():
    manager = ThreadManager("sbl-core-d3", {
        "sandbox": LanePolicy(name="sandbox", max_workers=4, max_queue_size=4),
        "model-tool-io": LanePolicy(name="model-tool-io", max_workers=1, max_queue_size=2),
    })
    manager.start()
    adapters = []

    def create(config, *, workspace=None, parent=None):
        observer = MessageObserver()
        stop = Event()
        info = AgentRunInfo(
            query="Evaluate a bounded arithmetic example", model_config_list=[], observer=observer,
            agent_config=AgentConfig(name="Fixture", description="Docker fixture", model_name="fixture", tools=[]),
            stop_event=stop, sandbox_config=config, workspace_path=workspace,
        )
        if parent is not None:
            info = child_run_info(parent.run_info, info.agent_config, RunCancellationScope())
            observer, stop = info.observer, info.stop_event
        adapter = JiuwenAdapter(info)
        adapter.scope = info.cancellation_scope or RunCancellationScope(stop)
        adapter.manager = manager
        adapter.resources = AgentResources(
            observer, [], stop, sandbox_config=config, cancellation_scope=adapter.scope, workspace_path=workspace,
        )
        adapter.resources.agent = SimpleNamespace(tools=adapter.business_tools, python_executor=None)
        adapter._sandbox_session = adapter.resources._run_sandbox_session(info)
        adapter.resource_bridge = SimpleNamespace(bindings=dict)
        adapter.native_agent = SimpleNamespace(ability_manager=SimpleNamespace(add_ability=Mock()))
        adapter._bind_text_executor()
        _card, ability = adapter.native_agent.ability_manager.add_ability.call_args.args
        adapter.native_agent = None
        adapters.append(adapter)
        return adapter, ability

    try:
        yield create
    finally:
        try:
            for adapter in reversed(adapters):
                adapter._close_resources()
        finally:
            outcome = await manager.shutdown(timeout=10)
            assert not outcome.stuck_execution_ids


@pytest.mark.parametrize("scope,conflict", [
    (sandbox.SandboxScope.SESSION, False), (sandbox.SandboxScope.SYSTEM, False), (sandbox.SandboxScope.SYSTEM, True),
])
def test_smolagents_promotes_trusted_results_without_replaying(docker_sandbox, monkeypatch, scope, conflict):
    _client, pool, image, containers = docker_sandbox
    config = sandbox.SandboxConfig(
        level=sandbox.SandboxLevel.DOCKER, scope=scope, docker_image=image, timeout_seconds=30,
        network_disabled=False,
    )
    prior = None
    if scope == sandbox.SandboxScope.SYSTEM:
        with pool.acquire_environment(config, LOGGER) as lease:
            prior = lease.connection
        assert live_kernels(prior) == set()
    if conflict:
        pool = sandbox.SandboxPoolManager()
        monkeypatch.setattr(sandbox.SandboxPoolManager, "get_instance", lambda: pool)
        config = replace(config, cpu_quota=0.5, failure_policy="local")
    allocate = Mock(wraps=pool.acquire)
    borrow = Mock(wraps=pool.acquire_environment)
    monkeypatch.setattr(pool, "acquire", allocate)
    monkeypatch.setattr(pool, "acquire_environment", borrow)
    factory = NexentAgent(MessageObserver(), [], Event(), sandbox_config=config)
    monkeypatch.setattr(factory, "create_model", lambda _name: Model(model_id="bounded-fixture"))
    try:
        source = ToolConfig(
            name="read_skill_config", class_name="ReadSkillConfigTool", source="builtin",
            params={"authorized_skill_names": ["fixture"], "config_overrides": {"fixture": {"answer": 40}}},
        )
        knowledge = ToolConfig(
            name="knowledge_base_search", class_name="KnowledgeBaseSearchTool", source="local",
            params={"index_names": ["fixture"]},
        )
        # A class name alone must not resolve a Runtime-owned implementation.
        with pytest.raises(ValueError, match="KnowledgeBaseSearchTool not found in local"):
            factory.create_local_tool(knowledge)
        knowledge._knowledge_tool_class = KnowledgeBaseSearchTool
        factory.agent = factory.create_single_agent(AgentConfig(
            name="Fixture", description="Docker fixture", model_name="fixture", tools=[source, knowledge],
        ))
        tool = factory.agent.tools[source.name]
        read = Mock(wraps=tool.forward)
        monkeypatch.setattr(tool, "forward", read)
        executor = factory.agent.python_executor
        executor.send_tools(factory.agent.tools)
        executor('result = read_skill_config("fixture")')
        search = Mock(side_effect=lambda query: f"document for {query}")
        monkeypatch.setattr(factory.agent.tools[knowledge.name], "forward", search)
        batch = executor(
            'for query in ["definition", "features"]:\n'
            '    hit = knowledge_base_search(query=query)\n'
            '    print(hit)'
        )
        assert batch.logs.index("document for definition") < batch.logs.index("document for features")
        assert [call.kwargs["query"] for call in search.call_args_list] == ["definition", "features"]
        allocate.assert_not_called()
        borrow.assert_not_called()
        assert [item.id for item in containers()] == ([] if prior is None else [prior.container.id])
        if prior is not None:
            assert live_kernels(prior) == set()

        if conflict:
            with pytest.raises(sandbox.SandboxBackendUnavailableError, match="CPU"):
                executor("import json\nanswer = json.loads(result)['answer']\nanswer + 2")
            allocate.assert_called_once()
            borrow.assert_not_called()
            assert executor.remote is None and not pool._system_containers
            assert [item.id for item in containers()] == [prior.container.id]
            assert live_kernels(prior) == set()
            read.assert_called_once()
            return
        output = executor(
            'import json\nassert hit == "document for features"\nassert query == "features"\n'
            'answer = json.loads(result)["answer"]\nanswer + 2'
        )
        assert str(output.output) == "42"
        read.assert_called_once()
        assert search.call_count == 2
        allocate.assert_called_once()
        kernel = executor.remote
        assert live_kernels(kernel._container_executor) == {kernel.kernel_id}
        assert [item.id for item in containers()] == [kernel.container.id]
        if prior is not None:
            assert kernel.container.id == prior.container.id
    finally:
        factory._cleanup_sandbox()
        if conflict:
            pool.shutdown(LOGGER)
    if prior is None:
        assert containers() == []
    else:
        assert live_kernels(prior) == set()


@pytest.mark.asyncio
async def test_children_lease_separate_kernels_in_one_session(docker_sandbox, jiuwen):
    _client, _pool, image, containers = docker_sandbox
    config = sandbox.SandboxConfig(
        level=sandbox.SandboxLevel.DOCKER, scope=sandbox.SandboxScope.SESSION, docker_image=image,
        timeout_seconds=30, network_disabled=False,
    )
    parent, _ = jiuwen(config)
    left, left_ability = jiuwen(config, parent=parent)
    right, right_ability = jiuwen(config, parent=parent)
    assert containers() == []

    results = await asyncio.gather(
        left_ability.invoke({"code": "12 + 3"}), right_ability.invoke({"code": "21 + 4"}),
    )
    assert [json.loads(result)["output"] for result in results] == ["15", "25"]
    first, second = (adapter.resources.agent.python_executor for adapter in (left, right))
    assert parent.resources.agent.python_executor is None
    assert first.container.id == second.container.id
    assert [container.id for container in containers()] == [first.container.id]
    assert len(live_kernels(first._container_executor)) == 2
    assert {first.kernel_id, second.kernel_id} == live_kernels(first._container_executor)
    left._close_resources()
    right._close_resources()
    assert live_kernels(first._container_executor) == set()
    assert [container.id for container in containers()] == [first.container.id]
    parent._close_resources()
    assert containers() == []


@pytest.mark.asyncio
async def test_authorized_skill_script_uses_environment_without_kernel(docker_sandbox, jiuwen, tmp_path):
    _client, _pool, image, containers = docker_sandbox
    root = tmp_path / "workspace"
    workspace = root / "run"
    (workspace / "inputs").mkdir(parents=True)
    (workspace / "outputs").mkdir()
    (workspace / "inputs" / "number.txt").write_text("42", encoding="utf-8")
    (tmp_path / "private.txt").write_text("fixture private area", encoding="utf-8")
    skills = tmp_path / "catalog"
    skill = skills / "fixture"
    skill.mkdir(parents=True)
    (skill / "sample.py").write_text(
        "from pathlib import Path\n"
        "assert not Path('/mnt/nexent-lazy/private.txt').exists()\n"
        "value = Path('../inputs/number.txt').read_text()\n"
        "Path('result.txt').write_text(value)\n"
        "print('docker:' + value)\n",
        encoding="utf-8",
    )
    config = sandbox.SandboxConfig(
        level=sandbox.SandboxLevel.DOCKER, scope=sandbox.SandboxScope.SESSION, docker_image=image,
        workspace_mode="bind", container_workspace_root="/mnt/nexent-lazy",
        extra_kwargs={"workspace_root": str(root.resolve())}, network_disabled=False, timeout_seconds=30,
    )
    adapter, _ability = jiuwen(config, workspace=str(workspace))
    tool = adapter.resources.create_tool(ToolConfig(
        name="run_skill_script", class_name="RunSkillScriptTool", source="builtin",
        params={"local_skills_dir": str(skills), "workspace_path": str(workspace),
                "authorized_skill_names": ["fixture"], "isolated_skills_root": True},
    ))
    adapter.business_tools[tool.name] = tool
    adapter._bind_skill_sandbox()
    assert containers() == []
    handler = adapter._business_handler(tool.name, tool.forward)
    result = await handler(skill_name="fixture", script_path="sample.py", params=None)
    assert result.strip() == "docker:42"
    assert (workspace / "outputs" / "result.txt").read_text() == "42"
    assert not (root / "private.txt").exists()
    assert adapter.resources.agent.python_executor is None
    connection = adapter.resources._sandbox_script_environment.connection
    assert live_kernels(connection) == set()
    assert [item.id for item in containers()] == [connection.container.id]
    adapter._close_resources()
    assert containers() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", [sandbox.SandboxScope.SESSION, sandbox.SandboxScope.SYSTEM])
async def test_python_binding_is_cold_and_first_call_leases_one_kernel(docker_sandbox, jiuwen, scope):
    _client, pool, image, containers = docker_sandbox
    config = sandbox.SandboxConfig(
        level=sandbox.SandboxLevel.DOCKER, scope=scope, docker_image=image, timeout_seconds=30,
        network_disabled=False, failure_policy="local",
    )
    adapter, ability = jiuwen(config)
    assert containers() == []
    assert adapter.resources.agent.python_executor is None

    await ability.invoke({"code": "saved_value = 41"})
    executor = adapter.resources.agent.python_executor
    assert executor._nexent_backend == "docker"
    assert [container.id for container in containers()] == [executor.container.id]
    assert live_kernels(executor._container_executor) == {executor.kernel_id}

    result = json.loads(await ability.invoke({"code": "saved_value + 1"}))
    assert result["output"] == "42"
    assert adapter.resources.agent.python_executor is executor
    assert live_kernels(executor._container_executor) == {executor.kernel_id}
    adapter._close_resources()

    if scope == sandbox.SandboxScope.SYSTEM:
        assert [container.id for container in containers()] == [executor.container.id]
        assert live_kernels(executor._container_executor) == set()
    else:
        assert containers() == []
    pool.shutdown(LOGGER)
    assert containers() == []


@pytest.mark.asyncio
async def test_lazy_system_conflict_preserves_live_owner(docker_sandbox, jiuwen, tmp_path, monkeypatch):
    _client, pool, image, containers = docker_sandbox
    config = sandbox.SandboxConfig(
        level=sandbox.SandboxLevel.DOCKER, scope=sandbox.SandboxScope.SYSTEM, docker_image=image,
        network_disabled=False, failure_policy="local", timeout_seconds=30,
    )
    fresh = sandbox.SandboxPoolManager()
    with pool.acquire_environment(config, LOGGER) as lease:
        owner = lease.connection
        try:
            monkeypatch.setattr(sandbox.SandboxPoolManager, "get_instance", lambda: fresh)
            recover = Mock(wraps=fresh._recover_docker_container)
            monkeypatch.setattr(fresh, "_recover_docker_container", recover)
            local = Mock(side_effect=AssertionError("Unexpected local fallback"))
            monkeypatch.setattr(sandbox, "_make_local_executor", local)
            adapter, ability = jiuwen(replace(config, memory_limit_mb=4096), workspace=str(tmp_path))
            recover.assert_not_called()
            with pytest.raises(sandbox.SandboxBackendUnavailableError, match="memory"):
                await ability.invoke({"code": "40 + 2"})
            with pytest.raises(sandbox.SandboxBackendUnavailableError, match="memory"):
                adapter.resources._get_sandbox_script_runner(None, False, True)
            assert recover.call_count == 2
            local.assert_not_called()
            assert adapter.resources.agent.python_executor is None
            assert adapter.resources._sandbox_script_environment is None
            assert not fresh._system_containers and not fresh._environment_leases
        finally:
            fresh.shutdown(LOGGER)
        assert [item.id for item in containers()] == [owner.container.id]
        assert lease.connection is owner and live_kernels(owner) == set()


@pytest.mark.asyncio
async def test_unavailable_docker_cannot_execute_through_local_fallback(docker_sandbox, jiuwen, monkeypatch):
    client, _pool, image, containers = docker_sandbox
    config = sandbox.SandboxConfig(
        level=sandbox.SandboxLevel.DOCKER, scope=sandbox.SandboxScope.SYSTEM, docker_image=image,
        network_disabled=False, failure_policy="local",
    )
    adapter, ability = jiuwen(config)
    assert containers() == []
    missing = Mock(side_effect=docker.errors.ImageNotFound("Fixture image unavailable"))
    forbidden_local = Mock(side_effect=AssertionError("Protected Python attempted to run locally"))
    monkeypatch.setattr(client.containers.__class__, "run", missing)
    monkeypatch.setattr(sandbox, "_make_local_executor", forbidden_local)

    with pytest.raises(RuntimeError, match="local fallback is disabled"):
        await ability.invoke({"code": "40 + 2"})
    missing.assert_called_once()
    forbidden_local.assert_not_called()
    assert adapter.resources.agent.python_executor is None
    assert containers() == []
