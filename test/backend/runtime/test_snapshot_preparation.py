# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Regression tests for bounded, tenant-scoped conversation preparation."""

from contextlib import nullcontext

import pytest

from contracts.constants.constants import MODEL_CONFIG_MAPPING
from nexent.core.model_service.adapters import factory as model_adapter
from tools.snapshot.model_bindings import create_model_config_from_record
from agentos.identity import ServicePrincipal
from infrastructure.rdb import model_bindings
from nexent.core.model_service.profiles.outlet_storage import ProfileStorageError
from runtime.agentos.prepared import persisted_agent as persisted
from test.backend.database.model_outlet_helpers import REGISTRY, profile, row  # noqa: F401


@pytest.fixture(autouse=True)
def reset_definitions():
    persisted._published_definition.cache_clear()
    yield
    persisted._published_definition.cache_clear()


def test_only_published_static_definition_inputs_are_reused(mocker):
    load = mocker.patch.object(persisted, "load_agent_prompt_bundle", wraps=persisted.load_agent_prompt_bundle)
    clock = mocker.patch.object(persisted, "monotonic", return_value=120)
    info = {"name": "demo", "description": None, "prompt": "hello", "agent_origin": "USER", "api_key": "private"}
    prompt = persisted.prepare_agent_definition
    a = prompt(info, "one", 9, 1, "en", False)
    assert prompt({**info, "api_key": "rotated"}, "one", 9, 1, "en", False) is a
    assert load.call_count == 1
    assert a.name == "demo" and a.description == "undefined" and a.max_steps == 15
    assert prompt({**info, "max_steps": 3}, "one", 9, 1, "en", False).max_steps == 3
    assert "private" not in repr(a)
    with pytest.raises(TypeError):
        a.bundle.template["test"] = "mutate"
    for args in [("two", 9, 1, "en", False), ("one", 9, 2, "en", False),
                 ("one", 9, 1, "zh", False), ("one", 9, 1, "en", True)]:
        assert prompt(info, *args) is not a
    assert prompt({**info, "prompt": "edited"}, "one", 9, 1, "en", False).prompt == "edited"
    assert prompt(info, "one", 9, 0, "en", False) is not prompt(info, "one", 9, 0, "en", False)
    clock.return_value += 61
    assert prompt(info, "one", 9, 1, "en", False) is not a


def test_one_profile_decode_for_projection_and_default_aliases(mocker, profile):
    record = {**row(profile), "delete_flag": "N", "connect_status": "available"}
    mocker.patch.object(model_adapter, "model_service_references", return_value=REGISTRY)
    decode = mocker.patch.object(
        model_adapter, "decode_resolved_model_profile", wraps=model_adapter.decode_resolved_model_profile,
    )
    base = create_model_config_from_record(record)
    assert decode.call_count == 1
    assert base.reasoning_capability == model_adapter.project_saved_outlet(record)["reasoning_capability"]
    decode.reset_mock()
    mocker.patch.object(persisted, "read_preparation_catalog", return_value=([record], record, {}))
    mocker.patch.object(persisted, "get_model_by_model_id", side_effect=AssertionError("duplicate model read"))
    mocker.patch.object(persisted, "get_config_snapshot", return_value={})
    mocker.patch("tools.snapshot.model_bindings.get_config_snapshot", return_value={})
    build = persisted._PersistedAgentPreparation(ServicePrincipal("caller", "tenant-one"))
    root = mocker.Mock(model_name="display", worker_agents=[])
    mocker.patch.object(build, "compile_agent", return_value=root)
    mocker.patch.object(persisted, "apply_agent_core_policy")
    info = {"model_ids": [12]}
    _, models, _, versions = build.compile_tree(9, 1, root_info=info)
    assert decode.call_count == 1
    assert [m.cite_name for m in models] == ["display", "main_model", "sub_model"]
    assert versions["main_model"] == versions["display"]
    assert build.read_model(12) is record
    name, capacity = build._resolve_model(info, 9, 1)
    assert name == "display"
    for key in ("model_name", "model_factory", "profile_schema_version", "context_window_tokens",
                "max_output_tokens", "tokenizer_family"):
        assert capacity[key] == record[key]
    assert "api_key" not in capacity
    record["resolved_profile"] = {}
    with pytest.raises(ProfileStorageError):
        build.compile_tree(9, 1, root_info=info)


def test_preparation_reads_settings_and_catalog_with_one_checkout(mocker):
    session = mocker.Mock()
    sessions = mocker.patch.object(model_bindings, "get_db_session", return_value=nullcontext(session))
    session.execute.return_value.all.return_value = [(MODEL_CONFIG_MAPPING["llm"], "12"), ("context.policy", "{}")]
    session.scalars.return_value.all.return_value = [{"model_id": 12, "model_type": "llm"}]
    mocker.patch.object(model_bindings, "as_dict", side_effect=dict)
    rows, default, settings = model_bindings.read_preparation_catalog("tenant-one", ("context.policy",))
    assert default is rows[0] and settings["context.policy"] == "{}"
    sessions.assert_called_once()
    for query in (session.execute, session.scalars):
        query.assert_called_once()
        compiled = query.call_args.args[0].compile()
        assert "tenant-one" in compiled.params.values()
        assert "delete_flag" in str(compiled)
    with pytest.raises(ValueError):
        model_bindings.read_preparation_catalog("", ())
    sessions.assert_called_once()

def test_failed_prompt_compilation_is_not_cached(mocker):
    info = {"name": "demo", "description": "example", "prompt": '{"en":"hi","zh":"你好"}', "agent_origin": "SYSTEM"}
    bundle = persisted.load_agent_prompt_bundle(is_manager=False, language="en")
    load = mocker.patch.object(persisted, "load_agent_prompt_bundle", side_effect=[ValueError("invalid"), bundle])
    with pytest.raises(ValueError, match="invalid"):
        persisted.prepare_agent_definition(info, "one", 9, 1, "en", False)
    result = persisted.prepare_agent_definition(info, "one", 9, 1, "en", False)
    assert result.prompt == "hi" and result.bundle is bundle and load.call_count == 2


@pytest.mark.parametrize("binding", ["", None, "malformed", "22"])
def test_invalid_or_missing_default_never_binds_an_unrelated_llm(mocker, binding):
    session = mocker.Mock()
    mocker.patch.object(model_bindings, "get_db_session", return_value=nullcontext(session))
    session.execute.return_value.all.return_value = [(MODEL_CONFIG_MAPPING["llm"], binding)]
    session.scalars.return_value.all.return_value = [{"model_id": 12, "model_type": "llm"}]
    mocker.patch.object(model_bindings, "as_dict", side_effect=dict)
    rows, default, _ = model_bindings.read_preparation_catalog("tenant-one", ())
    assert len(rows) == 1 and default == {}


def test_different_requests_observe_rotated_credentials_without_mutable_alias_leaks(mocker, profile):
    from tools.snapshot import model_bindings as agent_model_catalog

    mocker.patch.object(model_adapter, "model_service_references", return_value=REGISTRY)
    mocker.patch.object(agent_model_catalog, "get_config_snapshot", return_value={})
    record = {**row(profile), "api_key": "first", "http_headers": {"X-Test": "first"}}
    first = agent_model_catalog.build_agent_model_catalog("tenant-one", [record], record)
    first[0].http_headers["X-Test"] = "local"
    record = {**record, "api_key": "second", "http_headers": {"X-Test": "second"}}
    second = agent_model_catalog.build_agent_model_catalog("tenant-one", [record], record)
    assert first[1].http_headers["X-Test"] == "first"
    assert all(m.api_key == "second" and m.http_headers["X-Test"] == "second" for m in second)
    assert first[0].resolved_profile is not second[0].resolved_profile
    with pytest.raises(ProfileStorageError):
        agent_model_catalog.build_agent_model_catalog("tenant-two", [record], record)
