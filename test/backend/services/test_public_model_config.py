# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Public configuration must retain display fields without exporting credentials."""

import copy
import importlib.util
import json
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from management.services.configuration.tenant.public_models import build_public_model_config


def complete_immediate(coroutine):
    """The config coroutines contain no awaits; fail if they start yielding."""
    try:
        with pytest.raises(StopIteration) as completed:
            coroutine.send(None)
        return completed.value.value
    finally:
        coroutine.close()


@pytest.fixture
def config_service(monkeypatch):
    """Control service collaborators without replacing public configuration serialization."""
    manager = MagicMock()
    boundaries = {
        "contracts.constants.environment": {"MODEL_ENGINE_ENABLED": False},
        "management.db.model.repository": {
            "get_model_id_by_display_name": MagicMock(), "get_model_records": MagicMock(return_value=[]),
        },
        "management.services.configuration.tenant.settings": {
            "tenant_config_manager": manager, "get_env_key": lambda key: key.upper(), "safe_value": str,
        },
        "management.services.model.names": {"get_model_name_from_config": lambda record: record.get("model_name", "")},
    }
    for name, values in boundaries.items():
        boundary = types.ModuleType(name)
        boundary.__dict__.update(values)
        monkeypatch.setitem(sys.modules, name, boundary)
    path = Path(__file__).resolve().parents[3] / "backend/management/services/configuration/tenant/service.py"
    spec = importlib.util.spec_from_file_location("isolated_public_config_service", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, manager


def test_load_config_never_returns_credentials_from_any_default_model(config_service):
    module, manager = config_service
    manager.get_app_config.return_value = ""
    original = {
        "model_id": 42, "model_name": "model", "model_type": "stt", "api_key": "load-api-secret",
        "access_token": "load-token-secret", "http_headers": {"Authorization": "load-header-secret"},
    }
    records = {
        config_key: {**copy.deepcopy(original), "model_type": "multi_embedding" if key == "multiEmbedding" else key}
        for key, config_key in module.MODEL_CONFIG_MAPPING.items()
    }
    manager.get_model_config.side_effect = lambda key, **kwargs: records[key]
    result = complete_immediate(module.load_config_impl("zh", "tenant"))
    wire = json.dumps(result)
    assert all(secret not in wire for secret in ("load-api-secret", "load-token-secret", "load-header-secret"))
    assert result["models"]
    for key, model in result["models"].items():
        assert model["apiConfig"]["hasApiKey"] is True
        if key in {"stt", "tts"}:
            assert model["hasAccessToken"] is True
        else:
            assert "accessToken" not in model
    assert all(record["api_key"] == "load-api-secret" for record in records.values())
    assert all(record["access_token"] == "load-token-secret" for record in records.values())


@pytest.mark.parametrize("token", [None, "", "replacement-token"])
def test_save_preserves_omitted_credentials_and_accepts_explicit_replacement(config_service, token):
    module, manager = config_service
    manager.load_config.return_value = {}
    voice = {"displayName": "voice"}
    if token is not None:
        voice["accessToken"] = token
    config = types.SimpleNamespace(model_dump=lambda **kwargs: {"models": {"stt": voice}})
    complete_immediate(module.save_config_impl(config, "tenant", "actor"))
    token_writes = [call.args for call in manager.set_single_config.call_args_list if call.args[2] == "STT_ACCESS_TOKEN"]
    assert token_writes == ([("actor", "tenant", "STT_ACCESS_TOKEN", token)] if token else [])


@pytest.mark.parametrize("model_type", [
    "llm", "embedding", "multi_embedding", "rerank", "vlm", "vlm2", "vlm3", "vlm4", "stt", "tts",
])
def test_model_credentials_never_appear_in_public_configuration(model_type):
    record = {
        "model_id": 42, "model_type": model_type, "display_name": "Display", "base_url": "https://model.invalid",
        "api_key": "synthetic-api-secret", "access_token": "synthetic-token-secret",
        "http_headers": {"Authorization": "synthetic-header-secret"}, "max_tokens": 1024,
        "model_factory": "factory", "model_appid": "app-id",
    }
    original = copy.deepcopy(record)
    result = build_public_model_config(record, "model-name")
    wire = json.dumps(result)
    assert all(secret not in wire for secret in (
        "synthetic-api-secret", "synthetic-token-secret", "synthetic-header-secret",
    ))
    assert result["id"] == 42 and result["name"] == "model-name"
    assert result["apiConfig"] == {"apiKey": "", "hasApiKey": True, "modelUrl": "https://model.invalid"}
    assert record == original
    if "embedding" in model_type:
        assert result["dimension"] == 1024
    if model_type in {"stt", "tts"}:
        assert result["accessToken"] == "" and result["hasAccessToken"] is True
        assert result["modelAppid"] == "app-id" and result["modelFactory"] == "factory"


@pytest.mark.parametrize("credential", [None, ""])
def test_missing_credentials_report_false(credential):
    result = build_public_model_config({"model_type": "stt", "api_key": credential, "access_token": credential})
    assert result["apiConfig"]["hasApiKey"] is False
    assert result["hasAccessToken"] is False


def test_empty_model_retains_compatible_shape():
    assert build_public_model_config({}) == {
        "id": None, "name": "", "displayName": "",
        "apiConfig": {"apiKey": "", "hasApiKey": False, "modelUrl": ""},
    }
