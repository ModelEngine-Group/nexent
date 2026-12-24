# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Prepare real host planning with a logical run scope in every deployment."""
import json
from types import SimpleNamespace
from unittest.mock import PropertyMock

import pytest

from agentos.protocol import PreparedAgentRun, PreparedEphemeralRun
from agentos.identity import ServicePrincipal
from runtime.agentos.prepared import evaluation as prepared_evaluation
from test.backend.app.test_agentos_prepared_evaluation import model_record
from test.backend.services.model_profile_helpers import stub_resolved_model_catalog


class MemoryRedis:
    def __init__(self):
        self.values = {}

    def setex(self, key, ttl, value):
        assert ttl > 0
        self.values[key] = value
        return True

    def get(self, key):
        return self.values.get(key)


@pytest.fixture
def prepared(mocker, tmp_path, prepared_evaluation_config_snapshot):
    mocker.patch("contracts.constants.environment.NEXENT_SANDBOX_DEFAULT_LEVEL", "local")
    mocker.patch.object(prepared_evaluation, "AGENT_WORKSPACE_ROOT", str(tmp_path))
    mocker.patch.object(prepared_evaluation, "get_coordinator", return_value=None)
    record = model_record()
    stub_resolved_model_catalog(mocker, record)
    mocker.patch.object(prepared_evaluation, "get_model_by_model_id", return_value=record)
    redis = MemoryRedis()
    get_redis = PropertyMock(return_value=redis)
    state = type("RuntimeState", (), {"enabled": True, "client": get_redis})()
    mocker.patch.object(prepared_evaluation, "runtime_state_service", state)
    return redis, get_redis


def payload(*, debug=False, planning=True):
    raw = {
        "mode": "nexent", "run_id": "a" * 32,
        "resource": {"agent_id": 7, "version_no": 2, "name": "planning-scope", "description": "",
                     "model_alias": "llm", "prompt_templates": {}, "tools": [
                         {"tool_id": "create_plan", "version": "1"},
                         {"tool_id": "update_plan", "version": "1"},
                     ] if planning else []},
        "models": {"llm": {"model_id": 11, "alias": "llm", "revision": "revision-1"}},
        "input": {"query": "Analyze the supplied release input"},
    }
    if debug:
        return PreparedEphemeralRun.model_validate({**raw, "debug": True})
    return PreparedAgentRun.model_validate({**raw, "conversation_id": 42})


@pytest.mark.parametrize("core", ["smolagents", "jiuwen"])
@pytest.mark.parametrize("coordinated", [False, True])
def test_ordinary_planning_persists_and_recovers_without_deployment_dependency(mocker, tmp_path, prepared, core, coordinated):
    redis, get_redis = prepared
    mocker.patch.object(prepared_evaluation, "NEXENT_AGENT_CORE", core)
    if coordinated:
        coordinator = mocker.Mock()
        coordinator.lifecycle.side_effect = lambda run: SimpleNamespace(lease=SimpleNamespace(run_id=run))
        mocker.patch.object(prepared_evaluation, "get_coordinator", return_value=coordinator)
        workspace = mocker.Mock(owner_root=str(tmp_path))
        workspace.run_path.return_value = tmp_path / "owned"
        mocker.patch.object(prepared_evaluation, "KubernetesWorkspace", return_value=workspace)
    request = payload()
    actor = ServicePrincipal("user-a", "tenant-a")
    info = prepared_evaluation.prepare_run_snapshot(request, actor)
    context = info.local_tool_context
    assert context.scope_base == {"tenant_id": actor.tenant_id, "user_id": actor.user_id,
                                  "conversation_id": 42, "run_id": request.run_id}
    context.begin("root-invocation", lambda *_: None)
    result = context.invoke("create_plan", title="Release", steps=[
        {"id": "a", "title": "Analyze input", "description": "Read supplied input"},
        {"id": "b", "title": "Report", "description": "Write an inline report"},
    ], require_confirmation=False)
    key = context.plan_repo.checkpoint_key({**context.scope_base, "invocation_id": "root-invocation"})
    saved = json.loads(redis.values[key])
    assert saved["plan"]["plan_id"] == result["plan_id"] and saved["revision"] == 1
    context.invoke("update_plan", step_id="a", status="completed")
    assert [step["status"] for step in json.loads(redis.values[key])["plan"]["steps"]] == ["completed", "in_progress"]
    read_checkpoint = mocker.patch.object(redis, "get", wraps=redis.get)
    context.current_plan = None
    context.invoke("update_plan", step_id="b", status="skipped")
    read_checkpoint.assert_called_once_with(key)
    final = json.loads(redis.values[key])
    assert final["revision"] == 3
    assert [step["status"] for step in final["plan"]["steps"]] == ["completed", "skipped"]
    assert context.current_plan.current_step_index == 2
    assert len(redis.values) == 1
    get_redis.assert_called_once_with()


@pytest.mark.parametrize("core", ["smolagents", "jiuwen"])
def test_debug_planning_does_not_persist_or_borrow_an_ordinary_scope(mocker, prepared, core):
    redis, get_redis = prepared
    mocker.patch.object(prepared_evaluation, "NEXENT_AGENT_CORE", core)
    info = prepared_evaluation.prepare_run_snapshot(payload(debug=True), ServicePrincipal("user-a", "tenant-a"))
    context = info.local_tool_context
    assert context.scope_base is None and context.plan_repo._redis is None
    context.begin("debug-invocation", lambda *_: None)
    context.invoke("create_plan", title="Debug", steps=[{"id": "a", "title": "Read", "description": "Read inline"}],
                   require_confirmation=False)
    context.invoke("update_plan", step_id="a", status="completed")
    assert context.current_plan.steps[0].status == "completed"
    get_redis.assert_not_called()
    assert not redis.values


def test_planning_disabled_does_not_construct_persistence(prepared):
    redis, get_redis = prepared
    info = prepared_evaluation.prepare_run_snapshot(payload(planning=False), ServicePrincipal("user-a", "tenant-a"))
    assert info.local_tool_context is None
    get_redis.assert_not_called()
    assert not redis.values


def test_unavailable_runtime_persistence_cannot_enable_checkpoint_recovery(mocker, prepared):
    redis, get_redis = prepared
    mocker.patch.object(prepared_evaluation.runtime_state_service, "enabled", False)
    info = prepared_evaluation.prepare_run_snapshot(payload(), ServicePrincipal("user-a", "tenant-a"))
    context = info.local_tool_context
    assert context.plan_repo._redis is None
    context.begin("degraded-invocation", lambda *_: None)
    context.invoke("create_plan", title="Degraded", steps=[{"id": "a", "title": "Read", "description": "Read inline"}],
                   require_confirmation=False)
    assert context.current_plan is not None and context._plan_recoverable is False
    context.current_plan = None
    with pytest.raises(RuntimeError, match="No active plan can be recovered"):
        context.invoke("update_plan", step_id="a", status="completed")
    get_redis.assert_not_called()
    assert not redis.values
