# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""The management group router and the pre-login config route as seen by the Gateway."""

import ast
import hashlib
import json
from pathlib import Path

import httpx
import pytest

from gateway.application import create_gateway_app
from gateway.utils.configuration import GatewaySettings
from gateway.exposure.registry import default_registry

BACKEND = Path(__file__).resolve().parents[3] / "backend"
SNAPSHOT = BACKEND / "gateway" / "exposure" / "registry.json"
GROUP_ROUTER = BACKEND / "management" / "api" / "identity" / "group.py"
HTTP_METHODS = {"get", "post", "put", "patch", "delete"}


def _snapshot_rows(method, path):
    document = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    return [row for row in document["routes"] if (row["method"], row["path"]) == (method, path)]


def _group_router_routes():
    """(method, public path) pairs declared by the group router, read without importing it.

    The Gateway mounts Management under /api, so a router path "/groups/x" is
    publicly reachable as "/api/groups/x".
    """
    tree = ast.parse(GROUP_ROUTER.read_text(encoding="utf-8"))
    prefix = ""
    routes = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            names = [target.id for target in node.targets if isinstance(target, ast.Name)]
            keywords = {keyword.arg: keyword.value for keyword in node.value.keywords}
            value = keywords.get("prefix")
            if "router" in names and isinstance(value, ast.Constant):
                prefix = value.value
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            if not (isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute)
                    and isinstance(decorator.func.value, ast.Name)
                    and decorator.func.value.id == "router"
                    and decorator.func.attr in HTTP_METHODS and decorator.args
                    and isinstance(decorator.args[0], ast.Constant)):
                continue
            routes.add((decorator.func.attr.upper(), "/api" + prefix + decorator.args[0].value))
    return sorted(routes)


def test_group_router_declares_the_expected_number_of_routes():
    """Guards the parametrized checks below against an empty route harvest."""
    assert len(_group_router_routes()) == 18


@pytest.mark.parametrize("method,path", _group_router_routes())
def test_every_group_router_route_reaches_the_gateway(method, path):
    """Each route the Management router answers is also exposed by the Gateway.

    Router registration alone does not expose a route: an unlisted path is
    answered with 404 before it reaches Management.
    """
    route = default_registry().match(method, path)

    assert route is not None, (method, path)
    assert route.target == "management"
    assert route.credential_kinds == ("session",)
    # A path without parameters must resolve to its own row. Borrowing a
    # parameterised sibling works only until that sibling changes or a
    # literal row with a different policy arrives.
    if "{" not in path:
        assert route.path == path, (method, path, route.path)


@pytest.mark.parametrize("method,path", [
    ("POST", "/api/groups/batch/delete"),
    ("PUT", "/api/groups/batch/parent"),
    ("POST", "/api/groups/delete-impact"),
    ("POST", "/api/groups/{group_id}/members/batch/delete"),
])
def test_group_batch_routes_have_their_own_snapshot_rows(method, path):
    rows = _snapshot_rows(method, path)

    assert len(rows) == 1
    assert rows[0]["transport"] == "http"
    assert rows[0]["target"] == "management"
    assert rows[0]["source"] == "backend/management/api/identity/group.py"
    assert rows[0]["credential_kinds"] == ["session"]


def test_batch_member_removal_row_is_the_digest_of_its_own_route():
    """The row is keyed by its method, path and transport, like every other row.

    A copied route_id from a neighbouring row would load a document with two
    different routes under one ID only until the registry validates it.
    """
    rows = _snapshot_rows("POST", "/api/groups/{group_id}/members/batch/delete")
    digest = hashlib.sha256(b"POST /api/groups/{group_id}/members/batch/delete http").hexdigest()

    assert rows[0]["route_id"] == f"route-{digest[:16]}"


def test_delete_impact_row_is_the_digest_of_its_own_route():
    """The hand-written preview row follows the same deterministic ID scheme."""
    rows = _snapshot_rows("POST", "/api/groups/delete-impact")
    digest = hashlib.sha256(b"POST /api/groups/delete-impact http").hexdigest()

    assert rows[0]["route_id"] == f"route-{digest[:16]}"


def test_group_parent_template_still_matches_a_group_id():
    route = default_registry().match("PUT", "/api/groups/7/parent")

    assert route is not None
    assert route.path == "/api/groups/{group_id}/parent"


def test_deployment_version_remains_reachable_without_a_session():
    """The login page reads the deployment version before anyone has signed in."""
    rows = _snapshot_rows("GET", "/api/tenant_config/deployment_version")

    assert [row["credential_kinds"] for row in rows] == [["anonymous", "session"]]
    route = default_registry().match("GET", "/api/tenant_config/deployment_version")
    assert route is not None
    assert route.credential_kinds == ("anonymous", "session")


def _gateway_app(*, identity_lookup=None, transport):
    return create_gateway_app(
        authentication=True,
        settings=GatewaySettings(jwt_secret="fixture"),
        identity_lookup=identity_lookup,
        transport=transport,
    )


@pytest.mark.parametrize("method,path,body", [
    ("POST", "/api/groups/batch/delete", {"group_ids": [7]}),
    ("PUT", "/api/groups/batch/parent", {"group_ids": [7], "parent_group_id": 9}),
    ("POST", "/api/groups/delete-impact", {"group_ids": [7]}),
    ("POST", "/api/groups/7/members/batch/delete", {"user_ids": ["a"]}),
])
@pytest.mark.asyncio
async def test_group_batch_routes_need_a_session_instead_of_being_unknown(method, path, body):
    """An anonymous batch request is refused for its missing session, not as an unknown route.

    Both answers were possible before the literal rows existed: an unlisted
    path is answered with 404, and a path borrowed by the {group_id} template
    depended on that template's policy.
    """
    async def forbidden(*args, **kwargs):
        pytest.fail("Anonymous group batch request reached identity storage")

    def upstream(request):
        pytest.fail("Anonymous group batch request reached a business handler")

    app = _gateway_app(identity_lookup=forbidden, transport=httpx.MockTransport(upstream))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.request(method, path, json=body)

    assert response.status_code == httpx.codes.UNAUTHORIZED


@pytest.mark.asyncio
async def test_deployment_version_is_forwarded_without_a_session():
    """The login page's config request reaches Management although nobody has signed in."""
    upstream_calls = []

    def upstream(request):
        upstream_calls.append(request)
        # The Gateway streams the upstream body, so the stub must stay unread.
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            stream=httpx.ByteStream(b'{"deployment_version":"full"}'),
        )

    async def no_session(*args, **kwargs):
        return None

    app = _gateway_app(identity_lookup=no_session, transport=httpx.MockTransport(upstream))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/api/tenant_config/deployment_version")

    assert response.status_code == httpx.codes.OK
    assert response.json() == {"deployment_version": "full"}
    assert len(upstream_calls) == 1


@pytest.mark.asyncio
async def test_batch_member_removal_is_forwarded_to_management_for_a_session(monkeypatch):
    """A signed-in request to the new route reaches Management with its selection in the body.

    Without a row of its own the Gateway would answer 404 before the request
    left it, whatever the Management router declares.
    """
    actor = {"kind": "session", "user_id": "admin-a", "tenant_id": "tenant-a", "roles": ["ADMIN"]}
    forwarded = []

    async def resolve(*args, **kwargs):
        return actor

    monkeypatch.setattr("gateway.application.resolve_identity", resolve)

    async def upstream(request):
        # The Gateway streams both bodies, so the request is read once here and
        # the response is handed over as a stream that is still unread.
        forwarded.append((request.method, request.url.path, await request.aread()))
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            stream=httpx.ByteStream(
                b'{"message":"Group members removed successfully",'
                b'"data":{"group_id":7,"removed_count":1,"requested_count":1}}'
            ),
        )

    app = _gateway_app(identity_lookup=resolve, transport=httpx.MockTransport(upstream))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/groups/7/members/batch/delete", json={"user_ids": ["a"]}
            )

    assert response.status_code == httpx.codes.OK
    assert response.json()["data"]["removed_count"] == 1
    assert forwarded == [("POST", "/api/groups/7/members/batch/delete", b'{"user_ids":["a"]}')]
