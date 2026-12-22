# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""CHAT-MODEL-CONTROLS-D3-001: provider wire and capacity on real runtime paths."""

import json
import pytest

from model_controls.runtime import runtime_fixture

pytestmark = [pytest.mark.case_id("CHAT-MODEL-CONTROLS-D3-001"), pytest.mark.stage("D3")]
RETIRED_OUTPUT_FIELDS = {"max_tokens", "max_completion_tokens", "max_output_tokens"}


@pytest.fixture
def runtime(monkeypatch):
    with runtime_fixture(monkeypatch) as fixture:
        yield fixture


def assert_independent_worker(run, path, workbench):
    # Only native ordinary runs resolve the saved Agent's child binding.
    # A prepared Workbench or Creator turn must not carry unused outlet records.
    child_models = [model for model in run.model_config_list if model.cite_name == "business-C"]
    if path == "/api/agent/run" and not workbench:
        child, = child_models
        assert child.model_name == "fixture-business-C" and child.reasoning_effort == "high"
        assert (child.temperature, child.top_p) == (0.43, 0.78)
        assert child.explicit_sampling == []
    else:
        assert not child_models


@pytest.mark.parametrize("path,workbench", [
    ("/api/agent/run", False), ("/api/agent/run", True),
    ("/api/agent/nl2agent/run", False), ("/api/agent/nl2agent/run", True),
    ("/api/skills/nl2skill/run", False), ("/api/skills/nl2skill/run", True),
])
def test_selected_creator_runtime_wire(runtime, path, workbench):
    before = runtime.draft()
    before_models = runtime.model_records()
    response = runtime.post(path, generation={"deep_thinking": True, "thinking_effort": "xhigh"}, workbench=workbench, version_no=0)
    assert response.status_code == 200, response.text
    assert runtime.provider.wire, response.text
    wire = runtime.provider.wire[-1]
    assert wire["model"] == "fixture-selected-B"
    assert wire["path"].endswith("/selected-B/chat/completions")
    assert wire["temperature"] == (0.56 if path == "/api/agent/run" and not workbench else 0.43)
    assert wire["top_p"] == 0.78
    assert not RETIRED_OUTPUT_FIELDS.intersection(wire)
    assert wire["reasoning_effort"] == "xhigh"
    assert "fixture_custom" in str(wire)
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert not any(event.get("type") == "error" for event in events), response.text
    assert any(event.get("type") in {"done", "complete", "run_complete", "final_answer"} for event in events), response.text
    metrics = [json.loads(event["content"]) for event in events if event.get("type") == "token_count"]
    assert metrics and metrics[-1]["context_window_tokens"] == 8000
    assert metrics[-1]["effective_input_limit_tokens"] == 8000
    assert runtime.draft()["model_ids"] == before["model_ids"]
    assert runtime.draft()["model_params_override"] == before["model_params_override"]
    assert runtime.draft()["business_logic_model_id"] == before["business_logic_model_id"]
    assert runtime.model_records() == before_models
    if workbench:
        from sqlalchemy import select
        from management.db.models import ConversationRecord
        with runtime.storage["sessions"]() as session:
            stored = session.scalar(select(ConversationRecord.workbench_config).where(
                ConversationRecord.conversation_id == int(response.headers["conversation_id"])))
            assert "model_id" not in stored
            assert session.scalar(select(ConversationRecord.selected_model_id).where(
                ConversationRecord.conversation_id == int(response.headers["conversation_id"]))) == runtime.models["selected-B"]
            assert "generation_config" not in stored
            preferences = session.scalar(select(ConversationRecord.model_parameter_preferences).where(
                ConversationRecord.conversation_id == int(response.headers["conversation_id"])))
            assert preferences[str(runtime.models["selected-B"])]["reasoning_effort"] == "xhigh"
    if path == "/api/agent/run" and not workbench:
        children = runtime.runs[-1].agent_config.worker_agents
        assert children and children[0].model_name == "business-C"
    if path == "/api/agent/run" and not workbench:
        from sqlalchemy import select, update
        from infrastructure.rdb.conversation_record import ConversationRecord
        conversation_id = int(response.headers["conversation_id"])
        model_key = str(runtime.models["selected-B"])
        legacy = {model_key: {"max_output_tokens": 7, "context_window_tokens": 256, "temperature": 0}}
        with runtime.storage["sessions"]() as session:
            session.execute(update(ConversationRecord).where(ConversationRecord.conversation_id == conversation_id)
                            .values(model_parameter_preferences=legacy))
        endpoint = f"/api/conversation/{conversation_id}/model_preferences/{model_key}"
        headers = {"Authorization": "Bearer fixture-creator"}
        view = runtime.client.get(endpoint, headers=headers)
        assert view.status_code == 200, view.text
        state = view.json()["data"]
        assert state["parameter_values"] == {"temperature": 0}
        assert next(rule for rule in state["field_specs"] if rule["key"] == "max_output_tokens")["allowed_scopes"] == ["outlet"]
        rejected = runtime.client.patch(endpoint, headers=headers, json={"parameter_values": {"max_output_tokens": 7}})
        assert rejected.status_code == 422 and rejected.json()["detail"]["code"] == "FIXED_PARAMETER"
        resumed = runtime.post(path, conversation_id=conversation_id, version_no=0)
        assert resumed.status_code == 200, resumed.text
        assert not RETIRED_OUTPUT_FIELDS.intersection(runtime.provider.wire[-1])
        assert runtime.provider.wire[-1]["temperature"] == 0
        with runtime.storage["sessions"]() as session:
            assert session.scalar(select(ConversationRecord.model_parameter_preferences).where(
                ConversationRecord.conversation_id == conversation_id)) == legacy
    if "nl2agent" in path:
        assert runtime.draft()["description"] == "Model controls fixture draft updated", response.text
    elif "nl2skill" in path:
        generated = "".join(event.get("content", "") for event in events if event.get("type") in {"final_answer", "skill_body"})
        assert "model_control_fixture" in generated
        assert runtime.draft() == before


def test_reasoning_variants_preserve_independent_configuration(runtime):
    original = runtime.draft()
    original_models = runtime.model_records()
    paths = [("/api/agent/run", False), ("/api/agent/run", True),
             ("/api/agent/nl2agent/run", False), ("/api/agent/nl2agent/run", True),
             ("/api/skills/nl2skill/run", False), ("/api/skills/nl2skill/run", True)]
    for path, workbench in paths:
        variants = [("selected-B", None, "medium", None),
                    ("selected-B", {"deep_thinking": False, "thinking_effort": "xhigh"}, None, None),
                    ("selected-B", {"deep_thinking": True, "thinking_effort": "auto"}, "medium", None),
                    *[("selected-B", {"deep_thinking": True, "thinking_effort": e}, e, None)
                      for e in ["none", "minimal", "low", "medium", "high", "xhigh", "max"]],
                    *[("budget-B", {"deep_thinking": True, "thinking_effort": "auto", "reasoning_budget_tokens": b}, None, b or 2048)
                      for b in [0, 1024, 8192]]]
        for label, generation, effort, budget in variants:
            before = len(runtime.provider.wire)
            response = runtime.post(path, label=label, generation=generation, workbench=workbench, version_no=0)
            assert response.status_code == 200, response.text
            # Existing title/compaction inference may use its independent default model.
            wire = [row for row in runtime.provider.wire[before:] if row["model"] == "fixture-" + label]
            assert wire, response.text
            assert all(row["model"] == "fixture-" + label for row in wire)
            root = next(m for m in runtime.runs[-1].model_config_list if m.cite_name == runtime.runs[-1].agent_config.model_name)
            assert root.resolved_profile.parameter_values.get("reasoning_effort") == effort
            assert root.resolved_profile.parameter_values.get("reasoning_budget_tokens") == budget
            assert root.top_p == 0.78
            assert all(row.get("reasoning_effort") == effort for row in wire)
            if budget is not None:
                assert all(row.get("thinking_budget") == budget for row in wire)
            else:
                assert all("thinking_budget" not in row for row in wire)
            assert_independent_worker(runtime.runs[-1], path, workbench)
    assert runtime.draft()["model_ids"] == original["model_ids"]
    assert runtime.draft()["model_params_override"] == original["model_params_override"]
    assert runtime.model_records() == original_models
    # Inheritance omits the parameter when the frozen outlet has no default.
    runtime.set_outlet_defaults("selected-B", lambda values: {key: value for key, value in values.items() if key != "reasoning_effort"})
    for path, workbench in paths:
        before_wire = len(runtime.provider.wire)
        response = runtime.post(path, generation={"deep_thinking": True, "thinking_effort": "auto"}, workbench=workbench, version_no=0)
        assert response.status_code == 200
        wire = [row for row in runtime.provider.wire[before_wire:] if row["model"] == "fixture-selected-B"]
        assert wire and all("reasoning_effort" not in row for row in wire)


@pytest.mark.parametrize("path,workbench", [
    ("/api/agent/run", False), ("/api/agent/run", True),
    ("/api/agent/nl2agent/run", False), ("/api/agent/nl2agent/run", True),
    ("/api/skills/nl2skill/run", False), ("/api/skills/nl2skill/run", True),
])
def test_sampling_runtime_wire_and_persisted_intent(runtime, path, workbench):
    before_models = runtime.model_records()
    before_draft = runtime.draft()
    response = runtime.post(path, generation={"deep_thinking": False, "temperature": 0, "top_p": 0.6},
                            workbench=workbench, version_no=0)
    assert response.status_code == 200, response.text
    wire = [row for row in runtime.provider.wire if row["model"] == "fixture-selected-B"]
    assert wire, response.text
    assert all(row["temperature"] == 0 and row["top_p"] == 0.6 for row in wire)
    assert not any('"type": "error"' in line for line in response.text.splitlines())
    run = runtime.runs[-1]
    root = next(m for m in run.model_config_list if m.cite_name == run.agent_config.model_name)
    assert {key: root.resolved_profile.parameter_values[key] for key in ("temperature", "top_p")} == {"temperature": 0, "top_p": 0.6}
    assert_independent_worker(run, path, workbench)
    assert runtime.model_records() == before_models
    assert runtime.draft()["model_params_override"] == before_draft["model_params_override"]
    if workbench:
        from sqlalchemy import select
        from management.db.models import ConversationRecord
        with runtime.storage["sessions"]() as session:
            saved = session.scalar(select(ConversationRecord.workbench_config).where(
                ConversationRecord.conversation_id == int(response.headers["conversation_id"])))
            assert "generation_config" not in saved
            preferences = session.scalar(select(ConversationRecord.model_parameter_preferences).where(
                ConversationRecord.conversation_id == int(response.headers["conversation_id"])))
            assert preferences[str(runtime.models["selected-B"])]["temperature"] == 0
            assert preferences[str(runtime.models["selected-B"])]["top_p"] == 0.6


@pytest.mark.parametrize("path,workbench", [
    ("/api/agent/run", False), ("/api/agent/run", True),
    ("/api/agent/nl2agent/run", False), ("/api/agent/nl2agent/run", True),
    ("/api/skills/nl2skill/run", False), ("/api/skills/nl2skill/run", True),
])
def test_null_sampling_inherits_shared_defaults_and_matches_display_metadata(runtime, path, workbench):
    import asyncio

    from management.services.model.management import list_models_for_tenant

    runtime.set_outlet_defaults("selected-B", lambda values: {**values, "temperature": 1.0, "top_p": 1.0})
    records_before, draft_before = runtime.model_records(), runtime.draft()
    models = asyncio.run(list_models_for_tenant(runtime.storage["tenant"]))
    metadata = next(row for row in models if row["model_id"] == runtime.models["selected-B"])
    assert metadata["effective_sampling"] == {"temperature": 1.0, "top_p": 1.0}
    assert metadata["temperature"] == 1.0 and metadata["top_p"] == 1.0
    expected_temperature = 0.56 if path == "/api/agent/run" and not workbench else 1.0
    for sampling, expected in (
        ({}, (expected_temperature, 1.0)),
        ({"temperature": None, "top_p": None}, (expected_temperature, 1.0)),
        ({"temperature": None, "top_p": 0.4}, (expected_temperature, 0.4)),
        ({"temperature": 0, "top_p": 0.995}, (0, 0.995)),
    ):
        before_wire = len(runtime.provider.wire)
        response = runtime.post(path, workbench=workbench, version_no=0,
                                generation={"deep_thinking": True, "thinking_effort": "xhigh", **sampling})
        assert response.status_code == 200 and '"type": "error"' not in response.text, response.text
        wire = [row for row in runtime.provider.wire[before_wire:] if row["model"] == "fixture-selected-B"]
        assert wire and all((row["temperature"], row["top_p"]) == expected for row in wire), wire
        assert all(row.get("reasoning_effort") == "xhigh" and "fixture_custom" in str(row) for row in wire)
        run = runtime.runs[-1]
        assert_independent_worker(run, path, workbench)
        assert runtime.model_records() == records_before
        assert runtime.draft()["model_params_override"] == draft_before["model_params_override"]


@pytest.mark.parametrize("enabled", [False, True])
def test_debug_uses_canonical_preferences_without_changing_definitions(runtime, enabled):
    before, models = runtime.draft(), runtime.model_records()
    response = runtime.post("/api/agent/run", generation={
        "deep_thinking": enabled, "thinking_effort": "xhigh", "temperature": 0.2, "top_p": 0.7,
    }, is_debug=True, version_no=0)
    assert response.status_code == 200, response.text
    assert runtime.provider.wire, response.text
    wire = runtime.provider.wire[-1]
    assert wire["model"] == "fixture-selected-B"
    assert wire["temperature"] == 0.2 and wire["top_p"] == 0.7
    assert wire["enable_thinking"] is enabled
    if enabled:
        assert wire["reasoning_effort"] == "xhigh"
    else:
        assert "reasoning_effort" not in wire
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert not any(event.get("type") == "error" for event in events), response.text
    assert runtime.draft() == before and runtime.model_records() == models


@pytest.mark.parametrize("workbench", [False, True])
@pytest.mark.parametrize("outlet_enabled,session_values", [
    (True, {"enable_thinking": False}),
    (False, {"reasoning_budget_tokens": 1024}),
])
def test_agent_session_dependency_layers_reach_provider(runtime, workbench, outlet_enabled, session_values):
    """AC-02: inherited Agent budgets and Agent-enabled session budgets keep their source."""
    from copy import deepcopy
    from sqlalchemy import update
    from management.db.models import AgentInfo

    runtime.set_outlet_defaults("budget-B", lambda values: {
        **{key: value for key, value in values.items() if key != "reasoning_budget_tokens"},
        "enable_thinking": outlet_enabled,
        **({"reasoning_budget_tokens": 2048} if outlet_enabled else {}),
    })
    overrides = deepcopy(runtime.draft()["model_params_override"])
    overrides[str(runtime.models["budget-B"])] = {"parameter_values": {
        "enable_thinking": True, "reasoning_budget_tokens": 1024,
    }}
    with runtime.storage["sessions"]() as session:
        session.execute(update(AgentInfo).where(AgentInfo.agent_id == runtime.agent_id,
            AgentInfo.version_no == 0).values(model_params_override=overrides))
    before, models_before = runtime.draft(), runtime.model_records()
    response = runtime.post("/api/agent/run", label="budget-B", generation=session_values,
                            workbench=workbench, version_no=0)
    if workbench and not outlet_enabled:
        # Generic Workbench uses its own root; a native Agent's overrides must not leak into it.
        assert response.status_code == 422 and response.json()["detail"]["code"] == "model_controls_invalid"
        assert not runtime.provider.wire
        assert runtime.draft() == before and runtime.model_records() == models_before
        return
    assert response.status_code == 200, response.text
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert not any(event.get("type") == "error" for event in events), response.text
    wire = [row for row in runtime.provider.wire if row["model"] == "fixture-budget-B"]
    assert wire, response.text
    expected_enabled = session_values.get("enable_thinking", True)
    assert all(row["enable_thinking"] is expected_enabled for row in wire)
    assert all(row.get("thinking_budget") == (1024 if expected_enabled else None) for row in wire)
    assert runtime.draft() == before and runtime.model_records() == models_before


def test_saved_preferences_use_native_agent_defaults_for_read_patch_and_continuation(runtime):
    """AC-02: existing conversation validation uses the root Agent's effective defaults."""
    from copy import deepcopy
    from sqlalchemy import update
    from management.db.models import AgentInfo

    runtime.set_outlet_defaults("budget-B", lambda values: {
        **{key: value for key, value in values.items() if key != "reasoning_budget_tokens"},
        "enable_thinking": False,
    })
    overrides = deepcopy(runtime.draft()["model_params_override"])
    identifier = runtime.models["budget-B"]
    overrides[str(identifier)] = {"parameter_values": {"enable_thinking": True, "reasoning_budget_tokens": 1024}}
    with runtime.storage["sessions"]() as session:
        session.execute(update(AgentInfo).where(AgentInfo.agent_id == runtime.agent_id,
            AgentInfo.version_no == 0).values(model_params_override=overrides))
    before, models_before = runtime.draft(), runtime.model_records()
    response = runtime.post("/api/agent/run", label="budget-B", version_no=0)
    assert response.status_code == 200, response.text
    conversation_id = int(response.headers["conversation_id"])
    endpoint = f"/api/conversation/{conversation_id}/model_preferences/{identifier}"
    headers = {"Authorization": "Bearer fixture-creator"}
    initial = runtime.client.get(endpoint, headers=headers)
    assert initial.status_code == 200, initial.text
    view = initial.json()["data"]
    assert view["defaults"]["enable_thinking"] is True and view["defaults"]["reasoning_budget_tokens"] == 1024
    assert not view["issues"] and view["parameter_values"] == {}
    patched = runtime.client.patch(endpoint, headers=headers, json={"parameter_values": {"reasoning_budget_tokens": 2048}})
    assert patched.status_code == 200, patched.text
    saved = runtime.client.get(endpoint, headers=headers).json()["data"]
    assert not saved["issues"] and saved["parameter_values"] == {"reasoning_budget_tokens": 2048}
    resumed = runtime.post("/api/agent/run", label="budget-B", conversation_id=conversation_id, version_no=0)
    assert resumed.status_code == 200, resumed.text
    assert runtime.provider.wire[-1]["thinking_budget"] == 2048
    rejected = runtime.client.patch(endpoint, headers=headers, json={"parameter_values": {
        "enable_thinking": False, "reasoning_budget_tokens": 2048}})
    assert rejected.status_code == 422 and rejected.json()["detail"]["code"] == "PARAMETER_DEPENDENCY"
    assert runtime.client.get(endpoint, headers=headers).json()["data"]["parameter_values"] == saved["parameter_values"]
    cleared = runtime.client.patch(endpoint, headers=headers, json={"delete_parameters": ["reasoning_budget_tokens"]})
    assert cleared.status_code == 200, cleared.text
    cleared_view = runtime.client.get(endpoint, headers=headers).json()["data"]
    assert cleared_view["parameter_values"] == {} and cleared_view["defaults"]["reasoning_budget_tokens"] == 1024
    assert runtime.post("/api/agent/run", label="budget-B", conversation_id=conversation_id, version_no=0).status_code == 200
    assert runtime.provider.wire[-1]["thinking_budget"] == 1024
    off = runtime.client.patch(endpoint, headers=headers, json={"parameter_values": {"enable_thinking": False}})
    assert off.status_code == 200, off.text
    assert not runtime.client.get(endpoint, headers=headers).json()["data"]["issues"]
    assert runtime.post("/api/agent/run", label="budget-B", conversation_id=conversation_id, version_no=0).status_code == 200
    assert runtime.provider.wire[-1]["enable_thinking"] is False and "thinking_budget" not in runtime.provider.wire[-1]
    assert runtime.draft() == before and runtime.model_records() == models_before


@pytest.mark.parametrize("core", ["smolagents", "jiuwen"])
def test_legacy_agent_reasoning_reaches_provider_and_history_controls(runtime, monkeypatch, core):
    """AC-02: old omission/body aliases retain precedence before session low/off."""
    from copy import deepcopy
    from sqlalchemy import update
    from management.db.models import AgentInfo
    from management.services.agent.preparation import core_policy
    from runtime.agentos.prepared import evaluation as prepared_evaluation

    monkeypatch.setattr(core_policy, "NEXENT_AGENT_CORE", core)
    monkeypatch.setattr(prepared_evaluation, "NEXENT_AGENT_CORE", core)
    if core == "jiuwen":
        runtime.provider.responder = lambda _body: "Reasoning controls completed."
    identifier = runtime.models["selected-B"]
    overrides = deepcopy(runtime.draft()["model_params_override"])
    overrides[str(identifier)] = {"extra_params": {"enable_thinking": True, "reasoning_effort": "auto",
                                                  "__custom__": {"enable_thinking": False}}}
    with runtime.storage["sessions"]() as session:
        session.execute(update(AgentInfo).where(AgentInfo.agent_id == runtime.agent_id,
            AgentInfo.version_no == 0).values(model_params_override=overrides))
    before, models_before = runtime.draft(), runtime.model_records()
    response = runtime.post("/api/agent/run", version_no=0)
    assert response.status_code == 200, response.text
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert not any(event.get("type") == "error" for event in events), response.text
    assert runtime.runs[-1].agent_config.agent_core == core
    assert runtime.provider.wire[-1]["enable_thinking"] is False
    assert "reasoning_effort" not in runtime.provider.wire[-1]
    cid = int(response.headers["conversation_id"])
    endpoint = f"/api/conversation/{cid}/model_preferences/{identifier}"
    headers = {"Authorization": "Bearer fixture-creator"}
    initial = runtime.client.get(endpoint, headers=headers).json()["data"]
    assert not initial["issues"] and initial["defaults"]["enable_thinking"] is False
    for values in [{"enable_thinking": True, "reasoning_effort": "low"}, {"enable_thinking": False}]:
        patch = {"parameter_values": values}
        if values["enable_thinking"] is False:
            patch["delete_parameters"] = ["reasoning_effort"]
        saved = runtime.client.patch(endpoint, headers=headers, json=patch)
        assert saved.status_code == 200, saved.text
        restored = runtime.client.get(endpoint, headers=headers).json()["data"]
        assert not restored["issues"] and restored["parameter_values"] == values
        resumed = runtime.post("/api/agent/run", conversation_id=cid, version_no=0)
        assert resumed.status_code == 200, resumed.text
        assert '"type": "error"' not in resumed.text
        wire = runtime.provider.wire[-1]
        assert wire["model"] == "fixture-selected-B"
        assert wire["enable_thinking"] is values["enable_thinking"]
        assert wire.get("reasoning_effort") == values.get("reasoning_effort")
    assert runtime.draft() == before and runtime.model_records() == models_before
