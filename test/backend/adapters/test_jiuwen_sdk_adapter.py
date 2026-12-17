# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for ``adapters.jiuwen_sdk_adapter``.

The adapter module has heavy module-level side effects (installing a
``sys.meta_path`` finder, stubbing missing optional dependencies, then doing
``from openjiuwen.dev_tools.tune.base import Case, EvaluatedCase``).  We
pre-stub the ``openjiuwen`` package tree so the module body executes
successfully even when the real SDK is missing; the actual SDK surface used
at runtime is mocked per test through ``mocker``.
"""

import asyncio
import importlib
import os
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock, patch, PropertyMock

import pytest


_REPO_ROOT = Path(__file__).resolve().parents[3]
_BACKEND_DIR = _REPO_ROOT / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


# ---------------------------------------------------------------------------
# openjiuwen stub tree — must exist before the adapter module body runs.
# The module imports ``from openjiuwen.dev_tools.tune.base import Case,
# EvaluatedCase`` at module load, so we register a real package with a fake
# ``__path__`` and a populated ``base`` submodule.  The fake path is not on
# disk: it only needs to satisfy attribute lookups inside the module.
# ---------------------------------------------------------------------------
_FAKE_OJ_ROOT = os.path.join(str(_BACKEND_DIR), "_fake_openjiuwen_root")


def _ensure_openjiuwen_stub(force: bool = False):
    """Install a structurally-valid ``openjiuwen`` stub into ``sys.modules``.

    The adapter lazily imports ``openjiuwen`` submodules inside
    ``_lazy_import_jiuwen``.  We register each level of those paths as a real
    package whose ``__path__`` points at a non-existent directory — the
    directory never needs to exist because we only ever resolve modules by
    name, not by file lookup.  Additional submodules the adapter references
    at runtime (LLM helpers, metrics, etc.) are registered lazily by tests.

    ``force=True`` rebuilds the stub tree even if it already exists, which
    the fixture uses to undo monkey-patches installed by individual tests.
    """
    if not force:
        existing = sys.modules.get("openjiuwen")
        if existing is not None and getattr(existing, "__path__", None):
            return

    oj = types.ModuleType("openjiuwen")
    oj.__path__ = [_FAKE_OJ_ROOT]
    sys.modules["openjiuwen"] = oj

    for pkg in (
        "openjiuwen.core",
        "openjiuwen.core.foundation",
        "openjiuwen.core.foundation.llm",
        "openjiuwen.core.foundation.llm.schema",
        "openjiuwen.core.foundation.llm.model_clients",
        "openjiuwen.dev_tools",
        "openjiuwen.dev_tools.tune",
        "openjiuwen.dev_tools.prompt_builder",
        "openjiuwen.dev_tools.prompt_builder.builder",
        "openjiuwen.agent_evolving",
        "openjiuwen.agent_evolving.evaluator",
        "openjiuwen.agent_evolving.evaluator.metrics",
        "openjiuwen.agent_evolving.utils",
    ):
        mod = types.ModuleType(pkg)
        mod.__path__ = [_FAKE_OJ_ROOT]
        sys.modules[pkg] = mod
        # Mirror onto the parent so ``openjiuwen.core.foundation`` attribute
        # lookups (the bypasser's ``__getattr__`` path) succeed.
        parent_name, _, child = pkg.rpartition(".")
        parent = sys.modules[parent_name]
        setattr(parent, child, mod)

    base = types.ModuleType("openjiuwen.dev_tools.tune.base")

    class _StubCase:
        def __init__(self, inputs=None, label=None):
            self.inputs = inputs
            self.label = label

    class _StubEvaluatedCase:
        def __init__(self, case=None, answer=None, score=0.0, reason=""):
            self.case = case
            self.answer = answer
            self.score = score
            self.reason = reason

    base.Case = _StubCase
    base.EvaluatedCase = _StubEvaluatedCase
    sys.modules["openjiuwen.dev_tools.tune.base"] = base
    sys.modules["openjiuwen.dev_tools.tune"].base = base


_ensure_openjiuwen_stub()


# ---------------------------------------------------------------------------
# Adapter import.  Force a fresh load so the module's module-level side
# effects run against our stubs.  Reload via importlib so the test can run
# multiple times inside the same pytest session without leaking state.
# ---------------------------------------------------------------------------
@pytest.fixture
def adapter_module(monkeypatch, request):
    """Import ``adapters.jiuwen_sdk_adapter`` fresh for each test.

    The module installs a meta-path finder and writes module-level stubs on
    first import.  Reloading between tests ensures we exercise the import-
    time code paths (which is exactly what Codecov should cover) and isolates
    patches per test.  The fixture also restores the openjiuwen stub tree
    after the test so deletions done by ``TestJiuwenSDKAdapterEnsure`` /
    ``TestLazyImportJiuwen`` don't leak into siblings.
    """
    # Snapshot of the stub-tree entries we manage.  We re-register them
    # before every test, even if the test deleted them.
    _ensure_openjiuwen_stub()
    monkeypatch.setattr("importlib.metadata.version", lambda name: getattr(request, "param", "0.1.19"))

    sys.modules.pop("adapters.jiuwen_sdk_adapter", None)
    import adapters.jiuwen_sdk_adapter as mod  # noqa: E402,WPS433

    yield mod

    sys.modules.pop("adapters.jiuwen_sdk_adapter", None)
    # Restore the openjiuwen stub tree so a previous test that monkey-
    # patched ``__import__`` to raise ImportError does not leave the package
    # missing for the next test.
    _ensure_openjiuwen_stub(force=True)


# ===========================================================================
# 4. run_async — event-loop handling for sync callers
# ===========================================================================


class TestRunAsync:
    def test_no_running_loop_uses_asyncio_run(self, adapter_module, monkeypatch):
        # ``asyncio.get_running_loop`` raises ``RuntimeError`` when there is
        # no loop, so ``run_async`` falls through to ``asyncio.run``.
        async def coro():
            return "done"

        captured = {}

        def fake_run(c):
            captured["called_with"] = c
            return "ran"

        monkeypatch.setattr(adapter_module.asyncio, "run", fake_run)
        result = adapter_module.run_async(coro())
        assert result == "ran"
        assert captured["called_with"] is not None


# ===========================================================================
# 5. build_jiuwen_model_configs — DB lookup + SSL/timeout fallback
# ===========================================================================


class TestBuildJiuwenModelConfigs:
    @pytest.fixture
    def fake_jiuwen_module(self, adapter_module, monkeypatch):
        """Replace ``_lazy_import_jiuwen`` with a stub that returns real classes.

        The helper is exercised via ``build_jiuwen_model_configs``, so we do
        not need a real openjiuwen schema implementation — just attribute
        access on the returned objects.  We use real classes with
        ``__init__`` so keyword arguments land on the instance and the test
        can assert on them.
        """
        class ModelRequestConfig:
            def __init__(self, **kwargs):
                self.__dict__.update(kwargs)

        class ModelClientConfig:
            def __init__(self, **kwargs):
                self.__dict__.update(kwargs)

        class ProviderType:
            OpenAI = "openai"

        def _lazy():
            return (
                ModelRequestConfig,
                ModelClientConfig,
                ProviderType,
                MagicMock(),
                MagicMock(),
                MagicMock(),
                MagicMock(),
                MagicMock(),
            )

        monkeypatch.setattr(adapter_module, "_lazy_import_jiuwen", _lazy)
        return ModelRequestConfig, ModelClientConfig

    def test_missing_model_raises_jiuwen_error(self, adapter_module, fake_jiuwen_module):
        from contracts.errors.capabilities import JiuwenSDKError

        # Give the ``database`` stub a ``__path__`` so that subsequent
        # ``from X import Y`` inside the stub's ``__init__`` resolves through
        # ``sys.modules`` rather than falling back to the filesystem and
        # pulling in the real module tree (which depends on boto3, etc.).
        _db_pkg = sys.modules.get("database")
        if _db_pkg is None:
            _db_pkg = types.ModuleType("database")
            sys.modules["database"] = _db_pkg
        _db_pkg.__path__ = [str(_BACKEND_DIR / "database")]

        stub = types.ModuleType("management.db.model.repository")
        stub.__path__ = [str(_BACKEND_DIR / "database")]
        sys.modules["management.db.model.repository"] = stub
        stub.get_model_by_model_id = lambda *a, **kw: None

        # ``from management.services.model.names import get_model_name_from_config`` is
        # imported inside ``build_jiuwen_model_configs``.  Pre-register it so
        # the real module (and its database chain) is never touched.
        utils_stub = types.ModuleType("management.services.model.names")
        utils_stub.get_model_name_from_config = lambda cfg: "m"
        sys.modules["management.services.model.names"] = utils_stub

        with pytest.raises(JiuwenSDKError, match="not found"):
            adapter_module.build_jiuwen_model_configs(1, "t1")

    def test_default_api_base_and_timeout_when_missing(self, adapter_module, fake_jiuwen_module):
        sys.modules.setdefault(
            "management.db.model.repository",
            types.ModuleType("management.db.model.repository"),
        )
        sys.modules["management.db.model.repository"].get_model_by_model_id = lambda *a, **kw: {
            "api_key": "k",
            "base_url": "  ",  # blank -> default
            "model_name": "m",
            "model_type": "chat",
            # no timeout_seconds -> default
            "ssl_verify": True,
            # No ssl_cert -> the adapter forces verify_ssl off because it
            # has nothing to verify against.
        }
        sys.modules.setdefault(
            "management.services.model.names",
            types.ModuleType("management.services.model.names"),
        )
        sys.modules["management.services.model.names"].get_model_name_from_config = lambda cfg: "m"

        request, client = adapter_module.build_jiuwen_model_configs(1, "t1")
        # Default OpenAI base URL when base_url is blank.
        assert client.api_base == "https://api.openai.com/v1"
        # Default 120s timeout when not configured.
        assert client.timeout == 120.0
        # No cert means we cannot verify, so the adapter disables verification
        # even when the user asked for it.
        assert client.verify_ssl is False

    def test_custom_timeout_and_ssl_cert_propagate(self, adapter_module, fake_jiuwen_module):
        sys.modules.setdefault(
            "management.db.model.repository",
            types.ModuleType("management.db.model.repository"),
        )
        sys.modules["management.db.model.repository"].get_model_by_model_id = lambda *a, **kw: {
            "api_key": "k",
            "base_url": "https://x",
            "model_name": "m",
            "model_type": "chat",
            "timeout_seconds": 15,
            "ssl_verify": True,
            "ssl_cert": "/etc/ssl/cert.pem",
        }
        sys.modules.setdefault(
            "management.services.model.names",
            types.ModuleType("management.services.model.names"),
        )
        sys.modules["management.services.model.names"].get_model_name_from_config = lambda cfg: "m"

        request, client = adapter_module.build_jiuwen_model_configs(1, "t1")
        assert client.timeout == 15.0
        assert client.ssl_cert == "/etc/ssl/cert.pem"
        assert client.verify_ssl is True


# ===========================================================================
# 6. JiuwenSDKAdapter — public methods
# ===========================================================================


class TestJiuwenSDKAdapterEnsure:
    def test_ensure_available_imports_openjiuwen(self, adapter_module, monkeypatch):
        from contracts.errors.capabilities import JiuwenSDKError

        # The simplest way to simulate ``openjiuwen`` being uninstalled is
        # to delete the cached module so the ``import openjiuwen`` statement
        # inside ``_ensure_available`` re-runs and finds nothing.  We then
        # override ``__import__`` to make sure the rebuilt module entry
        # raises ImportError too.
        sys.modules.pop("openjiuwen", None)

        import builtins

        original_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "openjiuwen" or name.startswith("openjiuwen."):
                raise ImportError("simulated missing")
            return original_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)

        adapter = adapter_module.JiuwenSDKAdapter(model_id=1, tenant_id="t1")
        with pytest.raises(JiuwenSDKError, match="Jiuwen SDK 未安装"):
            adapter._ensure_available()


# ===========================================================================
# 7. evaluate_semantic_consistency — covers the LLM-as-judge happy paths
#    and a handful of error / edge cases without going near the real SDK.
# ===========================================================================


def _build_metric_mock(
    adapter_module,
    *,
    invoke_response_content,
    judge_payload,
    template_format_result=None,
):
    """Build a mocked LLM-as-judge metric that returns the given JSON.

    The adapter calls ``metric._template.format({...}).to_messages()`` and
    then ``metric._model.invoke(messages)``.  We register a stub
    ``llm_as_judge`` module on the openjiuwen stub tree, monkey-patch the
    adapter's import probe, and let the caller drive the result of
    ``parse_json_from_llm_response``.
    """
    llm_as_judge_mod = types.ModuleType(
        "openjiuwen.agent_evolving.evaluator.metrics.llm_as_judge"
    )
    metric_holder = {}

    def _factory(*_args, **kwargs):
        m = MagicMock()
        m._template.format.return_value.to_messages.return_value = (
            template_format_result if template_format_result is not None
            else [MagicMock(role="user", content="Q")]
        )
        invoke_result = MagicMock()
        invoke_result.content = invoke_response_content
        async def _invoke(*_args, **_kwargs):
            return invoke_result

        m._model.invoke = MagicMock(side_effect=_invoke)
        metric_holder["metric"] = m
        return m

    llm_as_judge_mod.LLMAsJudgeMetric = _factory
    sys.modules[
        "openjiuwen.agent_evolving.evaluator.metrics.llm_as_judge"
    ] = llm_as_judge_mod
    sys.modules[
        "openjiuwen.agent_evolving.evaluator.metrics"
    ].llm_as_judge = llm_as_judge_mod

    # ``from openjiuwen.agent_evolving.utils import TuneUtils`` is imported
    # inside the function; pre-register a stub ``utils`` module with the
    # helper.
    utils_mod = sys.modules.setdefault(
        "openjiuwen.agent_evolving.utils",
        types.ModuleType("openjiuwen.agent_evolving.utils"),
    )

    def _parse(_response):
        return judge_payload

    utils_mod.TuneUtils = types.SimpleNamespace(parse_json_from_llm_response=_parse)
    return metric_holder.get("metric")


def _patch_build_configs(adapter_module):
    """Replace ``build_jiuwen_model_configs`` so no DB calls fire."""
    rc = MagicMock()
    cc = MagicMock()
    adapter_module.build_jiuwen_model_configs = MagicMock(return_value=(rc, cc))
    return rc, cc


class TestEvaluateSemanticConsistency:
    def test_injected_judge_does_not_create_provider_client(self, adapter_module, monkeypatch):
        build = MagicMock(side_effect=AssertionError("Provider configuration must stay in Runtime"))
        monkeypatch.setattr(adapter_module, "build_jiuwen_model_configs", build)
        _build_metric_mock(adapter_module, invoke_response_content="", judge_payload={"result": True, "reason": "一致"})
        module = types.ModuleType("openjiuwen.agent_evolving.evaluator.templates")
        module.LLM_METRIC_TEMPLATE = MagicMock()
        message = types.SimpleNamespace(role="user", content="judge prompt")
        module.LLM_METRIC_TEMPLATE.format.return_value.format.return_value.to_messages.return_value = [message]
        monkeypatch.setitem(sys.modules, module.__name__, module)
        invoke = MagicMock(return_value='{"result": true, "reason": "一致"}')
        adapter = adapter_module.JiuwenSDKAdapter(model_id=1, tenant_id="t1")

        score, reason = adapter.evaluate_semantic_consistency(
            question="q", expected_answer="a", model_answer="b", judge_invoker=invoke,
        )

        assert (score, reason) == (1.0, "一致")
        invoke.assert_called_once_with([message])
        assert "judge prompt" in message.content
        build.assert_not_called()

    def test_result_missing_reason_falls_back_to_default_label(self, adapter_module):
        # No reason field -> the helper substitutes "通过" / "失败".
        _patch_build_configs(adapter_module)
        _build_metric_mock(
            adapter_module,
            invoke_response_content="raw",
            judge_payload={"result": "true"},
        )
        adapter = adapter_module.JiuwenSDKAdapter(model_id=1, tenant_id="t1")
        score, reason = adapter.evaluate_semantic_consistency(
            question="q", expected_answer="a", model_answer="b",
        )
        assert score == 1.0
        assert reason == "通过"

        # And the failing path falls back to "失败".
        _build_metric_mock(
            adapter_module,
            invoke_response_content="raw",
            judge_payload={"result": "false"},
        )
        score, reason = adapter.evaluate_semantic_consistency(
            question="q", expected_answer="a", model_answer="b",
        )
        assert score == 0.0
        assert reason == "失败"

    def test_non_dict_payload_raises(self, adapter_module):
        from contracts.errors.capabilities import JiuwenSDKError

        _patch_build_configs(adapter_module)
        _build_metric_mock(
            adapter_module,
            invoke_response_content="raw",
            judge_payload=["not", "a", "dict"],
        )
        adapter = adapter_module.JiuwenSDKAdapter(model_id=1, tenant_id="t1")
        with pytest.raises(JiuwenSDKError, match="not a JSON object"):
            adapter.evaluate_semantic_consistency(
                question="q", expected_answer="a", model_answer="b",
            )

    def test_dict_reason_is_unwrapped(self, adapter_module):
        # The SDK sometimes returns ``reason`` as a dict; we want the inner
        # ``reason`` field, otherwise fall back to empty.
        _patch_build_configs(adapter_module)
        _build_metric_mock(
            adapter_module,
            invoke_response_content="raw",
            judge_payload={"result": "false", "reason": {"reason": "嵌套"}},
        )
        adapter = adapter_module.JiuwenSDKAdapter(model_id=1, tenant_id="t1")
        _, reason = adapter.evaluate_semantic_consistency(
            question="q", expected_answer="a", model_answer="b",
        )
        assert reason == "嵌套"


# ===========================================================================
# 8. optimize / optimize_badcase — exercise the prompt-builder happy path
#    and the failure translation.
# ===========================================================================


def _patch_ensure_available(adapter_module):
    """Skip the openjiuwen import probe inside ``_ensure_available``."""
    adapter_module._ensure_available = lambda self: None


def _patch_lazy_builders(adapter_module, FeedbackPromptBuilder, BadCasePromptBuilder):
    def _lazy():
        return FeedbackPromptBuilder, BadCasePromptBuilder
    adapter_module._lazy_import_jiuwen_builders = _lazy


# ===========================================================================
# 9. Lazy import helper
# ===========================================================================


class TestLazyImportJiuwen:
    def test_missing_openjiuwen_raises_jiuwen_error(self, adapter_module, monkeypatch):
        from contracts.errors.capabilities import JiuwenSDKError

        # Force the import statement inside ``_lazy_import_jiuwen`` to raise
        # by overriding ``__import__`` for the duration of the call.  We
        # allow everything else through so unrelated side effects still
        # resolve.
        sys.modules.pop("openjiuwen", None)
        import builtins

        original_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "openjiuwen" or name.startswith("openjiuwen."):
                raise ImportError("simulated missing")
            return original_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)

        with pytest.raises(JiuwenSDKError, match="Jiuwen SDK 未安装"):
            adapter_module._lazy_import_jiuwen()

    def test_returns_jiuwen_symbols_when_available(
        self, adapter_module, monkeypatch,
    ):
        """Cover the success path: install stub modules for every
        ``openjiuwen...`` import referenced by ``_lazy_import_jiuwen`` so
        the function completes and returns the eight-tuple."""
        # The function imports several submodules; create stubs for each so
        # ``from <x> import <y>`` works.
        targets = {
            "openjiuwen.core.foundation.llm.schema.config": [
                "ModelRequestConfig", "ModelClientConfig", "ProviderType",
            ],
            "openjiuwen.dev_tools.prompt_builder.builder.feedback_prompt_builder": [
                "FeedbackPromptBuilder",
            ],
            "openjiuwen.dev_tools.prompt_builder.builder.badcase_prompt_builder": [
                "BadCasePromptBuilder",
            ],
            "openjiuwen.dev_tools.tune.base": ["Case", "EvaluatedCase"],
            "openjiuwen.agent_evolving.evaluator.metrics.llm_as_judge": [
                "LLMAsJudgeMetric",
            ],
        }
        for mod_name, attrs in targets.items():
            mod = types.ModuleType(mod_name)
            for a in attrs:
                setattr(mod, a, MagicMock())
            sys.modules[mod_name] = mod

        # ``openjiuwen`` itself must be present for the ``import openjiuwen`` line.
        sys.modules["openjiuwen"] = types.ModuleType("openjiuwen")

        result = adapter_module._lazy_import_jiuwen()
        assert len(result) == 8
        assert result[0] is sys.modules[
            "openjiuwen.core.foundation.llm.schema.config"
        ].ModelRequestConfig


# ===========================================================================
# 10. run_async — loop-is-running branch (nest_asyncio success)
# ===========================================================================


class TestRunAsyncLoopRunning:
    def test_running_loop_nest_asyncio_missing_falls_back_to_thread(
        self, adapter_module, monkeypatch,
    ):
        """When a loop is running and nest_asyncio is not installed,
        ``run_async`` spins up a ThreadPoolExecutor to run the coroutine."""
        async def coro():
            return "from-thread"

        mock_loop = MagicMock()
        mock_loop.is_running = lambda: True

        import builtins

        _orig_import = builtins.__import__

        def _import_raiser(name, *args, **kwargs):
            if name == "nest_asyncio" or name.startswith("nest_asyncio."):
                raise ImportError("simulated missing nest_asyncio")
            return _orig_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", _import_raiser)
        monkeypatch.setattr(adapter_module.asyncio, "get_running_loop", lambda: mock_loop)

        result = adapter_module.run_async(coro())

        assert result == "from-thread"


# ===========================================================================
# 11. evaluate_semantic_consistency — LLM invoke and TuneUtils error paths
# ===========================================================================


class TestEvaluateSemanticConsistencyLLMPath:
    def test_invoke_exception_raises_jiuwen_error(self, adapter_module):
        from contracts.errors.capabilities import JiuwenSDKError

        llm_as_judge_mod = types.ModuleType(
            "openjiuwen.agent_evolving.evaluator.metrics.llm_as_judge"
        )
        metric = MagicMock()

        class _UserMsg:
            def __init__(self, content):
                self.content = content
                self.role = "user"

        async def _invoke_fail(*_args, **_kwargs):
            raise RuntimeError("LLM call failed")

        # ``_template.format()`` is synchronous; it returns a mock whose
        # ``.to_messages()`` is called immediately.
        _formatted = MagicMock()
        _formatted.to_messages.return_value = [_UserMsg("original")]
        metric._template.format = MagicMock(return_value=_formatted)
        metric._model.invoke = MagicMock(side_effect=_invoke_fail)
        llm_as_judge_mod.LLMAsJudgeMetric = MagicMock(return_value=metric)
        sys.modules[
            "openjiuwen.agent_evolving.evaluator.metrics.llm_as_judge"
        ] = llm_as_judge_mod
        sys.modules[
            "openjiuwen.agent_evolving.evaluator.metrics"
        ].llm_as_judge = llm_as_judge_mod

        utils_mod = types.ModuleType("openjiuwen.agent_evolving.utils")
        utils_mod.TuneUtils = types.SimpleNamespace(
            parse_json_from_llm_response=MagicMock(
                return_value={"result": "true", "reason": "ok"}
            )
        )
        sys.modules["openjiuwen.agent_evolving.utils"] = utils_mod

        _patch_build_configs(adapter_module)
        adapter = adapter_module.JiuwenSDKAdapter(model_id=1, tenant_id="t1")

        with pytest.raises(JiuwenSDKError, match="Judge LLM invoke failed"):
            adapter.evaluate_semantic_consistency(
                question="q", expected_answer="a", model_answer="b",
            )

    def test_parse_exception_raises_jiuwen_error(self, adapter_module):
        from contracts.errors.capabilities import JiuwenSDKError

        llm_as_judge_mod = types.ModuleType(
            "openjiuwen.agent_evolving.evaluator.metrics.llm_as_judge"
        )

        class _UserMsg:
            def __init__(self, content):
                self.content = content
                self.role = "user"

        async def _invoke_ok(*_args, **_kwargs):
            return MagicMock(content='{"result": true, "reason": "ok"}')

        _formatted = MagicMock()
        _formatted.to_messages.return_value = [_UserMsg("original")]
        metric = MagicMock()
        metric._template.format = MagicMock(return_value=_formatted)
        metric._model.invoke = MagicMock(side_effect=_invoke_ok)
        llm_as_judge_mod.LLMAsJudgeMetric = MagicMock(return_value=metric)
        sys.modules[
            "openjiuwen.agent_evolving.evaluator.metrics.llm_as_judge"
        ] = llm_as_judge_mod
        sys.modules[
            "openjiuwen.agent_evolving.evaluator.metrics"
        ].llm_as_judge = llm_as_judge_mod

        utils_mod = types.ModuleType("openjiuwen.agent_evolving.utils")

        def _parse_fail(_):
            raise RuntimeError("parse failed")

        utils_mod.TuneUtils = types.SimpleNamespace(parse_json_from_llm_response=_parse_fail)
        sys.modules["openjiuwen.agent_evolving.utils"] = utils_mod

        _patch_build_configs(adapter_module)
        adapter = adapter_module.JiuwenSDKAdapter(model_id=1, tenant_id="t1")

        with pytest.raises(JiuwenSDKError, match="Failed to parse judge response"):
            adapter.evaluate_semantic_consistency(
                question="q", expected_answer="a", model_answer="b",
            )

    def test_non_user_last_message_appends_user_directive(self, adapter_module):
        """When messages[-1] has a non-'user' role, a new UserMessage with the
        Chinese directive is appended to the messages list."""
        _patch_build_configs(adapter_module)

        llm_as_judge_mod = types.ModuleType(
            "openjiuwen.agent_evolving.evaluator.metrics.llm_as_judge"
        )
        captured_messages = {}

        class _AssistantMsg:
            role = "assistant"
            content = "assistant reply"

        class _FakeUserMessage:
            def __init__(self, content):
                self.content = content
                self.role = "user"

        async def _invoke_ok(*_args, **_kwargs):
            return MagicMock(content='{"result": true, "reason": "ok"}')

        _messages = [_AssistantMsg()]
        captured_messages["list"] = _messages
        captured_messages["original_len"] = len(_messages)
        _formatted = MagicMock()
        _formatted.to_messages.return_value = _messages
        metric = MagicMock()
        metric._template.format = MagicMock(return_value=_formatted)
        metric._model.invoke = MagicMock(side_effect=_invoke_ok)
        llm_as_judge_mod.LLMAsJudgeMetric = MagicMock(return_value=metric)
        sys.modules[
            "openjiuwen.agent_evolving.evaluator.metrics.llm_as_judge"
        ] = llm_as_judge_mod
        sys.modules[
            "openjiuwen.agent_evolving.evaluator.metrics"
        ].llm_as_judge = llm_as_judge_mod

        # Provide a stub ``UserMessage`` so the adapter can append it.
        sys.modules.setdefault(
            "openjiuwen.core.foundation.llm",
            types.ModuleType("openjiuwen.core.foundation.llm"),
        )
        sys.modules["openjiuwen.core.foundation.llm"].UserMessage = _FakeUserMessage

        utils_mod = types.ModuleType("openjiuwen.agent_evolving.utils")
        utils_mod.TuneUtils = types.SimpleNamespace(
            parse_json_from_llm_response=MagicMock(
                return_value={"result": "true", "reason": "ok"}
            )
        )
        sys.modules["openjiuwen.agent_evolving.utils"] = utils_mod

        adapter = adapter_module.JiuwenSDKAdapter(model_id=1, tenant_id="t1")
        adapter.evaluate_semantic_consistency(
            question="q", expected_answer="a", model_answer="b",
        )

        # A new UserMessage should have been appended with the Chinese directive.
        msgs = captured_messages["list"]
        assert len(msgs) == captured_messages["original_len"] + 1
        last = msgs[-1]
        assert last.role == "user"
        assert "IMPORTANT" in last.content

              # the optional import is exercised via the bare
              # ``except Exception`` guard when openjiuwen IS installed but
              # ``ModelClientOptions`` is absent.  In the CI environment where
              # openjiuwen IS installed, the module-level ``try: ... except
              # Exception: ModelClientOptions = None`` is the only way to
              # cover lines 279-282.  We cannot force that path without a
              # real SDK installation, so we accept this as best-effort coverage.




class TestRunAsyncLoopRunningDirect:
    """Branch: ``loop.is_running()`` is True and ``nest_asyncio`` IS available,
    so we go through ``loop.run_until_complete`` (line 257 — the inner return)."""

    def test_loop_running_nest_asyncio_available_returns_result(
        self, adapter_module, monkeypatch,
    ):
        async def coro():
            return "ran-with-running-loop"

        mock_loop = MagicMock()
        mock_loop.is_running = lambda: True

        called = []

        def _run(c):
            called.append(c)
            return "ran-with-running-loop"

        mock_loop.run_until_complete.side_effect = _run
        monkeypatch.setattr(adapter_module.asyncio, "get_running_loop", lambda: mock_loop)

        with patch("nest_asyncio.apply", lambda: None):
            result = adapter_module.run_async(coro())

        assert result == "ran-with-running-loop"
        assert mock_loop.run_until_complete.called

    def test_loop_exists_but_not_running_uses_run_until_complete(
        self, adapter_module, monkeypatch,
    ):
        """Branch: ``get_running_loop`` succeeds but ``is_running()`` returns
        False (line 237 False branch), so we hit the trailing
        ``return loop.run_until_complete(coro)`` at line 257."""
        async def coro():
            return "no-event-loop-active"

        call_count = {"n": 0}
        mock_loop = MagicMock()
        mock_loop.is_running = lambda: False

        def _run(c):
            call_count["n"] += 1
            return "no-event-loop-active"

        mock_loop.run_until_complete.side_effect = _run
        monkeypatch.setattr(adapter_module.asyncio, "get_running_loop", lambda: mock_loop)

        result = adapter_module.run_async(coro())
        assert result == "no-event-loop-active"
        assert call_count["n"] == 1


class TestEvaluateSemanticConsistencyImportFailure:
    """Branch: ``from openjiuwen.agent_evolving.evaluator.metrics.llm_as_judge import LLMAsJudgeMetric``
    raises — caught and re-raised as ``JiuwenSDKError`` (line 599-604)."""

    def test_import_failure_raises_jiuwen_sdk_error(self, adapter_module, monkeypatch):
        from contracts.errors.capabilities import JiuwenSDKError

        # Make the import of LLMAsJudgeMetric fail by injecting a broken module.
        bad_module = types.ModuleType(
            "openjiuwen.agent_evolving.evaluator.metrics.llm_as_judge",
        )
        # Setting a non-importable object as ``LLMAsJudgeMetric`` so the import
        # *succeeds*, but ``LLMAsJudgeMetric(...)`` later — but we want to
        # actually fail the import. The cleanest path: do not register the
        # module in sys.modules so ``from ... import`` falls back to importlib
        # which raises.
        sys.modules.pop(
            "openjiuwen.agent_evolving.evaluator.metrics.llm_as_judge", None,
        )
        # Make ``openjiuwen.agent_evolving.evaluator.metrics`` importable but
        # ``.llm_as_judge`` not.
        ev_mod = types.ModuleType(
            "openjiuwen.agent_evolving.evaluator.metrics",
        )
        ev_mod.__path__ = []
        sys.modules["openjiuwen.agent_evolving.evaluator.metrics"] = ev_mod

        # Use an import that raises when the sub-module is requested.
        import builtins as _bi
        _orig = _bi.__import__

        def _fail(name, *args, **kwargs):
            if name.endswith("llm_as_judge"):
                raise ImportError("simulated missing LLMAsJudgeMetric")
            return _orig(name, *args, **kwargs)

        monkeypatch.setattr(_bi, "__import__", _fail)
        # Patch ``build_jiuwen_model_configs`` so we don't need a real model.
        monkeypatch.setattr(adapter_module, "build_jiuwen_model_configs", MagicMock())

        adapter = adapter_module.JiuwenSDKAdapter(model_id=1, tenant_id="t1")
        with pytest.raises(JiuwenSDKError, match="LLMAsJudgeMetric"):
            adapter.evaluate_semantic_consistency(
                question="q",
                expected_answer="a",
                model_answer="b",
            )


