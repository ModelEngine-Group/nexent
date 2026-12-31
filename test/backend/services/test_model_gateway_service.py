# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Test the SDK model adapter factory and context construction."""

from nexent.core.model_service.adapters import factory as model_adapter
from test.common.contract_stubs import install_business_constant_stubs
import os
import sys
from unittest import mock

import pytest

# Dynamically determine the backend path
current_dir = os.path.dirname(os.path.abspath(__file__))
backend_dir = os.path.abspath(os.path.join(current_dir, "../../../backend"))
sys.path.append(backend_dir)


class MockModule(mock.MagicMock):
    @classmethod
    def __getattr__(cls, key):
        return mock.MagicMock()  # Return a regular MagicMock instead of a new MockModule


# Mock required heavy modules before any import of the service occurs.
sys.modules['database'] = MockModule()
sys.modules['infrastructure.rdb.model_records'] = MockModule()
sys.modules['utils'] = MockModule()
sys.modules['management.services.configuration.tenant.settings'] = MockModule()
sys.modules['consts'] = MockModule()
consts_const_module = MockModule()
consts_const_module.MODEL_CONFIG_MAPPING = {"vlm": "vlm_config_key", "vlm3": "vlm3_config_key", "llm": "llm_config_key", "embedding": "embedding_config_key"}
sys.modules['contracts.constants.environment'] = consts_const_module
install_business_constant_stubs(consts_const_module)

from nexent import MessageObserver
from nexent.core.gateway import ModelContext, VLMContext

from nexent.core.model_service.adapters import factory as bridge

# _normalize_factory


VOLC_CN = "\u706b\u5c71\u5f15\u64ce"  # volcengine CN alias
ALI_CN = "\u963f\u91cc\u4e91"  # alibaba CN alias


def test_normalize_factory_volc_aliases():
    with mock.patch.object(bridge, "get_registry") as mock_get_registry:
        mock_get_registry.return_value.has.return_value = True
        for raw in ("volc", "volcano", "volcengine", VOLC_CN, "  VOLC  "):
            assert bridge._normalize_factory(raw, "vlm") == "volc"
        for raw in ("ali", "alibaba", ALI_CN):
            assert bridge._normalize_factory(raw, "vlm") == "ali"
        assert bridge._normalize_factory("dashscope", "vlm") == "dashscope"


def test_normalize_factory_unknown_falls_back_to_modality_default():
    with mock.patch.object(bridge, "get_registry") as mock_get_registry:
        registry = mock_get_registry.return_value
        registry.has.return_value = False
        assert bridge._normalize_factory("", "llm") == "openai"
        assert bridge._normalize_factory(None, "llm") == "openai"
        assert bridge._normalize_factory("unknown", "llm") == "openai"
        assert bridge._normalize_factory("", "embedding") == "openai"
        assert bridge._normalize_factory("", "multi_embedding") == "jina"


def test_normalize_factory_registered_factory_passthrough():
    with mock.patch.object(bridge, "get_registry") as mock_get_registry:
        mock_get_registry.return_value.has.return_value = True
        assert bridge._normalize_factory("tokenpony", "llm") == "tokenpony"


# _coalesce


def test_coalesce_returns_first_non_none():
    assert bridge._coalesce(None, None, 3) == 3
    assert bridge._coalesce(None, "x") == "x"
    assert bridge._coalesce(None, None) is None


def test_coalesce_preserves_falsy_values():
    assert bridge._coalesce(0, 1) == 0
    assert bridge._coalesce(False, True) is False


def test_custom_extra_body_preserves_json_value_types():
    custom = {
        "top_k": 20,
        "stop": ["END", "STOP"],
        "response_format": {"type": "json_object"},
        "enabled": True,
        "nullable": None,
    }

    assert bridge._custom_extra_body({"__custom__": custom}) == custom


# _config_to_context


def test_config_to_context_vlm_full_override():
    observer = mock.MagicMock()
    cfg = {
        "model_factory": "openai",
        "base_url": "https://api.openai.com/v1",
        "api_key": "sk-test",
        "ssl_verify": False,
        "display_name": "GPT-4o",
        "timeout_seconds": 9.5,
        "temperature": 0,
        "top_p": 0,
        "max_output_tokens": 128,
        "frequency_penalty": 0.4,
        "extra_body": {"max_completion_tokens": 200},
        "max_tokens": 64,
    }
    with mock.patch.object(bridge, "get_registry") as mock_get_registry:
        mock_get_registry.return_value.has.return_value = True
        ctx = bridge._config_to_context(
            cfg,
            "vlm",
            "vlm",
            "tenant-1",
            model_name="gpt-4o",
            capabilities={"video": False},
            observer=observer,
        )

    assert isinstance(ctx, VLMContext)
    assert ctx.model_name == "gpt-4o"
    assert ctx.base_url == "https://api.openai.com/v1"
    assert ctx.api_key == "sk-test"
    assert ctx.modality == "vlm"
    assert ctx.factory == "openai"
    assert ctx.tenant_id == "tenant-1"
    assert ctx.slot == "vlm"
    assert ctx.ssl_verify is False
    assert ctx.observer is observer
    assert ctx.display_name == "GPT-4o"
    assert ctx.timeout_seconds == 9.5
    assert ctx.temperature == 0
    assert ctx.top_p == 0
    assert ctx.max_output_tokens == 128
    assert ctx.frequency_penalty == 0.4
    assert ctx.extra_body == {"max_completion_tokens": 200}
    assert ctx.max_tokens == 64
    assert ctx.capabilities == {"video": False}


def test_config_to_context_cfg_none_uses_defaults_and_observer():
    with mock.patch.object(bridge, "get_registry") as mock_get_registry,             mock.patch.object(bridge, "_record_name", return_value="repo/model"):
        mock_get_registry.return_value.has.return_value = False
        ctx = bridge._config_to_context(None, "vlm", "vlm", None)

    assert ctx.model_name == "repo/model"
    assert ctx.factory == "openai"
    assert ctx.base_url == ""
    assert ctx.api_key == ""
    assert ctx.ssl_verify is True
    assert isinstance(ctx.observer, MessageObserver)


def test_config_to_context_vlm4_defaults_audio_only_caps():
    """vlm4 (audio understanding) slot derives audio-only capabilities by default."""
    observer = mock.MagicMock()
    cfg = {
        "model_factory": "modelengine",
        "base_url": "https://api.example.com/v1",
        "api_key": "sk-test",
        "display_name": "ASR Model",
    }
    with mock.patch.object(bridge, "get_registry") as mock_get_registry:
        mock_get_registry.return_value.has.return_value = True
        ctx = bridge._config_to_context(
            cfg,
            "vlm",
            "vlm4",
            "tenant-1",
            model_name="asr-model",
            observer=observer,
        )

    assert isinstance(ctx, VLMContext)
    assert ctx.slot == "vlm4"
    assert ctx.capabilities == {"audio": True, "video": False, "image": False}


def test_config_to_context_vlm4_explicit_caps_override_default():
    """Explicit capabilities passed for vlm4 override the audio-only default."""
    observer = mock.MagicMock()
    cfg = {
        "model_factory": "modelengine",
        "base_url": "https://api.example.com/v1",
        "api_key": "sk-test",
    }
    with mock.patch.object(bridge, "get_registry") as mock_get_registry:
        mock_get_registry.return_value.has.return_value = True
        ctx = bridge._config_to_context(
            cfg,
            "vlm",
            "vlm4",
            "tenant-1",
            model_name="omni-model",
            capabilities={"audio": True, "video": True, "image": True},
            observer=observer,
        )

    assert ctx.capabilities == {"audio": True, "video": True, "image": True}


def test_config_to_context_unknown_modality_raises():
    with mock.patch.object(bridge, "get_registry") as mock_get_registry:
        mock_get_registry.return_value.has.return_value = False
        with pytest.raises(ValueError, match="Unknown modality: foo"):
            bridge._config_to_context({}, "foo", "slot", None)


# Gateway / registry delegation


def test_get_adapter_from_config_delegates_to_gateway():
    gateway = mock.MagicMock()
    gateway.get_adapter.return_value = "adapter"
    with mock.patch.object(bridge, "get_gateway", return_value=gateway):
        result = bridge.get_adapter_from_config({"model_factory": "openai"}, "vlm", "vlm", "t1", temperature=0)

    assert result == "adapter"
    gateway.get_adapter.assert_called_once()
    ctx = gateway.get_adapter.call_args.args[0]
    assert isinstance(ctx, VLMContext)
    assert ctx.tenant_id == "t1"
    assert ctx.temperature == 0


def test_build_adapter_fresh_constructs_without_gateway_cache():
    dummy_class = mock.MagicMock()
    with mock.patch.object(bridge, "get_registry") as mock_get_registry:
        mock_get_registry.return_value.has.return_value = True
        mock_get_registry.return_value.resolve.return_value = dummy_class
        result = model_adapter.build_adapter_fresh({"model_factory": "openai"}, "vlm", "vlm", "t1")

    assert result == dummy_class.return_value
    dummy_class.assert_called_once()
    assert dummy_class.call_args.args[0].factory == "openai"



def test_get_adapter_from_config_rerank_builds_model_context():
    gateway = mock.MagicMock()
    gateway.get_adapter.return_value = "adapter"
    with mock.patch.object(bridge, "get_gateway", return_value=gateway):
        result = bridge.get_adapter_from_config(
            {"model_factory": "openai", "base_url": "u", "api_key": "k"},
            "rerank", "rerank", "t1",
        )

    assert result == "adapter"
    ctx = gateway.get_adapter.call_args.args[0]
    assert isinstance(ctx, ModelContext)
    assert ctx.modality == "rerank"
    assert ctx.factory == "openai"
    assert ctx.tenant_id == "t1"


# _fetch_slot_config


def _user_cfg(**overrides):
    cfg = {
        "model_factory": "openai",
        "base_url": "https://x/v1",
        "api_key": "k",
        "model_type": "llm",
        "temperature": 0.7,
        "top_p": 0.9,
        "max_output_tokens": 128,
        "frequency_penalty": 0.1,
        "extra_body": {"a": 1},
        "max_tokens": 2048,
        "truncation_strategy": "end",
        "display_name": "dn",
        "timeout_seconds": 9.0,
    }
    cfg.update(overrides)
    return cfg


def test_config_to_context_llm_branch():
    with mock.patch.object(bridge, "_record_name", return_value="cfg-name"):
        ctx = bridge._config_to_context(_user_cfg(), "llm", "llm", "t1", temperature=0.2)
    assert isinstance(ctx, bridge.LLMContext)
    assert ctx.model_name == "cfg-name"
    assert ctx.tenant_id == "t1"
    assert ctx.slot == "llm"
    assert ctx.temperature == 0.2  # per-call extras win over cfg
    assert ctx.top_p == 0.9
    assert ctx.stream is None
    assert ctx.max_output_tokens == 128
    assert ctx.frequency_penalty == 0.1
    assert ctx.extra_body == {"a": 1}
    assert ctx.display_name == "dn"
    assert ctx.timeout_seconds == 9.0


def test_config_to_context_llm_long_context_branch():
    ctx = bridge._config_to_context(
        _user_cfg(), "llm_long_context", "llm", None, model_name="m"
    )
    assert isinstance(ctx, bridge.LongContextLLMContext)
    assert ctx.max_tokens == 2048
    assert ctx.truncation_strategy == "end"


def test_config_to_context_embedding_branch():
    ctx = bridge._config_to_context(
        _user_cfg(
            max_tokens=512,
            extra_params={
                "__custom__": {
                    "dimensions": 256,
                    "metadata": {"tenant": "demo"},
                }
            },
            extra_body={},
        ),
        "embedding",
        "embedding",
        None,
        model_name="m",
    )
    assert isinstance(ctx, bridge.EmbeddingContext)
    assert ctx.embedding_dim == 512
    assert ctx.model_type == "llm"
    assert ctx.extra_body == {
        "dimensions": 256,
        "metadata": {"tenant": "demo"},
    }


def test_config_to_context_embedding_default_dim():
    cfg = _user_cfg()
    cfg.pop("max_tokens")
    ctx = bridge._config_to_context(cfg, "embedding", "embedding", None, model_name="m")
    assert ctx.embedding_dim == 1024


def test_config_to_context_multi_embedding_branch():
    ctx = bridge._config_to_context(
        _user_cfg(), "multi_embedding", "multiEmbedding", None, model_name="m"
    )
    assert isinstance(ctx, bridge.EmbeddingContext)
    assert ctx.embedding_dim == 2048
    assert ctx.factory == "jina"  # openai has no multi_embedding adapter


# ---- convenience wrappers
