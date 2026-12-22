# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit tests for ``management.api.evaluation.agent_evaluation``."""

import sys
import types
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
_BACKEND_DIR = _REPO_ROOT / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

# The app imports lightweight test doubles for several project packages. Keep
# that temporary module graph out of sibling database and service tests.
_MODULE_ROOTS = (
    "boto3",
    "botocore",
    "consts",
    "database",
    "middleware",
    "services",
    "utils",
)


def _owns_module(name: str) -> bool:
    return name in _MODULE_ROOTS or any(
        name.startswith(f"{root}.") for root in _MODULE_ROOTS
    )


def _capture_module_state():
    """Capture modules and package attributes under the app-test roots."""
    modules = {name: module for name, module in sys.modules.items() if _owns_module(name)}
    package_attrs = {
        name: dict(module.__dict__)
        for name, module in modules.items()
        if isinstance(module, types.ModuleType) and hasattr(module, "__path__")
    }
    return modules, package_attrs


def _apply_module_state(state) -> None:
    """Restore a previously captured module graph."""
    modules, package_attrs = state
    current_names = [name for name in sys.modules if _owns_module(name)]
    for name in current_names:
        if name not in modules:
            sys.modules.pop(name, None)
    sys.modules.update(modules)
    for name, attrs in package_attrs.items():
        package = sys.modules.get(name)
        if not isinstance(package, types.ModuleType):
            continue
        for key in set(package.__dict__) - set(attrs):
            package.__dict__.pop(key, None)
        package.__dict__.update(attrs)


_BASE_MODULE_STATE = _capture_module_state()

# Pre-stub heavy SDK dependencies BEFORE any module imports.
sys.modules["boto3"] = MagicMock()
sys.modules["botocore"] = MagicMock()
sys.modules["botocore.client"] = MagicMock()
sys.modules["botocore.exceptions"] = MagicMock()


def _register_package(name: str) -> types.ModuleType:
    existing = sys.modules.get(name)
    if existing is not None and hasattr(existing, "__path__"):
        return existing
    pkg = types.ModuleType(name)
    pkg.__path__ = []
    sys.modules[name] = pkg
    return pkg


# consts / middleware use the REAL backend packages; services / database /
# utils submodules that the app imports are stubbed so heavy SDK
# dependencies never load.
_consts_pkg = _register_package("consts")
_consts_pkg.__path__ = [str(_BACKEND_DIR / "consts")]
_middleware_pkg = _register_package("middleware")
_middleware_pkg.__path__ = [str(_BACKEND_DIR / "middleware")]

for _name in (
    "services",
    "management.services.evaluation.runs",
    "management.services.evaluation.reporting.report",
    "management.services.agent.runtime.client",
    "database",
    "management.db.evaluation.runs",
    "utils",
    "permission.authentication.session",
):
    _register_package(_name)
sys.modules["management.services.evaluation.runs"] = MagicMock(name="agent_eval_svc")
sys.modules["management.services.evaluation.reporting.report"] = MagicMock(name="report_svc")
sys.modules["management.services.agent.runtime.client"] = MagicMock(name="runtime_proxy_svc")
sys.modules["management.db.evaluation.runs"] = MagicMock(name="agent_eval_db")
# The module is stubbed wholesale, so name the helper ``_safe_extract_language``
# imports lazily; an unset attribute would make monkeypatch.setattr fail.
_auth_utils_mock = MagicMock(name="auth_utils")
sys.modules["permission.authentication.session"] = _auth_utils_mock

# Load the target module via spec so its ``from X import Y`` lookups hit the
# stubs above.
import importlib.util

_spec = importlib.util.spec_from_file_location(
    "management.api.evaluation.agent_evaluation",
    str(_BACKEND_DIR / 'management' / 'api' / 'evaluation' / 'agent_evaluation.py'),
)
agent_evaluation_app = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = agent_evaluation_app
_spec.loader.exec_module(agent_evaluation_app)

# Keep the app dependency graph as a snapshot, but restore the process state
# immediately after collection. The autouse fixture below reinstalls these
# stubs only while an app test is running.
_STUB_MODULE_STATE = _capture_module_state()
_apply_module_state(_BASE_MODULE_STATE)


@pytest.fixture(autouse=True)
def _app_module_state():
    """Scope app-test import doubles to each test function."""
    previous_module_state = _capture_module_state()
    _apply_module_state(_STUB_MODULE_STATE)
    try:
        yield
    finally:
        _apply_module_state(previous_module_state)


def _exc(error_code, message):
    from contracts.errors.exceptions import AppException

    return AppException(error_code, message)


def _code(name):
    from contracts.errors.codes import ErrorCode

    return getattr(ErrorCode, name)


@pytest.fixture
def client():
    """Build a FastAPI TestClient with the agent-evaluation router mounted."""
    from fastapi import FastAPI
    from runtime.api.exception_handler import ExceptionHandlerMiddleware

    app = FastAPI()
    app.add_middleware(ExceptionHandlerMiddleware)
    app.include_router(agent_evaluation_app.router)
    from permission.authorization.dependencies import authenticate
    from permission.authorization.models import CurrentUser
    app.dependency_overrides[authenticate] = lambda: CurrentUser("u1", "t1", "DEV")
    from fastapi.testclient import TestClient

    return TestClient(app)


def _mock_impls(**overrides):
    """Replace the imported service/auth names on the app module with mocks."""
    async def run_blocking(_label, fn, *, lane, owner, **kwargs):
        return fn(**kwargs)

    defaults = {
        "run_blocking": run_blocking,
        "get_current_user_id": MagicMock(return_value=("u1", "t1")),
        "get_current_user_info": MagicMock(return_value=("u1", "t1", "zh")),
        "create_agent_evaluation_run_impl": MagicMock(
            return_value={"agent_evaluation_id": 1}
        ),
        "delete_agent_evaluation_run_impl": MagicMock(),
        "generate_analysis_report_impl": MagicMock(return_value={"analysis": "ok"}),
        "get_agent_evaluation_run_impl": MagicMock(
            return_value={"agent_evaluation_id": 1, "status": "COMPLETED"}
        ),
        "get_evaluation_stats_impl": MagicMock(
            return_value={"per_evaluator": [], "histogram": []}
        ),
        "list_agent_evaluation_cases_impl": MagicMock(
            return_value={"items": [], "total": 0}
        ),
        "list_agent_evaluations_by_agent_impl": MagicMock(return_value=[{"id": 1}]),
        "run_evaluation_trial_in_worker": MagicMock(return_value={"result": "ok"}),
        "generate_agent_evaluation_report_impl": MagicMock(
            return_value=(b"%PDF-1.4 fake", 0)
        ),
        "set_enabled_annotation_schemas": MagicMock(side_effect=lambda run, tenant, ids: ids),
    }
    defaults.update(overrides)
    for name, mock in defaults.items():
        setattr(agent_evaluation_app, name, mock)
    return agent_evaluation_app


# ---------------------------------------------------------------------------
# POST /agent-evaluations
# ---------------------------------------------------------------------------


class TestCreateEvaluation:
    def test_create_requires_model_use(self, client):
        from permission.authorization.dependencies import authenticate
        from permission.authorization.models import CurrentUser

        app = _mock_impls()
        client.app.dependency_overrides[authenticate] = lambda: CurrentUser("u1", "t1", "OPS")
        response = client.post("/agent-evaluations", json={"agent_id": 1, "judge_model_id": 2, "query_count": 5})
        assert response.status_code == 403
        app.create_agent_evaluation_run_impl.assert_not_called()

    def test_create_requires_evaluation_create_even_with_model_use(self, client, mocker):
        """model:use alone must not queue evaluations; the create grant is required."""
        from permission.authorization.dependencies import authenticate
        from permission.authorization.models import CurrentUser

        app = _mock_impls()
        client.app.dependency_overrides[authenticate] = lambda: CurrentUser("u1", "t1", "R10043")
        mocker.patch(
            "permission.authorization.dependencies.has_permission",
            side_effect=lambda roles, permission, tenant_id=None: permission == "model:use",
        )
        response = client.post("/agent-evaluations", json={"agent_id": 1, "judge_model_id": 2, "query_count": 5})
        assert response.status_code == 403
        assert "evaluation:create" in response.json()["detail"]
        app.create_agent_evaluation_run_impl.assert_not_called()

    def test_creates_run_with_set(self, client):
        app = _mock_impls()
        response = client.post(
            "/agent-evaluations",
            json={"agent_id": 1, "judge_model_id": 2, "evaluation_set_id": 3},
        )
        assert response.status_code == 200
        assert response.json()["data"] == {"agent_evaluation_id": 1}
        app.create_agent_evaluation_run_impl.assert_called_once()
        assert (
            app.create_agent_evaluation_run_impl.call_args.kwargs["evaluation_set_id"]
            == 3
        )

    def test_creates_run_no_set(self, client):
        app = _mock_impls()
        response = client.post(
            "/agent-evaluations",
            json={"agent_id": 1, "judge_model_id": 2, "query_count": 5},
        )
        assert response.status_code == 200
        assert app.create_agent_evaluation_run_impl.call_args.kwargs["query_count"] == 5

    def test_401_on_unauthorized(self, client):
        from contracts.errors.exceptions import UnauthorizedError

        _mock_impls(get_current_user_info=MagicMock(side_effect=UnauthorizedError()))
        response = client.post(
            "/agent-evaluations",
            json={"agent_id": 1, "judge_model_id": 2},
        )
        assert response.status_code == 401

    def test_500_on_exception(self, client):
        _mock_impls(
            create_agent_evaluation_run_impl=MagicMock(
                side_effect=RuntimeError("boom")
            )
        )
        response = client.post(
            "/agent-evaluations",
            json={"agent_id": 1, "judge_model_id": 2},
        )
        assert response.status_code == 500

    def test_app_exception_propagates(self, client):
        _mock_impls(
            create_agent_evaluation_run_impl=MagicMock(
                side_effect=_exc(_code("COMMON_RESOURCE_NOT_FOUND"), "missing")
            )
        )
        response = client.post(
            "/agent-evaluations",
            json={"agent_id": 1, "judge_model_id": 2},
        )
        assert response.status_code == 404


# ---------------------------------------------------------------------------
# GET /agent-evaluations
# ---------------------------------------------------------------------------


class TestListEvaluations:
    def test_returns_all_tenant_evaluations_without_agent_filter(self, client):
        app = _mock_impls()
        response = client.get("/agent-evaluations?limit=10&offset=0")
        assert response.status_code == 200
        assert response.json()["data"] == [{"id": 1}]
        assert app.list_agent_evaluations_by_agent_impl.call_args.kwargs == {
            "agent_ids": [],
            "tenant_id": "t1",
            "limit": 10,
            "offset": 0,
        }

    def test_filters_by_json_agent_id_list_and_deduplicates(self, client):
        app = _mock_impls()
        response = client.get("/agent-evaluations?agent_ids=%5B7%2C9%2C7%5D")
        assert response.status_code == 200
        assert app.list_agent_evaluations_by_agent_impl.call_args.kwargs["agent_ids"] == [7, 9]

    def test_filters_by_single_agent_id_list(self, client):
        app = _mock_impls()
        response = client.get("/agent-evaluations?agent_ids=%5B9%5D")
        assert response.status_code == 200
        assert app.list_agent_evaluations_by_agent_impl.call_args.kwargs["agent_ids"] == [9]

    def test_rejects_non_integer_json_agent_id_list(self, client):
        app = _mock_impls()
        response = client.get("/agent-evaluations?agent_ids=%5B7%2C%22nine%22%5D")
        assert response.status_code == 400
        app.list_agent_evaluations_by_agent_impl.assert_not_called()

    def test_500_on_exception(self, client):
        _mock_impls(
            list_agent_evaluations_by_agent_impl=MagicMock(
                side_effect=RuntimeError("boom")
            )
        )
        response = client.get("/agent-evaluations?agent_ids=%5B1%5D")
        assert response.status_code == 500

    def test_401_on_unauthorized(self, client):
        from contracts.errors.exceptions import UnauthorizedError

        _mock_impls(get_current_user_id=MagicMock(side_effect=UnauthorizedError()))
        response = client.get("/agent-evaluations?agent_ids=%5B1%5D")
        assert response.status_code == 401

    def test_app_exception_propagates(self, client):
        _mock_impls(
            list_agent_evaluations_by_agent_impl=MagicMock(
                side_effect=_exc(_code("COMMON_RESOURCE_NOT_FOUND"), "missing")
            )
        )
        response = client.get("/agent-evaluations?agent_ids=%5B1%5D")
        assert response.status_code == 404


# ---------------------------------------------------------------------------
# GET /agent-evaluations/{id}
# ---------------------------------------------------------------------------


class TestGetEvaluation:
    def test_returns_run(self, client):
        _mock_impls()
        response = client.get("/agent-evaluations/1")
        assert response.status_code == 200
        assert response.json()["data"]["status"] == "COMPLETED"

    def test_404_when_not_found(self, client):
        _mock_impls(
            get_agent_evaluation_run_impl=MagicMock(
                side_effect=_exc(_code("COMMON_RESOURCE_NOT_FOUND"), "missing")
            )
        )
        response = client.get("/agent-evaluations/99")
        assert response.status_code == 404

    def test_500_on_exception(self, client):
        _mock_impls(
            get_agent_evaluation_run_impl=MagicMock(
                side_effect=RuntimeError("boom")
            )
        )
        response = client.get("/agent-evaluations/1")
        assert response.status_code == 500

    def test_401_on_unauthorized(self, client):
        from contracts.errors.exceptions import UnauthorizedError

        _mock_impls(get_current_user_id=MagicMock(side_effect=UnauthorizedError()))
        response = client.get("/agent-evaluations/1")
        assert response.status_code == 401


# ---------------------------------------------------------------------------
# GET /agent-evaluations/{id}/cases
# ---------------------------------------------------------------------------


class TestListCases:
    def test_returns_paginated_cases(self, client):
        app = _mock_impls()
        response = client.get(
            "/agent-evaluations/1/cases?limit=10&sort_by=accuracy&pass_filter=pass"
        )
        assert response.status_code == 200
        kwargs = app.list_agent_evaluation_cases_impl.call_args.kwargs
        assert kwargs["sort_by"] == "accuracy"
        assert kwargs["pass_filter"] == "pass"

    def test_500_on_exception(self, client):
        _mock_impls(
            list_agent_evaluation_cases_impl=MagicMock(
                side_effect=RuntimeError("boom")
            )
        )
        response = client.get("/agent-evaluations/1/cases")
        assert response.status_code == 500

    def test_401_on_unauthorized(self, client):
        from contracts.errors.exceptions import UnauthorizedError

        _mock_impls(get_current_user_id=MagicMock(side_effect=UnauthorizedError()))
        response = client.get("/agent-evaluations/1/cases")
        assert response.status_code == 401

    def test_app_exception_propagates(self, client):
        _mock_impls(
            list_agent_evaluation_cases_impl=MagicMock(
                side_effect=_exc(_code("COMMON_RESOURCE_NOT_FOUND"), "missing")
            )
        )
        response = client.get("/agent-evaluations/1/cases")
        assert response.status_code == 404


# ---------------------------------------------------------------------------
# GET /agent-evaluations/{id}/stats
# ---------------------------------------------------------------------------


class TestStats:
    def test_returns_stats(self, client):
        _mock_impls()
        response = client.get("/agent-evaluations/1/stats")
        assert response.status_code == 200
        assert response.json()["data"]["per_evaluator"] == []

    def test_500_on_exception(self, client):
        _mock_impls(get_evaluation_stats_impl=MagicMock(side_effect=RuntimeError("x")))
        response = client.get("/agent-evaluations/1/stats")
        assert response.status_code == 500

    def test_401_on_unauthorized(self, client):
        from contracts.errors.exceptions import UnauthorizedError

        _mock_impls(get_current_user_id=MagicMock(side_effect=UnauthorizedError()))
        response = client.get("/agent-evaluations/1/stats")
        assert response.status_code == 401

    def test_app_exception_propagates(self, client):
        _mock_impls(
            get_evaluation_stats_impl=MagicMock(
                side_effect=_exc(_code("COMMON_RESOURCE_NOT_FOUND"), "missing")
            )
        )
        response = client.get("/agent-evaluations/1/stats")
        assert response.status_code == 404


# ---------------------------------------------------------------------------
# GET /agent-evaluations/{id}/report
# ---------------------------------------------------------------------------


class TestDownloadReport:
    def test_streams_pdf(self, client):
        _mock_impls()
        response = client.get("/agent-evaluations/1/report")
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/pdf"
        assert "evaluation_report_1.pdf" in response.headers["content-disposition"]
        assert response.content == b"%PDF-1.4 fake"

    def test_500_on_exception(self, client):
        _mock_impls(
            generate_agent_evaluation_report_impl=MagicMock(
                side_effect=RuntimeError("boom")
            )
        )
        response = client.get("/agent-evaluations/1/report")
        assert response.status_code == 500

    def test_401_on_unauthorized(self, client):
        from contracts.errors.exceptions import UnauthorizedError

        _mock_impls(
            get_current_user_info=MagicMock(side_effect=UnauthorizedError())
        )
        response = client.get("/agent-evaluations/1/report")
        assert response.status_code == 401

    def test_app_exception_propagates(self, client):
        _mock_impls(
            generate_agent_evaluation_report_impl=MagicMock(
                side_effect=_exc(_code("COMMON_RESOURCE_NOT_FOUND"), "missing")
            )
        )
        response = client.get("/agent-evaluations/1/report")
        assert response.status_code == 404


# ---------------------------------------------------------------------------
# POST /agent-evaluations/{id}/analyze
# ---------------------------------------------------------------------------


class TestAnalyze:
    def test_generates_report(self, client):
        app = _mock_impls()
        response = client.post("/agent-evaluations/1/analyze?force=true")
        assert response.status_code == 200
        assert app.generate_analysis_report_impl.call_args.kwargs["force"] is True

    def test_400_when_not_ready(self, client):
        _mock_impls(
            generate_analysis_report_impl=MagicMock(
                side_effect=_exc(
                    _code("AGENT_EVALUATION_ANALYSIS_NOT_READY"), "not ready"
                )
            )
        )
        response = client.post("/agent-evaluations/1/analyze")
        assert response.status_code == 400

    def test_500_on_exception(self, client):
        _mock_impls(
            generate_analysis_report_impl=MagicMock(side_effect=RuntimeError("x"))
        )
        response = client.post("/agent-evaluations/1/analyze")
        assert response.status_code == 500

    def test_401_on_unauthorized(self, client):
        from contracts.errors.exceptions import UnauthorizedError

        _mock_impls(get_current_user_id=MagicMock(side_effect=UnauthorizedError()))
        response = client.post("/agent-evaluations/1/analyze")
        assert response.status_code == 401


# ---------------------------------------------------------------------------
# PUT /agent-evaluations/{id}/annotation-schemas
# ---------------------------------------------------------------------------


class TestUpdateAnnotationSchemas:
    def test_updates_schemas(self, client):
        app = _mock_impls()
        response = client.put(
            "/agent-evaluations/1/annotation-schemas",
            json={"schema_ids": [1, 2]},
        )
        assert response.status_code == 200
        assert response.json()["data"] == [1, 2]
        app.set_enabled_annotation_schemas.assert_called_once_with(1, "t1", [1, 2])

    def test_500_on_exception(self, client):
        _mock_impls(set_enabled_annotation_schemas=MagicMock(side_effect=RuntimeError("x")))
        response = client.put(
            "/agent-evaluations/1/annotation-schemas",
            json={"schema_ids": [1]},
        )
        assert response.status_code == 500

    def test_401_on_unauthorized(self, client):
        from contracts.errors.exceptions import UnauthorizedError

        _mock_impls(get_current_user_id=MagicMock(side_effect=UnauthorizedError()))
        response = client.put(
            "/agent-evaluations/1/annotation-schemas",
            json={"schema_ids": [1]},
        )
        assert response.status_code == 401

    def test_app_exception_propagates(self, client):
        _mock_impls(
            set_enabled_annotation_schemas=MagicMock(
                side_effect=_exc(_code("COMMON_RESOURCE_NOT_FOUND"), "missing")
            )
        )
        response = client.put(
            "/agent-evaluations/1/annotation-schemas",
            json={"schema_ids": [1]},
        )
        assert response.status_code == 404


# ---------------------------------------------------------------------------
# DELETE /agent-evaluations/{id}
# ---------------------------------------------------------------------------


class TestDeleteEvaluation:
    def test_deletes_run(self, client):
        app = _mock_impls()
        response = client.delete("/agent-evaluations/1")
        assert response.status_code == 200
        kwargs = app.delete_agent_evaluation_run_impl.call_args.kwargs
        assert kwargs["agent_evaluation_id"] == 1
        assert kwargs["user_id"] == "u1"

    def test_500_on_exception(self, client):
        _mock_impls(
            delete_agent_evaluation_run_impl=MagicMock(
                side_effect=RuntimeError("boom")
            )
        )
        response = client.delete("/agent-evaluations/1")
        assert response.status_code == 500

    def test_401_on_unauthorized(self, client):
        from contracts.errors.exceptions import UnauthorizedError

        _mock_impls(get_current_user_id=MagicMock(side_effect=UnauthorizedError()))
        response = client.delete("/agent-evaluations/1")
        assert response.status_code == 401

    def test_app_exception_propagates(self, client):
        _mock_impls(
            delete_agent_evaluation_run_impl=MagicMock(
                side_effect=_exc(_code("COMMON_RESOURCE_NOT_FOUND"), "missing")
            )
        )
        response = client.delete("/agent-evaluations/1")
        assert response.status_code == 404


# ---------------------------------------------------------------------------
# POST /agent-evaluations/trial-run
# ---------------------------------------------------------------------------


class TestTrialRun:
    def test_runs_trial(self, client):
        app = _mock_impls()
        response = client.post(
            "/agent-evaluations/trial-run",
            json={
                "agent_id": 1,
                "query": "hello",
                "judge_model_id": 2,
                "evaluator_ids": [1],
            },
        )
        assert response.status_code == 200
        assert response.json()["data"] == {"result": "ok"}
        assert app.run_evaluation_trial_in_worker.call_args.kwargs["query"] == "hello"

    def test_401_on_unauthorized(self, client):
        from contracts.errors.exceptions import UnauthorizedError

        _mock_impls(get_current_user_id=MagicMock(side_effect=UnauthorizedError()))
        response = client.post(
            "/agent-evaluations/trial-run",
            json={"agent_id": 1, "query": "q", "judge_model_id": 2},
        )
        assert response.status_code == 401

    def test_500_on_exception(self, client):
        _mock_impls(
            run_evaluation_trial_in_worker=MagicMock(side_effect=RuntimeError("boom"))
        )
        response = client.post(
            "/agent-evaluations/trial-run",
            json={"agent_id": 1, "query": "q", "judge_model_id": 2},
        )
        assert response.status_code == 500

    def test_app_exception_propagates(self, client):
        _mock_impls(
            run_evaluation_trial_in_worker=MagicMock(
                side_effect=_exc(_code("COMMON_RESOURCE_NOT_FOUND"), "missing")
            )
        )
        response = client.post(
            "/agent-evaluations/trial-run",
            json={"agent_id": 1, "query": "q", "judge_model_id": 2},
        )
        assert response.status_code == 404

    def test_runtime_upstream_error_is_forwarded(self, client):
        from agentos.errors import RuntimeUpstreamError

        _mock_impls(
            run_evaluation_trial_in_worker=MagicMock(
                side_effect=RuntimeUpstreamError(
                    status_code=400,
                    content=b'{"code":"160209","message":"At least one published evaluator is required.","details":null}',
                    headers={"content-type": "application/json"},
                )
            )
        )
        response = client.post(
            "/agent-evaluations/trial-run",
            json={"agent_id": 1, "query": "q", "judge_model_id": 2},
        )
        assert response.status_code == 400
        assert response.json()["code"] == "160209"


# ---------------------------------------------------------------------------
# safe-extract helpers
# ---------------------------------------------------------------------------


class TestSafeExtractors:
    def test_tenant_unknown_on_failure(self, monkeypatch):
        monkeypatch.setattr(
            agent_evaluation_app,
            "get_current_user_id",
            MagicMock(side_effect=RuntimeError("bad auth")),
        )
        assert agent_evaluation_app._safe_extract_tenant("token") == "<unknown>"

    def test_user_unknown_on_failure(self, monkeypatch):
        monkeypatch.setattr(
            agent_evaluation_app,
            "get_current_user_id",
            MagicMock(side_effect=RuntimeError("bad auth")),
        )
        assert agent_evaluation_app._safe_extract_user("token") == "<unknown>"

    def test_extract_tenant_with_value(self, monkeypatch):
        monkeypatch.setattr(
            agent_evaluation_app,
            "get_current_user_id",
            MagicMock(return_value=("u1", "t1")),
        )
        assert agent_evaluation_app._safe_extract_tenant("token") == "t1"

    def test_language_default_when_no_request(self):
        assert agent_evaluation_app._safe_extract_language(None) == "zh"

    def test_language_from_request(self):
        request = MagicMock(cookies={"NEXT_LOCALE": "en"})
        assert agent_evaluation_app._safe_extract_language(request) == "en"

    def test_language_fallback_on_error(self, monkeypatch):
        request = MagicMock()
        monkeypatch.setattr(
            agent_evaluation_app,
            "get_user_language",
            MagicMock(side_effect=RuntimeError("boom")),
        )
        assert agent_evaluation_app._safe_extract_language(request) == "zh"
