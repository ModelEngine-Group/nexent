# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Explicit exposure preserves registered APIs and denies accidental publication."""

import ast
import json
from pathlib import Path

import httpx
import pytest

from gateway.application import create_gateway_app
from gateway.utils.configuration import GatewaySettings
from gateway.exposure.registry import ExposureRegistry, default_registry
from gateway.proxy.routing import select_upstream


def document():
    return {"version": 1, "revision": "test-v1", "routes": [
        {"route_id": "models", "method": "GET", "path": "/api/models/{model_id}",
         "transport": "http", "target": "management", "credential_kinds": ["session"]}]}


@pytest.mark.parametrize("update", [
    {"method": "get"}, {"method": []}, {"target": "http://evil"}, {"path": "/api/*"},
    {"path": "/api/internal/secret"}, {"credential_kinds": []}, {"credential_kinds": [{}]},
    {"credential_kinds": ["session", "session"]}, {"transport": "tcp"},
    {"credential_kinds": ["anonymous"]}, {"credential_kinds": ["api_key"]},
    {"method": "POST", "transport": "websocket"}, {"path": "/api/{rest:path}"},
    {"upstream_url": "http://evil"},
])
def test_invalid_entries_fail_closed(update):
    data = document()
    data["routes"][0].update(update)
    with pytest.raises(ValueError):
        ExposureRegistry(data)


def test_duplicate_and_equivalent_parameter_templates_fail_closed():
    for path in ("/api/models/{model_id}", "/api/models/{other}"):
        data = document()
        data["routes"].append({**data["routes"][0], "route_id": "other", "path": path})
        with pytest.raises(ValueError):
            ExposureRegistry(data)


@pytest.mark.parametrize("update", [{"version": True}, {"revision": ""}, {"routes": []}])
def test_invalid_document_fails_at_startup(update):
    data = document()
    data.update(update)
    with pytest.raises(ValueError):
        ExposureRegistry(data)


def test_sandbox_allowlist_only_exposes_session_read_and_update_to_ops():
    registry = default_registry()
    path = "/api/system_configurations/sandbox_network_allowlist"
    for method in ("GET", "PUT"):
        route = registry.match(method, path)
        assert route is not None
        assert (route.target, route.credential_kinds) == ("ops", ("session",))
    for method in ("POST", "PATCH", "DELETE"):
        assert registry.match(method, path) is None
    assert registry.match("GET", path, transport="websocket") is None


def test_snapshot_keeps_all_original_northbound_contracts():
    baseline = json.loads((Path(__file__).parents[1] / "management/gateway_route_baseline.json").read_text())
    registry = default_registry()
    public = [row for row in baseline if "internal" not in row[1].split("/")]
    assert len(public) == 31
    runtime_paths = {
        "/nb/v1/chat/run", "/nb/v1/chat/stop/{conversation_id}",
        "/nb/a2a/{endpoint_id}/message:send", "/nb/a2a/{endpoint_id}/message:stream", "/nb/a2a/{endpoint_id}/v1",
    }
    for method, path, _ in public:
        route = registry.match(method, path)
        expected = "runtime" if path in runtime_paths else "management"
        assert route and route.target == expected, (method, path)


@pytest.mark.parametrize("method,path,target", [
    ("GET", "/api/model/list", "management"), ("POST", "/api/users/list", "management"),
    ("POST", "/api/skills/nl2skill/run", "runtime"),
    ("POST", "/api/agent/nl2agent/run", "runtime"),
    ("POST", "/api/agent-evaluations/trial-run", "runtime"),
    ("POST", "/api/agent/run", "runtime"), ("GET", "/api/conversation/list", "management"),
    ("GET", "/api/agent/stop/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "runtime"),
    ("GET", "/api/conversation/workbench_pins", "management"),
    ("PUT", "/api/conversation/42/workbench_pin", "management"),
    ("POST", "/api/share/conversation/42", "management"),
    ("GET", "/api/share/token", "management"),
    ("GET", "/api/share/token/assets/file/download", "management"),
    ("GET", "/api/share/token/assets/file/preview", "management"),
    ("POST", "/api/internal/agentos/v1/compat/agent/run", None),
    ("POST", "/api/internal/agentos/v1/compat/agent/background", None),
    ("POST", "/api/internal/agentos/v1/compat/agent/inspect", None),
    ("POST", "/api/internal/agentos/v1/memory/stored", None),
    ("POST", "/api/agent/automations/42/run", "runtime"),
    ("POST", "/api/agent/automations/runs/42/cancel", "runtime"),
    ("GET", "/api/conversation/42/automation", "management"),
    ("POST", "/api/file/storage", "management"), ("GET", "/api/file/storage", "management"),
    ("GET", "/api/file/knowledge/content", "management"),
    ("POST", "/api/file/knowledge/content", "management"),
    ("POST", "/nb/v1/chat/run", "runtime"), ("GET", "/nb/v1/chat/run", None),
    ("POST", "/api/nb/v1/chat/run", "runtime"),
    ("GET", "/nb/v1/chat/stop/42", "runtime"), ("GET", "/api/nb/v1/chat/stop/42", "runtime"),
    ("GET", "/nb/v1/knowledge-bases/kb-42/images/picture.png/download", "management"),
    ("GET", "/api/nb/v1/knowledge-bases/kb-42/images/picture.png/download", None),
    ("POST", "/nb/a2a/agent/message:send", "runtime"), ("POST", "/api/nb/a2a/agent/message:send", "runtime"),
    ("POST", "/nb/a2a/agent/message:stream", "runtime"), ("POST", "/api/nb/a2a/agent/message:stream", "runtime"),
    ("POST", "/nb/a2a/agent/v1", "runtime"), ("POST", "/api/nb/a2a/agent/v1", "runtime"),
    ("GET", "/nb/a2a/agent/tasks/task", "management"), ("GET", "/api/nb/a2a/agent/tasks/task", "management"),
    ("HEAD", "/api/model/list", None), ("GET", "/api/not-registered", None),
])
def test_regular_backend_and_northbound_have_explicit_targets(method, path, target):
    assert select_upstream(method, path) == target


def test_conversation_share_and_pins_are_mounted_by_management():
    root = Path(__file__).resolve().parents[3] / "backend"
    owners = {"workbench_pins_router", "conversation_share_router"}
    for service, expected in (("management", owners), ("runtime", set())):
        entry = "api/system/application.py" if service == "management" else "api/application.py"
        tree = ast.parse((root / service / entry).read_text(encoding="utf-8"))
        mounted = {
            node.args[0].id
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "include_router" and node.args and isinstance(node.args[0], ast.Name)
        }
        assert mounted & owners == expected


def test_conversation_snapshot_target_matches_the_mounting_service():
    """Every conversation row must point at the service that mounts its router.

    The conversation router is mounted by exactly one service. Rows generated
    from its source file previously straddled both upstreams: the subset marked
    ``management`` 404'd while its siblings answered 200, which broke the model
    preference panel and turned clarification cards read-only. Keep the snapshot
    target and the real mount point tied together so a router move cannot leave
    a subset of rows behind.
    """
    root = Path(__file__).resolve().parents[3] / "backend"
    mount_owner = {}
    for service in ("management", "runtime", "ops"):
        entry = "api/system/application.py" if service == "management" else "api/application.py"
        tree = ast.parse((root / service / entry).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "include_router" and node.args):
                continue
            argument = node.args[0]
            names = [argument.id] if isinstance(argument, ast.Name) else []
            names += [keyword.value.id for keyword in node.keywords
                      if isinstance(keyword.value, ast.Name) and getattr(keyword, "arg", None) is None]
            for name in names:
                if "conversation" in name.lower():
                    mount_owner[name] = service

    snapshot = json.loads(
        (Path(__file__).resolve().parents[3] / "backend/gateway/exposure/registry.json").read_text(encoding="utf-8"))
    conversation_rows = [row for row in snapshot["routes"]
                         if row.get("source", "").endswith("conversation/management.py")]
    assert conversation_rows
    assert {row["target"] for row in conversation_rows} == {"management"}, sorted(
        {row["target"] for row in conversation_rows})
    assert "management" in mount_owner.values()


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/model/model_profiles"),
    ("GET", "/api/model/provider_profiles"),
    ("GET", "/api/model/profile_protocols"),
    ("POST", "/api/model/outlet_validations"),
    ("POST", "/api/model/outlets"),
    ("PATCH", "/api/model/outlets/7"),
    ("GET", "/api/ops/authorization"),
    ("GET", "/api/ops/scope"),
    ("GET", "/api/indices/kb/documents/error-info"),
    ("POST", "/api/indices/catalog/statistics"),
    ("GET", "/api/indices/kb/deletion"),
    ("POST", "/api/aidp-mgmt/knowledge-bases/kb/graph/triples"),
    ("POST", "/api/aidp-mgmt/knowledge-bases/kb/graph/triples/delete"),
    ("POST", "/api/aidp-mgmt/knowledge-bases/kb/graph/triples/query"),
    ("POST", "/api/aidp-mgmt/knowledge-bases/kb/graph/triples/export"),
    ("POST", "/api/aidp-mgmt/knowledge-bases/kb/graph/triples/preview"),
    ("POST", "/api/aidp-mgmt/knowledge-bases/kb/graph/alias-mappings"),
    ("POST", "/api/aidp-mgmt/knowledge-bases/kb/graph/alias-mappings/query"),
    ("GET", "/api/tag-libraries/documents/assignments"),
    ("PUT", "/api/tag-libraries/documents/assignments"),
])
def test_web_features_are_exposed_only_to_sessions(method, path):
    match = default_registry().match(method, path)
    assert match.target == "management"
    assert match.credential_kinds == ("session",)


def test_triples_do_not_expose_graph_statistics():
    assert default_registry().match("POST", "/api/aidp-mgmt/knowledge-bases/kb/graph/statistics") is None


@pytest.mark.parametrize("operation", [
    "knowledge_recommendations", "resource_installations", "resource_installation_attempts", "resource_links",
])
def test_nl2agent_card_operations_have_explicit_session_routes(operation):
    path = f"/api/agent/nl2agent/{operation}"
    match = default_registry().match("POST", path)
    assert match is not None
    assert match.target == "management" and match.credential_kinds == ("session",)
    assert default_registry().match("GET", path) is None
    assert default_registry().match("GET", path, transport="websocket") is None

WEB_CREATOR_OPERATIONS = [
    ("GET", "/api/users/{user_id}/assignable_roles", "management"),
    ("GET", "/api/ops/v1/monitoring/token-usage/users", "ops"),
    ("GET", "/api/ops/v1/monitoring/token-usage/users/{user_id}", "ops"),
    ("POST", "/api/conversation/{conversation_id}/creation_mode_responses", "management"),
    ("GET", "/api/conversation/creator_histories", "management"),
    ("PATCH", "/api/conversation/{conversation_id}/target", "management"),
    ("POST", "/api/conversation/branch", "management"),
    ("GET", "/api/conversation/{conversation_id}/model_preferences", "management"),
    ("PATCH", "/api/conversation/{conversation_id}/model_preferences", "management"),
    ("GET", "/api/conversation/{conversation_id}/model_preferences/{model_id}", "management"),
    ("PATCH", "/api/conversation/{conversation_id}/model_preferences/{model_id}", "management"),
]


@pytest.mark.parametrize("method,template,target", WEB_CREATOR_OPERATIONS)
def test_web_creator_operations_have_precise_session_exposures(method, template, target):
    path = template.format(user_id="member", conversation_id=42, model_id=7)
    registry = default_registry()
    match = registry.match(method, path)
    assert match is not None
    assert (match.path, match.target, match.credential_kinds) == (template, target, ("session",))
    assert registry.match("HEAD", path) is None
    assert registry.match("GET", path, transport="websocket") is None


@pytest.mark.parametrize("method,template,target", WEB_CREATOR_OPERATIONS)
@pytest.mark.asyncio
async def test_web_creator_operations_reject_anonymous_before_upstream(method, template, target):
    async def forbidden(*args, **kwargs):
        pytest.fail("Anonymous operation reached identity storage")

    def upstream(request):
        pytest.fail("Anonymous operation reached a business handler")

    app = create_gateway_app(authentication=True, settings=GatewaySettings(jwt_secret="fixture"),
                             identity_lookup=forbidden, transport=httpx.MockTransport(upstream))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://edge") as client:
            response = await client.request(method, template.format(user_id="member", conversation_id=42, model_id=7))
            assert response.status_code == 401


@pytest.mark.parametrize("method,path", [
    ("POST", "/api/trajectory/conversations/123/export"),
    ("POST", "/api/trajectory/import"),
    ("GET", "/api/trajectory/imports"),
    ("POST", "/api/trajectory/imports"),
    ("GET", "/api/trajectory/imports/123"),
    ("DELETE", "/api/trajectory/imports/123"),
])
def test_trajectory_archives_are_routed_to_ops_only_for_sessions(method, path):
    match = default_registry().match(method, path)
    assert match is not None
    assert match.target == "ops"
    assert match.credential_kinds == ("session",)
    assert default_registry().match("PATCH", path) is None


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/ops/v1/monitoring/models"),
    ("GET", "/api/ops/v1/monitoring/models/summary"),
    ("GET", "/api/ops/v1/monitoring/models/trends"),
    ("GET", "/api/ops/v1/monitoring/models/rankings"),
    ("POST", "/api/ops/v1/monitoring/models/refresh"),
    ("GET", "/api/ops/v1/monitoring/models/refreshes/r-1"),
    ("GET", "/api/ops/v1/monitoring/mcp-tools"),
    ("GET", "/api/ops/v1/monitoring/mcp-tools/summary"),
    ("GET", "/api/ops/v1/monitoring/mcp-tools/rankings"),
    ("GET", "/api/ops/v1/monitoring/mcp-tools/trends"),
    ("POST", "/api/ops/v1/monitoring/mcp-tools/refresh"),
    ("GET", "/api/ops/v1/monitoring/mcp-tools/refreshes/r-1"),
    ("GET", "/api/ops/v1/monitoring/mcp-tools/catalog"),
    ("GET", "/api/ops/v1/monitoring/mcp-tools/overview"),
])
def test_ops_monitoring_routes_reach_ops_only_for_sessions(method, path):
    match = default_registry().match(method, path)
    assert match is not None
    assert match.target == "ops"
    assert match.credential_kinds == ("session",)
    assert default_registry().match("PATCH", path) is None


@pytest.mark.parametrize("method,path", [
    ("GET", "/nb/v1/monitoring/models"),
    ("GET", "/nb/v1/monitoring/models/summary"),
    ("GET", "/nb/v1/monitoring/models/trends"),
    ("GET", "/nb/v1/monitoring/models/rankings"),
    ("POST", "/nb/v1/monitoring/models/refresh"),
    ("GET", "/nb/v1/monitoring/models/refreshes/r-1"),
    ("GET", "/nb/v1/monitoring/skills"),
    ("POST", "/nb/v1/monitoring/skills/refresh"),
    ("GET", "/nb/v1/monitoring/agents"),
    ("GET", "/nb/v1/monitoring/agents/rankings"),
    ("GET", "/nb/v1/monitoring/mcp-tools"),
    ("GET", "/nb/v1/monitoring/mcp-tools/catalog"),
    ("GET", "/nb/v1/monitoring/mcp-tools/overview"),
    ("POST", "/nb/v1/monitoring/mcp-tools/refresh"),
])
def test_nb_ops_monitoring_mirror_reaches_ops_for_api_keys(method, path):
    """The /nb mirror of the monitoring surface is API-key only and ops-owned."""
    match = default_registry().match(method, path)
    assert match is not None
    assert match.target == "ops"
    assert match.credential_kinds == ("api_key",)
    # The internal session lane stays the only PATCH-free surface; the mirror
    # never widens into other credential kinds.
    assert default_registry().match("PATCH", path) is None


def test_nb_ops_monitoring_rows_can_be_emergency_excluded_by_capability(monkeypatch):
    """The hand-written rows carry capability ids for the kill switch."""
    import gateway.exposure.registry as registry_module

    snapshot = Path(registry_module.__file__).with_name("registry.json")
    document = json.loads(snapshot.read_text(encoding="utf-8"))
    rows = [row for row in document["routes"] if row["path"].startswith("/nb/v1/monitoring/")]
    assert rows and all(row.get("capability_id", "").startswith("monitoring.") for row in rows)

    import gateway.utils.configuration as configuration

    settings = configuration.load_settings(
        {**dict(GATEWAY_AUTH_ENABLED="true"), "GATEWAY_NB_EXCLUDED_CAPABILITIES": "monitoring.models.refresh"}
    )
    monkeypatch.setattr(configuration, "load_settings", lambda: settings)
    registry_module.default_registry.cache_clear()
    try:
        excluded = registry_module.default_registry()
        assert excluded.match("POST", "/nb/v1/monitoring/models/refresh") is None
        assert excluded.match("GET", "/nb/v1/monitoring/models") is not None
    finally:
        registry_module.default_registry.cache_clear()


def test_http_and_websocket_do_not_share_an_implicit_get_grant():
    assert select_upstream("GET", "/api/voice/stt/ws") is None
    assert select_upstream("GET", "/api/voice/stt/ws", transport="websocket") == "runtime"
    assert select_upstream("GET", "/api/model/list", transport="websocket") is None


@pytest.mark.parametrize("service", ["runtime", "management"])
def test_thread_capacity_is_a_read_only_session_route(service):
    path = f"/api/ops/v1/thread-capacity/{service}"
    registry = default_registry()
    route = registry.match("GET", path)
    assert route is not None
    assert route.target == service
    assert route.credential_kinds == ("session",)
    assert registry.match("POST", path) is None


@pytest.mark.parametrize("path,raw", [
    ("/api/internal/thread-capacity", None), ("/api/../models/x", None),
    ("/api//models/x", None), ("/api/models\\x", None),
    ("/api/models/x", b"/api/models/a%2fb"), ("/api/models/%2f", b"/api/models/%252f"),
])
def test_ambiguous_paths_never_match(path, raw):
    assert ExposureRegistry(document()).match("GET", path, raw_path=raw) is None


def test_literal_route_wins_over_parameter_route_independent_of_order():
    data = document()
    data["routes"].append({**data["routes"][0], "route_id": "list", "path": "/api/models/list", "target": "runtime"})
    assert ExposureRegistry(data).match("GET", "/api/models/list").target == "runtime"


def test_existing_numeric_and_name_routes_keep_deterministic_converter_priority():
    data = document()
    data["routes"].append({**data["routes"][0], "route_id": "numeric", "path": "/api/models/{id:int}"})
    registry = ExposureRegistry(data)
    assert registry.match("GET", "/api/models/12").route_id == "numeric"
    assert registry.match("GET", "/api/models/name").route_id == "models"


@pytest.mark.asyncio
async def test_denial_happens_before_credentials_upstream_and_cors(monkeypatch):
    calls = []

    async def forbidden(*args, **kwargs):
        pytest.fail("Unregistered request reached credential lookup")

    monkeypatch.setattr("gateway.application.resolve_identity", forbidden)
    app = create_gateway_app(authentication=True, transport=httpx.MockTransport(lambda request: calls.append(request)),
                             settings=GatewaySettings(jwt_secret="fixture"), identity_lookup=forbidden)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://edge") as client:
            for method, path in [("GET", "/api/not-registered"), ("GET", "/nb/v1/chat/run"),
                                 ("GET", "/api/internal/thread-capacity"), ("GET", "/api/voice/stt/ws"),
                                 ("POST", "/api/prompt/generate"),
                                 ("POST", "/api/prompt/optimize"),
                                 ("POST", "/api/prompt/optimize/badcase"),
                                 ("POST", "/api/prompt/optimize/from_debug")]:
                response = await client.request(method, path, headers={"Authorization": "Bearer forged"})
                assert response.status_code == 404
            headers = {"Origin": "https://frontend.test", "Access-Control-Request-Method": "POST"}
            assert (await client.options("/api/not-registered", headers=headers)).status_code == 404
            assert (await client.options("/api/user/signin", headers=headers)).status_code == 200
    assert calls == []


def test_registry_cannot_be_changed_by_mutating_its_input():
    data = document()
    registry = ExposureRegistry(data)
    data["routes"][0]["credential_kinds"].append("api_key")
    data["routes"].clear()
    assert registry.match("GET", "/api/models/test").credential_kinds == ("session",)


@pytest.mark.asyncio
async def test_file_fetch_routes_ticket_and_optional_api_key_without_opening_other_routes():
    calls, identities = [], []

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"delegated"

    def downstream(request):
        calls.append(request)
        return httpx.Response(200, stream=Body())

    async def lookup(query):
        identities.append(query)
        return {"user_id": "u", "tenant_id": "t", "kind": "api_key"}

    app = create_gateway_app(authentication=True, transport=httpx.MockTransport(downstream),
                             settings=GatewaySettings(jwt_secret="fixture"), identity_lookup=lookup)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://edge",
    ) as client:
        for path in ("/api/nb/v1/file/fetch", "/nb/v1/file/fetch"):
            response = await client.get(path, params={"presigned_url": "nxo1.opaque"})
            assert response.status_code == 200
            assert calls[-1].url.path == "/nb/v1/file/fetch"
            assert calls[-1].url.params["presigned_url"] == "nxo1.opaque"
        assert identities == []
        response = await client.get("/api/nb/v1/file/fetch", params={"presigned_url": "legacy"},
                                    headers={"Authorization": "Bearer supplied-api-key"})
        assert response.status_code == 200
        assert [identity["access_key"] for identity in identities] == ["supplied-api-key"]
        assert (await client.get("/api/nb/v1/models")).status_code == 401

@pytest.mark.parametrize("method", ["GET", "PUT"])
def test_tenant_memory_switch_has_precise_session_exposure(method):
    route = default_registry().match(method, "/api/memory/config/tenant-switch")
    assert route is not None and route.target == "management"
    assert route.credential_kinds == ("session",)
    assert default_registry().match("POST", "/api/memory/config/tenant-switch") is None


@pytest.mark.parametrize("method", ["GET", "PUT"])
@pytest.mark.asyncio
async def test_tenant_memory_switch_rejects_anonymous_before_upstream(method):
    async def forbidden(*args, **kwargs):
        pytest.fail("Anonymous tenant settings request reached identity storage")

    def upstream(request):
        pytest.fail("Anonymous tenant settings request reached a business handler")

    app = create_gateway_app(authentication=True, settings=GatewaySettings(jwt_secret="fixture"),
                             identity_lookup=forbidden, transport=httpx.MockTransport(upstream))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.request(method, "/api/memory/config/tenant-switch")
    assert response.status_code == 401


@pytest.mark.parametrize("prefix", ["", "/api"])
def test_presigned_file_proxy_only_allows_anonymous_get(prefix):
    from permission.identity.policy import is_public_request

    path = prefix + "/nb/v1/file/fetch"
    route = default_registry().match("GET", path)
    assert route.target == "management"
    assert "anonymous" in route.credential_kinds
    assert is_public_request("GET", path)
    assert not is_public_request("POST", path)
    assert not is_public_request("GET", prefix + "/nb/v1/file/download")


@pytest.mark.parametrize("resource", ["agent", "skill"])
def test_repository_exposes_list_and_detail_without_tag_statistics(resource):
    registry = default_registry()
    path = f"/api/repository/{resource}"
    assert registry.match("GET", path).target == "management"
    assert registry.match("GET", f"{path}/7").target == "management"
    assert not any(route.method == "GET" and route.path == f"{path}/tags" for route in registry.routes)


def test_local_skill_delete_is_session_only_and_method_scoped():
    registry = default_registry()
    path = "/api/repository/skill/local/130"
    route = registry.match("DELETE", path)
    assert route is not None
    assert (route.target, route.credential_kinds) == ("management", ("session",))
    for method in ("GET", "POST", "PUT", "PATCH"):
        assert registry.match(method, path) is None
    assert registry.match("DELETE", path + "/extra") is None
