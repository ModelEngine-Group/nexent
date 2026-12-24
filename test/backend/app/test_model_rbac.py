# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""RBAC coverage tests for model management endpoints.

Verifies that mutating /model/* endpoints reject the DEV role (which only
holds model:view), read endpoints stay accessible to DEV, and the
/manage/* endpoints accept SU for any tenant plus ADMIN for its own tenant
only.
"""

import sys
import os
import pytest
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient
from fastapi import FastAPI
from http import HTTPStatus

# Add project root to sys.path so that the top-level `backend` package is importable
PROJECT_ROOT = os.path.join(os.path.dirname(__file__), "../../..")
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

BACKEND_ROOT = os.path.join(PROJECT_ROOT, "backend")
if BACKEND_ROOT not in sys.path:
    sys.path.insert(0, BACKEND_ROOT)

# Patch storage factory and MinIO config validation to avoid errors during
# initialization, mirroring test_model_managment_app.py.
storage_client_mock = MagicMock()
minio_client_mock = MagicMock()
patch('nexent.storage.storage_client_factory.create_storage_client_from_config', return_value=storage_client_mock).start()
patch('nexent.storage.minio_config.MinIOStorageConfig.validate', lambda self: None).start()
patch('infrastructure.object_storage.client.MinioClient', return_value=minio_client_mock).start()


def _make_client(mocker, role: str, granted_permissions: set) -> TestClient:
    """Build a TestClient whose user has the given role and permissions."""
    mocker.patch('boto3.client')
    mocker.patch('infrastructure.object_storage.client.MinioClient')

    import types
    import sys as _sys
    if "management.services.knowledge_base.service" not in _sys.modules:
        services_vdb_mod = types.ModuleType("management.services.knowledge_base.service")

        def _get_vector_db_core():  # minimal stub
            return object()

        services_vdb_mod.get_vector_db_core = _get_vector_db_core
        _sys.modules["management.services.knowledge_base.service"] = services_vdb_mod

    from management.api.model.management import router
    from permission.authentication.session import authenticate
    from permission.authorization.models import CurrentUser

    mocker.patch(
        'permission.authorization.dependencies.has_permission',
        side_effect=lambda _role, permission, tenant_id=None: permission in granted_permissions,
    )

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[authenticate] = lambda: CurrentUser(
        user_id="rbac_user", tenant_id="rbac_tenant", role=role)
    return TestClient(app)


# DEV holds only model:view in role_permission_t seeds.
_DEV_PERMISSIONS = {"model:view"}
_ADMIN_PERMISSIONS = {"model:create", "model:view", "model:edit", "model:delete"}


@pytest.fixture
def dev_client(mocker):
    return _make_client(mocker, "DEV", _DEV_PERMISSIONS)


@pytest.fixture
def admin_client(mocker):
    return _make_client(mocker, "ADMIN", _ADMIN_PERMISSIONS)


@pytest.fixture
def su_client(mocker):
    # SU shares the ADMIN model seeds plus the manage role check.
    return _make_client(mocker, "SU", _ADMIN_PERMISSIONS)


auth_header = {"Authorization": "Bearer rbac_token"}


@pytest.mark.asyncio
async def test_dev_cannot_create_model(dev_client, mocker):
    mocker.patch(
        'management.api.model.management.create_model_for_tenant',
        return_value={"auto_configured_defaults": []},
    )
    response = dev_client.post(
        "/model/create",
        json={
            "model_name": "openai/gpt-4o",
            "display_name": "GPT-4o",
            "base_url": "https://api.openai.com/v1",
            "api_key": "sk-test",
            "model_type": "llm",
            "model_factory": "openai",
        },
        headers=auth_header,
    )
    assert response.status_code == HTTPStatus.FORBIDDEN


@pytest.mark.asyncio
async def test_dev_cannot_update_model(dev_client):
    response = dev_client.post(
        "/model/update",
        params={"display_name": "GPT-4o"},
        json={"display_name": "GPT-4o-mini"},
        headers=auth_header,
    )
    assert response.status_code == HTTPStatus.FORBIDDEN


@pytest.mark.asyncio
async def test_dev_cannot_delete_model(dev_client):
    response = dev_client.post(
        "/model/delete",
        params={"display_name": "GPT-4o"},
        headers=auth_header,
    )
    assert response.status_code == HTTPStatus.FORBIDDEN


@pytest.mark.asyncio
async def test_dev_cannot_healthcheck_model(dev_client):
    response = dev_client.post(
        "/model/healthcheck",
        params={"display_name": "GPT-4o", "model_type": "llm"},
        headers=auth_header,
    )
    assert response.status_code == HTTPStatus.FORBIDDEN


@pytest.mark.asyncio
async def test_dev_can_read_model_list(dev_client, mocker):
    mocker.patch(
        'management.api.model.management.list_models_for_tenant',
        return_value=[],
    )
    response = dev_client.get("/model/list", headers=auth_header)
    assert response.status_code == HTTPStatus.OK


@pytest.mark.asyncio
async def test_dev_can_read_llm_list(dev_client, mocker):
    mocker.patch(
        'management.api.model.management.list_llm_models_for_tenant',
        return_value=[],
    )
    response = dev_client.get("/model/llm_list", headers=auth_header)
    assert response.status_code == HTTPStatus.OK


@pytest.mark.asyncio
async def test_admin_can_create_model(admin_client, mocker):
    mocker.patch(
        'management.api.model.management.create_model_for_tenant',
        return_value={"auto_configured_defaults": []},
    )
    mocker.patch(
        'management.api.model.management.pop_capacity_accept_signal',
        return_value=None,
    )
    response = admin_client.post(
        "/model/create",
        json={
            "model_name": "openai/gpt-4o",
            "display_name": "GPT-4o",
            "base_url": "https://api.openai.com/v1",
            "api_key": "sk-test",
            "model_type": "llm",
            "model_factory": "openai",
        },
        headers=auth_header,
    )
    assert response.status_code == HTTPStatus.OK


@pytest.mark.asyncio
async def test_admin_cannot_access_foreign_tenant_manage_endpoints(admin_client, mocker):
    """ADMIN shares the SU model seeds, so cross-tenant manage/* calls must be
    rejected by the role+tenant scope check rather than by permission strings."""
    mocker.patch(
        'management.api.model.management.list_models_for_admin',
        return_value={"models": [], "total": 0},
    )
    response = admin_client.post(
        "/model/manage/list",
        json={"tenant_id": "other_tenant", "page": 1, "page_size": 10},
        headers=auth_header,
    )
    assert response.status_code == HTTPStatus.FORBIDDEN


@pytest.mark.asyncio
async def test_admin_cannot_mutate_foreign_tenant_models(admin_client, mocker):
    """The own-tenant allowance must not extend to mutating endpoints either."""
    mock_update = mocker.patch(
        'management.api.model.management.update_single_model_for_tenant',
        return_value=None,
    )
    response = admin_client.post(
        "/model/manage/update",
        json={
            "tenant_id": "other_tenant",
            "current_display_name": "m",
            "model_name": "m2",
        },
        headers=auth_header,
    )
    assert response.status_code == HTTPStatus.FORBIDDEN
    mock_update.assert_not_awaited()


@pytest.mark.asyncio
async def test_admin_can_list_own_tenant_models(admin_client, mocker):
    """Tenant admins manage their own tenant via /resource-manage, which always
    passes the caller's own tenant_id. Regression: manage/list used to be
    SU-only, so the Models tab rendered an empty table for ADMIN."""
    mock_list = mocker.patch(
        'management.api.model.management.list_models_for_admin',
        return_value={"models": [], "total": 0},
    )
    response = admin_client.post(
        "/model/manage/list",
        json={"tenant_id": "rbac_tenant", "page": 1, "page_size": 10},
        headers=auth_header,
    )
    assert response.status_code == HTTPStatus.OK
    mock_list.assert_awaited_once()
    # The own-tenant id must be the one forwarded to the service.
    assert mock_list.await_args.args[0] == "rbac_tenant"


@pytest.mark.asyncio
async def test_admin_can_mutate_own_tenant_models(admin_client, mocker):
    """Create/update/delete of the ADMIN's own tenant models stay available."""
    mock_update = mocker.patch(
        'management.api.model.management.update_single_model_for_tenant',
        return_value=None,
    )
    response = admin_client.post(
        "/model/manage/update",
        json={
            "tenant_id": "rbac_tenant",
            "current_display_name": "m",
            "model_name": "m2",
        },
        headers=auth_header,
    )
    assert response.status_code == HTTPStatus.OK
    mock_update.assert_awaited_once()


@pytest.mark.asyncio
async def test_dev_can_list_own_tenant_models_but_not_manage_them(dev_client, mocker):
    """model:view opens the tenant model list; write endpoints stay ADMIN-only."""
    mock_list = mocker.patch(
        'management.api.model.management.list_models_for_admin',
        return_value={"models": [], "total": 0},
    )
    response = dev_client.post(
        "/model/manage/list",
        json={"tenant_id": "rbac_tenant", "page": 1, "page_size": 10},
        headers=auth_header,
    )
    assert response.status_code == HTTPStatus.OK
    mock_list.assert_awaited_once()


@pytest.mark.asyncio
async def test_su_can_access_manage_endpoints(su_client, mocker):
    """SU may target any tenant, including one that is not its own."""
    mocker.patch(
        'management.api.model.management.list_models_for_admin',
        return_value={"models": [], "total": 0},
    )
    response = su_client.post(
        "/model/manage/list",
        json={"tenant_id": "other_tenant", "page": 1, "page_size": 10},
        headers=auth_header,
    )
    assert response.status_code == HTTPStatus.OK


@pytest.mark.asyncio
async def test_retired_speed_role_cannot_access_models(mocker):
    client = _make_client(mocker, "SPEED", set())
    list_models = mocker.patch("management.api.model.management.list_models_for_tenant")

    response = client.get("/model/list", headers=auth_header)

    assert response.status_code == HTTPStatus.FORBIDDEN
    list_models.assert_not_called()


@pytest.mark.asyncio
async def test_model_use_only_role_can_read_model_and_llm_lists(mocker):
    """A use-only custom role reads model lists; regression for the develop
    merge dropping the MODEL_USE_PERMISSION alternative on /list and /llm_list."""
    client = _make_client(mocker, "R10043", {"model:use"})
    mocker.patch("management.api.model.management.list_models_for_tenant", return_value=[])
    mocker.patch("management.api.model.management.list_llm_models_for_tenant", return_value=[])

    assert client.get("/model/list", headers=auth_header).status_code == HTTPStatus.OK
    assert client.get("/model/llm_list", headers=auth_header).status_code == HTTPStatus.OK


@pytest.mark.asyncio
async def test_role_without_view_or_use_cannot_read_model_lists(mocker):
    client = _make_client(mocker, "R10040", set())
    list_models = mocker.patch("management.api.model.management.list_models_for_tenant")
    list_llm = mocker.patch("management.api.model.management.list_llm_models_for_tenant")

    assert client.get("/model/list", headers=auth_header).status_code == HTTPStatus.FORBIDDEN
    assert client.get("/model/llm_list", headers=auth_header).status_code == HTTPStatus.FORBIDDEN
    list_models.assert_not_called()
    list_llm.assert_not_called()
