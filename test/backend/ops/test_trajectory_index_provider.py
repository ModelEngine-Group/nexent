# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""The host owns provider selection, candidate validation and worker lifetime."""

import sys
from datetime import UTC, datetime
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from ops.services.trajectory import dependencies, index_providers, replication

from infrastructure.trajectory_index.base import (
    IndexUnavailable,
    StepDocument,
    StepIndex,
    StepKey,
)


def settings(**patch):
    values = {
        "TRAJECTORY_STEP_SEARCH_ENABLED": True,
        "TRAJECTORY_STEP_INDEX_BACKEND": "postgresql",
        "TRAJECTORY_STEP_INDEX_URL": None,
        "TRAJECTORY_STEP_INDEX_API_KEY": None,
        "TRAJECTORY_STEP_INDEX_NAME": "nexent-trajectory-steps-v1",
        "ES_HOST": "http://existing:9200",
        "ES_API_KEY": "existing-private-key",
    }
    return SimpleNamespace(**{**values, **patch})


@pytest.mark.parametrize(
    "options", [{}, {"TRAJECTORY_STEP_INDEX_BACKEND": "es", "TRAJECTORY_STEP_SEARCH_ENABLED": False}]
)
def test_default_and_disabled_paths_do_not_open_external_clients(mocker, options):
    client = mocker.patch("elasticsearch.Elasticsearch")
    assert index_providers.create_step_index(settings(**options)) is None
    client.assert_not_called()


@pytest.mark.parametrize(
    "url,key,expected",
    [
        (None, None, "existing-private-key"),
        ("https://separate.example", None, None),
        ("https://separate.example", "separate-key", "separate-key"),
    ],
)
def test_es_does_not_forward_shared_credentials_to_an_override(mocker, url, key, expected):
    client = mocker.patch("elasticsearch.Elasticsearch")
    config = settings(
        TRAJECTORY_STEP_INDEX_BACKEND="elasticsearch", TRAJECTORY_STEP_INDEX_URL=url, TRAJECTORY_STEP_INDEX_API_KEY=key
    )
    index = index_providers.create_step_index(config)
    assert isinstance(index, StepIndex)
    assert client.call_args.args[0] == (url or config.ES_HOST)
    assert client.call_args.kwargs["api_key"] == expected
    assert client.call_args.kwargs["max_retries"] == 0


def test_only_an_explicitly_installed_plugin_can_receive_its_settings(mocker):
    index = Mock(spec=StepIndex)
    factory = Mock(return_value=index)
    entry = SimpleNamespace(load=lambda: factory)
    plugins = mocker.patch.object(index_providers, "entry_points", return_value=[entry])
    cfg = settings(
        TRAJECTORY_STEP_INDEX_BACKEND="example",
        TRAJECTORY_STEP_INDEX_URL="https://partner.example",
        TRAJECTORY_STEP_INDEX_API_KEY="private",
    )
    assert index_providers.create_step_index(cfg) is index
    plugins.assert_called_once_with(group="nexent.trajectory_step_indexes", name="example")
    (options,) = factory.call_args.args
    assert options.api_key == "private" and "private" not in repr(options)
    assert options.url == "https://partner.example"
    plugins.return_value = []
    with pytest.raises(ValueError):
        index_providers.create_step_index(cfg)
    plugins.return_value = [entry, entry]
    with pytest.raises(ValueError):
        index_providers.create_step_index(cfg)


def test_discover_installed_entry_point_and_reject_incomplete_adapter(tmp_path, monkeypatch):
    dist = tmp_path / "sample_trajectory_provider-1.0.dist-info"
    dist.mkdir()
    (dist / "METADATA").write_text("Name: sample-trajectory-provider\nVersion: 1.0\n")
    (dist / "entry_points.txt").write_text(
        "[nexent.trajectory_step_indexes]\nsample-index = sample_trajectory_provider:build\n"
    )
    module = ModuleType("sample_trajectory_provider")
    module.build = Mock(return_value=Mock(spec=StepIndex))
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.syspath_prepend(str(tmp_path))
    cfg = settings(TRAJECTORY_STEP_INDEX_BACKEND="sample-index")
    assert index_providers.create_step_index(cfg) is module.build.return_value
    options = module.build.call_args.args[0]
    assert options.url is None and options.api_key is None
    assert options.index_name == cfg.TRAJECTORY_STEP_INDEX_NAME

    incomplete = SimpleNamespace(close=Mock())
    module.build.return_value = incomplete
    with pytest.raises(TypeError, match="Invalid trajectory step index provider"):
        index_providers.create_step_index(cfg)
    incomplete.close.assert_called_once()


def test_share_one_client_and_close_once_after_shutdown(mocker):
    provider = Mock(spec=StepIndex)
    factory = mocker.patch.object(dependencies, "create_step_index", return_value=provider)
    mocker.patch.object(dependencies, "_step_index", None)
    mocker.patch.object(dependencies, "_cache_client", None)
    mocker.patch.object(dependencies, "_service", None)
    assert dependencies.get_step_index() is dependencies.get_step_index() is provider
    factory.assert_called_once()
    dependencies.reset_service()
    dependencies.reset_service()
    provider.close.assert_called_once()


def test_worker_acknowledges_only_searchable_writes_for_one_generation(mocker, caplog):
    provider = Mock(spec=StepIndex)
    provider.generation.return_value = "current"
    key = StepKey("alpha", str(uuid4()), str(uuid4()))
    work = SimpleNamespace(key=key, removing=False)
    claim = mocker.patch.object(replication, "claim", return_value=[work])
    docs = [StepDocument("s", 42, 0, "lookup", datetime.now(UTC), True, "success", False, None, None, None)]
    mocker.patch.object(replication, "documents", return_value=docs)
    finish = mocker.patch.object(replication, "finish")
    release = mocker.patch.object(replication, "release")
    worker = replication.StepReplicaWorker(provider)
    provider.upsert.side_effect = IndexUnavailable("sensitive")
    worker.tick()
    finish.assert_not_called()
    release.assert_called_once_with(work)
    assert "sensitive" not in caplog.text
    provider.upsert.side_effect = None
    provider.generation.side_effect = ["current", "changed"]
    worker.tick()
    finish.assert_not_called()
    provider.generation.side_effect = None
    replication.documents.return_value = []
    worker.tick()
    finish.assert_not_called()
    replication.documents.return_value = docs
    worker.tick()
    provider.upsert.assert_called_with(key, docs)
    finish.assert_called_once_with(work)
    finish.reset_mock()
    work.removing = True
    worker.tick()
    provider.delete.assert_called_once_with(key)
    finish.assert_called_once_with(work)
    worker.request_stop()
    claim.reset_mock()
    worker.tick()
    claim.assert_not_called()
