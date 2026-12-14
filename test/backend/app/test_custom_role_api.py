# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""HTTP contracts of role management for the role list, editor and member drawers."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts.errors.exceptions import ForbiddenError, NotFoundException, ValidationError
from management.api.identity import role


@pytest.fixture
def client(mocker):
    app = FastAPI()
    app.include_router(role.router)
    mocker.patch.object(role, "get_current_user_context", return_value=("u1", "t", ("ADMIN",)))
    return TestClient(app)


ROUTES = [
    ("post", "/roles/list", "list_roles", {"page": 2, "page_size": 3}, {"roles": [], "total": 4}),
    ("get", "/roles/options", "get_role_options", {}, []),
    ("get", "/roles/R10001", "get_role_detail", {}, {"role_id": "R10001"}),
    ("get", "/roles/R10001/users", "list_role_members", {}, {"users": [], "total": 0}),
    ("post", "/roles/R10001/users", "bind_role_users", {"user_ids": ["a"]}, {"bound": ["a"]}),
    ("delete", "/roles/R10001/users/a", "unbind_role_user", {}, {"roles": ["DEV"]}),
    ("post", "/roles", "create_role", {"role_name": "editor"}, {"role_id": "R10001"}),
    ("put", "/roles/R10001", "update_role", {"description": "new"}, {"description": "new"}),
    ("delete", "/roles/R10001", "delete_role", {}, None),
]


def request(client, method, path, payload):
    values = {"tenant_id": "t", **payload}
    if method in ("post", "put"):
        return client.request(method, path, json=values)
    return client.request(method, path, params=values)


@pytest.mark.parametrize("method,path,service,payload,result", ROUTES)
def test_role_route_envelopes_and_errors(client, mocker, method, path, service, payload, result):
    handler = mocker.patch.object(role, service, return_value=result)
    response = request(client, method, path, payload)
    assert response.status_code == (201 if service == "create_role" else 200)
    assert handler.call_args.args[0] == ("ADMIN",)
    if service == "list_roles":
        assert response.json()["pagination"] == {"page": 2, "page_size": 3, "total": 4, "total_pages": 2}
    elif service == "list_role_members":
        assert response.json()["data"] == [] and response.json()["total"] == 0
        assert handler.call_args.args[-1] is None
        filtered = request(client, method, path, {"group_ids": [12, 34]})
        assert filtered.status_code == 200 and handler.call_args.args[-1] == [12, 34]
        assert request(client, method, path, {"group_ids": "invalid"}).status_code == 422
    elif service == "delete_role":
        assert response.json()["data"] == {"role_id": "R10001"}
    else:
        assert response.json()["data"] == result

    errors = [(ForbiddenError, 403)]
    if "R10001" in path:
        errors.append((NotFoundException, 404))
    if method != "get":
        errors.append((ValidationError, 400))
    for error, status in errors:
        handler.side_effect = error("role unavailable")
        denied = request(client, method, path, payload)
        assert denied.status_code == status
        assert "role unavailable" in denied.json()["detail"]


@pytest.mark.parametrize("payload", [{"page": 0}, {"page_size": 101}, {"sort_by": "bad"}, {"role_type": "other"}])
def test_invalid_list_query_is_not_executed(client, mocker, payload):
    list_roles = mocker.patch.object(role, "list_roles")
    assert request(client, "post", "/roles/list", payload).status_code == 422
    list_roles.assert_not_called()
