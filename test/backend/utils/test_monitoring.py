# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""
Unit tests for backend monitoring utilities (OTLP-based).

Tests the actual functionality and integration of the OTLP monitoring system.
"""

import os
import sys
import types
from unittest.mock import MagicMock

import pytest

fake_consts = types.ModuleType("contracts.constants.environment")
for name, value in {
    "ENABLE_TELEMETRY": False,
    "LOCAL_FILE_MONITORING_ENABLED": False,
    "ENABLE_MODEL_MONITORING": False,
    "MODEL_MONITORING_BATCH_SIZE": 100,
    "MODEL_MONITORING_FLUSH_INTERVAL_SECONDS": 30,
    "MONITORING_PROVIDER": "otlp",
    "TRAJECTORY_READ_ENABLED": False,
    "TRAJECTORY_CLEANUP_ENABLED": False,
    "MONITORING_PROJECT_NAME": "",
    "OTEL_SERVICE_NAME": "test-service",
    "OTEL_EXPORTER_OTLP_ENDPOINT": "http://localhost:4318",
    "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": "",
    "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT": "",
    "OTEL_EXPORTER_OTLP_PROTOCOL": "http",
    "OTEL_EXPORTER_OTLP_METRICS_ENABLED": True,
    "OTEL_EXPORT_TRAJECTORY_CONTENT": False,
    "MONITORING_INSTRUMENT_REQUESTS": False,
    "MONITORING_FASTAPI_INCLUDED_URLS": "",
    "MONITORING_FASTAPI_EXCLUDED_URLS": "",
    "MONITORING_FASTAPI_EXCLUDE_SPANS": "receive,send",
    "MONITORING_EXCLUDED_ELASTICSEARCH_OPERATIONS": "search",
    "MONITORING_EXCLUDED_SPAN_NAMES": "knowledge.process.submit",
    "MONITORING_TRACE_CONTENT_MODE": "summary",
    "MONITORING_TRACE_MAX_CHARS": "4000",
    "MONITORING_TRACE_MAX_ITEMS": "20",
    "OTLP_HEADERS": {},
    "TELEMETRY_SAMPLE_RATE": 1.0,
}.items():
    setattr(fake_consts, name, value)

fake_consts_package = types.ModuleType("consts")
fake_consts_package.const = fake_consts
with pytest.MonkeyPatch.context() as platform:
    if "contracts.constants.environment" not in sys.modules:
        platform.setitem(sys.modules, "contracts.constants.environment", fake_consts)
    if "consts" not in sys.modules:
        platform.setitem(sys.modules, "consts", fake_consts_package)
    if os.name == "nt":
        # These tests exercise telemetry configuration without writing trajectory files.
        platform.setitem(sys.modules, "fcntl", types.ModuleType("fcntl"))
    from web.server.monitoring.bootstrap import monitoring_manager


class TestMonitoringUtilsModule:
    """Test backend monitoring utilities module functionality."""

    def test_monitoring_manager_exists(self):
        """Test that monitoring_manager is properly exported."""
        assert monitoring_manager is not None
        assert hasattr(monitoring_manager, 'configure')
        assert hasattr(monitoring_manager, 'monitor_endpoint')
        assert hasattr(monitoring_manager, 'monitor_llm_call')
        assert hasattr(monitoring_manager, 'trace_tool_call')

    def test_monitoring_manager_methods_callable(self):
        """Test that monitoring manager methods are callable."""
        monitoring_manager.add_span_event("test_event")
        monitoring_manager.set_span_attributes(key="value")
        monitoring_manager.record_llm_metrics("ttft", 0.5, {})

        is_enabled = monitoring_manager.is_enabled
        assert isinstance(is_enabled, bool)

    def test_tool_call_tracing(self):
        """Test tool call tracing context manager."""
        tool_input = {"query": "test"}

        with monitoring_manager.trace_tool_call("web_search", "test_agent", tool_input) as span:
            monitoring_manager.set_tool_output({"results": []})

    def test_fastapi_app_setup(self):
        """Test FastAPI app setup functionality."""
        mock_app = MagicMock()

        result = monitoring_manager.setup_fastapi_app(mock_app)
        assert isinstance(result, bool)

        result = monitoring_manager.setup_fastapi_app(None)
        assert result is False

    def test_otlp_configuration(self):
        """Test OTLP configuration methods."""
        from sdk.nexent.monitor.monitoring import MonitoringConfig

        config = MonitoringConfig(
            enable_telemetry=False,
            service_name="test-service",
            otlp_endpoint="http://localhost:4318",
            otlp_protocol="http",
            otlp_headers={}
        )

        monitoring_manager.configure(config)

    def test_complex_decorator_scenario(self):
        """Test complex decorator usage scenarios."""
        @monitoring_manager.monitor_endpoint("complex_operation", exclude_params=["password"])
        async def async_function(username, password, debug=False):
            return {"username": username, "debug": debug}

        @monitoring_manager.monitor_endpoint("sync_operation")
        def sync_function(data):
            return {"processed": data}

        import asyncio
        result1 = asyncio.run(async_function("user1", "secret", debug=True))
        assert result1["username"] == "user1"
        assert result1["debug"] is True

        result2 = sync_function("test_data")
        assert result2["processed"] == "test_data"

    def test_monitoring_with_exceptions(self):
        """Test monitoring behavior when decorated functions raise exceptions."""
        @monitoring_manager.monitor_endpoint("error_operation")
        def error_function():
            raise ValueError("Test error")

        with pytest.raises(ValueError, match="Test error"):
            error_function()

    def test_module_attributes(self):
        """Test that the module has correct attributes."""
        from web.server.monitoring import bootstrap as monitoring_module

        assert hasattr(monitoring_module, 'monitoring_manager')
        assert hasattr(monitoring_module, '__all__')
        assert 'monitoring_manager' in monitoring_module.__all__

    def test_singleton_behavior(self):
        """Test that monitoring manager maintains singleton behavior."""
        from web.server.monitoring.bootstrap import monitoring_manager as manager1
        from web.server.monitoring.bootstrap import monitoring_manager as manager2

        assert manager1 is manager2

    def test_llm_decorator_with_token_tracker(self):
        """Test LLM decorator properly handles token tracker parameter."""
        @monitoring_manager.monitor_llm_call("gpt-4")
        def mock_llm_call(**kwargs):
            assert "_token_tracker" in kwargs
            token_tracker = kwargs["_token_tracker"]

            if token_tracker:
                token_tracker.record_first_token()
                token_tracker.record_token("test")
                token_tracker.record_completion(10, 5)

            return "LLM response"

        result = mock_llm_call()
        assert result == "LLM response"

    def test_get_current_span(self):
        """Test getting current span functionality."""
        span = monitoring_manager.get_current_span()

    def test_get_tracer(self):
        """Test getting tracer property."""
        tracer = monitoring_manager.tracer

    def test_module_uses_backend_constants_when_top_level_import_is_unavailable(self, monkeypatch):
        """The module should support imports from the backend package namespace."""
        import importlib
        from web.server.monitoring import bootstrap as monitoring_module

        backend_consts = types.ModuleType("backend.contracts.constants.environment")
        for name, value in {
            "ENABLE_TELEMETRY": False,
            "ENABLE_MODEL_MONITORING": False,
            "MODEL_MONITORING_BATCH_SIZE": 100,
            "MODEL_MONITORING_FLUSH_INTERVAL_SECONDS": 30,
            "MONITORING_PROVIDER": "otlp",
            "TRAJECTORY_READ_ENABLED": False,
            "TRAJECTORY_CLEANUP_ENABLED": False,
            "MONITORING_PROJECT_NAME": "",
            "OTEL_SERVICE_NAME": "fallback-service",
            "OTEL_EXPORTER_OTLP_ENDPOINT": "http://localhost:4318",
            "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": "",
            "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT": "",
            "OTEL_EXPORTER_OTLP_PROTOCOL": "http",
            "OTEL_EXPORTER_OTLP_METRICS_ENABLED": True,
            "OTEL_EXPORT_TRAJECTORY_CONTENT": True,
            "MONITORING_INSTRUMENT_REQUESTS": False,
            "MONITORING_FASTAPI_INCLUDED_URLS": "",
            "MONITORING_FASTAPI_EXCLUDED_URLS": "",
            "MONITORING_FASTAPI_EXCLUDE_SPANS": "receive,send",
            "MONITORING_EXCLUDED_ELASTICSEARCH_OPERATIONS": "search",
            "MONITORING_EXCLUDED_SPAN_NAMES": "knowledge.process.submit",
            "MONITORING_TRACE_CONTENT_MODE": "summary",
            "MONITORING_TRACE_MAX_CHARS": "4000",
            "MONITORING_TRACE_MAX_ITEMS": "20",
            "OTLP_HEADERS": {},
            "TELEMETRY_SAMPLE_RATE": 1.0,
        }.items():
            setattr(backend_consts, name, value)

        monkeypatch.delitem(sys.modules, "consts", raising=False)
        monkeypatch.setitem(sys.modules, "contracts.constants.environment", None)
        monkeypatch.setitem(sys.modules, "consts", types.ModuleType("consts"))
        monkeypatch.setitem(sys.modules, "backend.contracts.constants.environment", backend_consts)

        reloaded_module = importlib.reload(monitoring_module)

        assert reloaded_module.environment is backend_consts
        assert reloaded_module._monitoring_config.export_trajectory_content is True
        assert reloaded_module.monitoring_manager is not None
        assert reloaded_module.__all__ == ["monitoring_manager"]
