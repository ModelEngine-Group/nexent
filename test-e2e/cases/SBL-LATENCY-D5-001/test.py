# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Paired Docker observations for trusted-action preparation and dispatch."""

import logging
from statistics import median
from threading import Event
from time import perf_counter
from unittest.mock import Mock

import pytest
from nexent.core.agents.contracts.config import AgentConfig, ToolConfig
from nexent.core.agents.cores.smolagents import tool_fastpath
from nexent.core.agents.cores.smolagents.agent import NexentAgent
from nexent.core.agents.sandbox import execution as sandbox
from nexent.core.utils.observer import MessageObserver
from shared.case_evidence import write_case_evidence
from shared.sbl_docker import docker_sandbox as _docker_sandbox
from shared.sbl_docker import live_kernels
from smolagents import Model

LOGGER = logging.getLogger(__name__)
pytestmark = [pytest.mark.case_id("SBL-LATENCY-D5-001"), pytest.mark.stage("D5")]
docker_sandbox = _docker_sandbox


@pytest.mark.parametrize("scope", [sandbox.SandboxScope.SESSION, sandbox.SandboxScope.SYSTEM])
def test_deferred_docker_latency(docker_sandbox, monkeypatch, scope):
    _client, pool, image, containers = docker_sandbox
    config = sandbox.SandboxConfig(
        level=sandbox.SandboxLevel.DOCKER, scope=scope, docker_image=image, timeout_seconds=30,
        network_disabled=False,
    )
    prior = None
    if scope == sandbox.SandboxScope.SYSTEM:
        with pool.acquire_environment(config, LOGGER) as lease:
            prior = lease.connection
    borrow = Mock(wraps=pool.acquire_environment)
    allocate = Mock(wraps=pool.acquire)
    monkeypatch.setattr(pool, "acquire_environment", borrow)
    monkeypatch.setattr(pool, "acquire", allocate)
    classify = tool_fastpath.is_simple_whitelisted_action
    decisions = []

    def timed_classification(*args, **kwargs):
        start = perf_counter()
        try:
            return classify(*args, **kwargs)
        finally:
            decisions.append(perf_counter() - start)

    monkeypatch.setattr(tool_fastpath, "is_simple_whitelisted_action", timed_classification)
    source = ToolConfig(
        name="read_skill_config", class_name="ReadSkillConfigTool", source="builtin",
        params={"authorized_skill_names": ["fixture"], "config_overrides": {"fixture": {"answer": 42}}},
    )
    action = 'result = read_skill_config("fixture")\nprint(result)'
    samples = {"eager": [], "deferred": []}
    for pair in range(3):
        for mode in (("eager", "deferred") if pair % 2 == 0 else ("deferred", "eager")):
            decisions.clear()
            borrow.reset_mock()
            allocate.reset_mock()
            factory = NexentAgent(
                MessageObserver(), [], Event(), sandbox_config=config, tool_fastpath_enabled=mode == "deferred",
            )
            monkeypatch.setattr(factory, "create_model", lambda _name: Model(model_id="bounded-fixture"))
            start = perf_counter()
            try:
                factory.agent = factory.create_single_agent(AgentConfig(
                    name="Fixture", description="Docker fixture", model_name="fixture", tools=[source],
                ))
                tool = factory.agent.tools[source.name]
                read = Mock(wraps=tool.forward)
                monkeypatch.setattr(tool, "forward", read)
                executor = factory.agent.python_executor
                executor.send_tools(factory.agent.tools)
                invoke = perf_counter()
                result = (executor(action) if mode == "deferred" else
                          sandbox._execute_with_tool_context(executor, action))
                end = perf_counter()
                assert '"answer": 42' in result.logs
                read.assert_called_once()
                if mode == "deferred":
                    assert executor.remote is None
                    allocate.assert_not_called()
                    borrow.assert_not_called()
                    assert len(decisions) == 1
                else:
                    assert live_kernels(executor._container_executor) == {executor.kernel_id}
                    allocate.assert_called_once()
                samples[mode].append({
                    "decision": sum(decisions) * 1000,
                    "execution": (end - invoke - sum(decisions)) * 1000,
                    "end_to_end": (end - start) * 1000,
                    "environment_borrows": borrow.call_count,
                    "kernel_acquisitions": allocate.call_count,
                })
            finally:
                factory._cleanup_sandbox()
            assert [item.id for item in containers()] == ([] if prior is None else [prior.container.id])
            if prior is not None:
                assert live_kernels(prior) == set()

    medians = {mode: {metric: median(sample[metric] for sample in values)
                     for metric in ("decision", "execution", "end_to_end")} for mode, values in samples.items()}
    write_case_evidence(f"sbl-latency-{scope.value}", {"image": image, "samples_ms": samples, "median_ms": medians})
    assert medians["eager"]["end_to_end"] - medians["deferred"]["end_to_end"] > medians["deferred"]["decision"]
