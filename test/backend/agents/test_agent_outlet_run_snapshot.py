# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Model selection and per-turn snapshots preserve the shared Agent boundary."""

import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from agent_execution.preparation import model_catalog as agent_model_catalog
from agent_execution.preparation import model_config as agent_model_config
from management.services.agent.preparation import compiler, run as run_preparation
from test.backend.database.model_outlet_helpers import REGISTRY, profile  # noqa: F401


def test_exact_record_uses_frozen_profile_not_legacy_fields(monkeypatch):
    snapshot = object()
    record = {'tenant_id': 'tenant', 'model_repo': 'ignored', 'model_name': 'ignored'}
    restore = Mock(return_value=snapshot)
    resolved = Mock(return_value='resolved-config')
    monkeypatch.setattr(agent_model_config, 'restore_model_snapshot', restore)
    monkeypatch.setattr(agent_model_config, '_resolved_model_config', resolved)
    assert agent_model_config.create_model_config_from_record(record) == 'resolved-config'
    restore.assert_called_once_with(record, 'tenant')
    resolved.assert_called_once_with(record, snapshot)


@pytest.mark.asyncio
async def test_model_list_skips_failed_rows_and_restores_default_aliases(monkeypatch):
    record = {'model_id': 12, 'profile_schema_version': 1, 'tenant_id': 'tenant'}
    monkeypatch.setattr(agent_model_catalog, 'get_model_records', Mock(return_value=[{'model_id': 99}, record]))
    snapshot = object()
    monkeypatch.setattr(agent_model_catalog, 'restore_model_snapshot', Mock(return_value=snapshot))
    monkeypatch.setattr(agent_model_catalog, 'create_model_config_from_record', Mock(return_value='selected'))
    monkeypatch.setattr(agent_model_catalog, 'get_bound_model', Mock(return_value=record))
    monkeypatch.setattr(agent_model_catalog, 'get_config_snapshot', Mock(return_value={'LLM_INCLUDE_LOGPROBS': False}))
    monkeypatch.setattr(
        agent_model_catalog,
        '_resolved_model_config',
        Mock(side_effect=lambda row, snap, cite_name=None, extra_body=None: cite_name),
    )
    result = agent_model_catalog.load_agent_model_catalog('tenant')
    assert result == ['selected', 'main_model', 'sub_model']
    agent_model_catalog.create_model_config_from_record.assert_called_once_with(record)


def test_catalog_captures_aliases_from_the_same_version_seen_by_the_run(monkeypatch):
    record = {"model_id": 12, "profile_schema_version": 1, "display_name": "selected", "update_time": "catalog-revision"}
    default = {**record, "update_time": "newer-revision"}
    monkeypatch.setattr(agent_model_catalog, "get_model_records", Mock(return_value=[record]))
    fetch_default = Mock(return_value=default)
    monkeypatch.setattr(agent_model_catalog, "get_bound_model", fetch_default)
    monkeypatch.setattr(agent_model_catalog, "get_config_snapshot", Mock(return_value={}))
    monkeypatch.setattr(agent_model_catalog, "create_model_config_from_record", Mock(return_value=SimpleNamespace(cite_name="selected")))
    restore = Mock(return_value=object())
    monkeypatch.setattr(agent_model_catalog, "restore_model_snapshot", restore)
    monkeypatch.setattr(agent_model_catalog, "_resolved_model_config",
                        lambda row, snapshot, *, cite_name, extra_body: SimpleNamespace(cite_name=cite_name))
    versions = {}

    models = agent_model_catalog.load_agent_model_catalog("tenant", versions=versions)

    assert [item.cite_name for item in models] == ["selected", "main_model", "sub_model"]
    assert versions == dict.fromkeys(["selected", "main_model", "sub_model"], (12, "catalog-revision"))
    restore.assert_called_once_with(record, "tenant")
    fetch_default.assert_called_once_with("tenant", "llm")


def test_catalog_rejects_missing_tenant_before_reading_any_rows(monkeypatch):
    read = Mock(side_effect=AssertionError("an empty tenant must not read the model catalog"))
    monkeypatch.setattr(agent_model_catalog, "get_model_records", read)
    with pytest.raises(ValueError, match="A tenant is required"):
        agent_model_catalog.load_agent_model_catalog("")
    read.assert_not_called()


def test_root_preferences_use_original_outlet_then_agent_values_without_mutating_children(monkeypatch):
    merge = Mock(return_value=SimpleNamespace(parameter_values={'temperature': 0}))
    parameters = ModuleType('management.services.agent.preparation.model_parameters')
    parameters.merge_runtime_model_parameters = merge
    monkeypatch.setitem(sys.modules, parameters.__name__, parameters)
    preferences = ModuleType('management.services.conversation.model_preferences')
    preferences.merge_model_preferences = Mock(side_effect=AssertionError('must use all explicit layers'))
    monkeypatch.setitem(sys.modules, preferences.__name__, preferences)
    original, active = object(), SimpleNamespace(outlet_id=12)
    root = SimpleNamespace(cite_name='root', resolved_profile=active, default_output_reserve_tokens=256)
    copy = SimpleNamespace(cite_name='private')
    root.model_copy = Mock(return_value=copy)
    child = SimpleNamespace(cite_name='child', resolved_profile=active)
    models, config = [root, child], SimpleNamespace(model_name='root')
    run_preparation.apply_root_model_preferences(models, config, {'12': {'temperature': 0}},
        outlet_profiles={12: original}, agent_overrides={'12': {'top_p': 0.8}})
    merge.assert_called_once_with(original, {'top_p': 0.8}, {'temperature': 0})
    assert models == [root, child, copy] and config.model_name == 'private'
    assert child.resolved_profile is active and root.resolved_profile is active
    assert 'default_output_reserve_tokens' not in root.model_copy.call_args.kwargs['update']


@pytest.mark.asyncio
async def test_run_captures_database_snapshot_and_validates_output_before_config_assembly(monkeypatch, profile):
    class Prepared(RuntimeError):
        pass

    registry = ModuleType('nexent.core.model_service.registry')
    registry.model_service_references = lambda: REGISTRY
    monkeypatch.setitem(sys.modules, registry.__name__, registry)
    preferences = ModuleType('management.services.conversation.model_preferences')
    preferences.merge_model_preferences = Mock(return_value=SimpleNamespace(parameter_values={'temperature': 0.4}))
    monkeypatch.setitem(sys.modules, preferences.__name__, preferences)
    selected = SimpleNamespace(cite_name='selected', resolved_profile=profile)
    monkeypatch.setattr(run_preparation, '_ensure_agent_reasoning_snapshot', Mock())
    monkeypatch.setattr(run_preparation, 'join_minio_file_description_to_query', AsyncMock(return_value='processed'))
    catalog = Mock(return_value=[selected])
    monkeypatch.setattr(run_preparation, 'load_agent_model_catalog', catalog)
    dispatch = AsyncMock(wraps=run_preparation.run_blocking)
    monkeypatch.setattr(run_preparation, 'run_blocking', dispatch)
    monkeypatch.setattr(run_preparation, 'search_agent_info_by_agent_id', Mock(return_value={'model_ids': [12]}))
    prepare = AsyncMock(side_effect=Prepared())
    monkeypatch.setattr(run_preparation, 'create_agent_config', prepare)
    before = profile.model_dump()
    with pytest.raises(Prepared):
        await run_preparation.create_agent_run_info(agent_id=1, minio_files=[], query='input', history=[],
            user_id='user', tenant_id='tenant-one', language='en', is_debug=True,
            model_parameter_preferences={'12': {'temperature': 0.4}})
    dispatch.assert_awaited_once_with('agent-model-catalog', catalog, 'tenant-one', versions={})
    catalog.assert_called_once_with('tenant-one', versions={})
    kwargs = prepare.call_args.kwargs
    assert 'runtime_output_tokens' not in kwargs
    assert kwargs['runtime_model_records'][12]['model_name'] == 'Exact/Model'
    assert kwargs['runtime_model_records'][12]['tenant_id'] == 'tenant-one'
    assert 'api_key' not in kwargs['runtime_model_records'][12]
    preferences.merge_model_preferences.assert_not_called()
    assert profile.model_dump() == before


@pytest.mark.parametrize("preferences", [{}, {"99": {"temperature": 0}}])
def test_missing_preferences_leave_model_identity_unchanged(monkeypatch, preferences):
    service = ModuleType('management.services.conversation.model_preferences')
    service.merge_model_preferences = Mock(side_effect=AssertionError('no matching preference'))
    monkeypatch.setitem(sys.modules, service.__name__, service)
    root = SimpleNamespace(cite_name='root', resolved_profile=SimpleNamespace(outlet_id=12))
    models = [root]
    config = SimpleNamespace(model_name='root')
    run_preparation.apply_root_model_preferences(models, config, preferences)
    assert models == [root] and config.model_name == 'root'


def test_saved_profile_preferences_work_without_original_catalog_lookup(monkeypatch):
    service = ModuleType('management.services.conversation.model_preferences')
    resolved = SimpleNamespace(parameter_values={'max_output_tokens': 512})
    service.merge_model_preferences = Mock(return_value=resolved)
    monkeypatch.setitem(sys.modules, service.__name__, service)
    profile = SimpleNamespace(outlet_id=12)
    root = SimpleNamespace(cite_name='root', resolved_profile=profile, default_output_reserve_tokens=256)
    copied = SimpleNamespace(cite_name='private')
    root.model_copy = Mock(return_value=copied)
    models = [SimpleNamespace(cite_name='child', resolved_profile=None), root]
    config = SimpleNamespace(model_name='root')
    run_preparation.apply_root_model_preferences(models, config, {'12': {'temperature': 0}})
    service.merge_model_preferences.assert_called_once_with(profile, {'temperature': 0})
    assert models[-1] is copied and config.model_name == 'private'
    assert 'default_output_reserve_tokens' not in root.model_copy.call_args.kwargs['update']


@pytest.mark.asyncio
async def test_failed_default_does_not_supply_legacy_aliases(monkeypatch):
    selected = {"model_id": 12, "profile_schema_version": 1}
    monkeypatch.setattr(agent_model_catalog, "get_model_records", Mock(return_value=[selected]))
    monkeypatch.setattr(agent_model_catalog, "create_model_config_from_record", Mock(return_value="selected"))
    monkeypatch.setattr(agent_model_catalog, "get_bound_model", Mock(return_value={"model_id": 99, "profile_schema_version": None}))
    monkeypatch.setattr(agent_model_catalog, "get_config_snapshot", Mock(return_value={"LLM_INCLUDE_LOGPROBS": False}))
    restore = Mock(side_effect=AssertionError("failed default must not be restored"))
    monkeypatch.setattr(agent_model_catalog, "restore_model_snapshot", restore)
    assert agent_model_catalog.load_agent_model_catalog("tenant") == ["selected"]
    restore.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("explicit", [False, True])
@pytest.mark.parametrize("display_name,expected_name", [("厨师助手", "厨师助手"), ("  ", "agent"), (None, "agent")])
async def test_missing_selected_snapshot_raises_domain_error_during_actual_config_compilation(
    monkeypatch, explicit, display_name, expected_name,
):
    from contracts.errors.exceptions import RunModelControlsError

    monkeypatch.setattr(compiler, "search_agent_info_by_agent_id", Mock(
        return_value={"name": "agent", "display_name": display_name, "description": "", "model_ids": [123]},
    ))
    monkeypatch.setattr(compiler, "query_sub_agent_relations", Mock(return_value=[]))
    monkeypatch.setattr(compiler, "_get_external_a2a_agents", Mock(return_value=[]))
    monkeypatch.setattr(compiler, "create_tool_config_list", AsyncMock(return_value=[]))
    monkeypatch.setattr(compiler, "_get_skill_script_tools", Mock(return_value=[]))
    monkeypatch.setattr(compiler, "_get_skills_for_template", Mock(return_value=[]))
    monkeypatch.setattr(compiler, "is_model_available", Mock(return_value=True))
    monkeypatch.setattr(compiler, "get_config_snapshot",
                        Mock(return_value={"RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS": 120}))
    model_lookup = Mock(return_value={"model_id": 123, "display_name": "live-only"})
    monkeypatch.setattr(compiler, "get_model_by_model_id", model_lookup)

    with pytest.raises(RunModelControlsError) as caught:
        await compiler.create_agent_config(
            agent_id=7, tenant_id="tenant", user_id="actor", allow_memory_search=False,
            portable_evaluation=True, override_model_id=123 if explicit else None, runtime_model_records={},
        )

    assert caught.value.code == "model_not_available"
    assert caught.value.to_detail() == {
        "code": "model_not_available",
        "details": {"agent_id": 7, "agent_name": expected_name, "version_no": 0},
    }
    if explicit:
        model_lookup.assert_not_called()
    else:
        model_lookup.assert_called_once_with(123, tenant_id="tenant")
