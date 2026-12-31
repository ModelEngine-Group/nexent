# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Tenant OpenAPI refresh must publish only a successfully mounted target."""

import httpx
import pytest

from backend.mcp import launcher


INVALID = {"openapi": "3.0.3", "foo": "bar"}


def service(name, operation="ping"):
    return {
        "mcp_service_name": name,
        "update_time": "2026-12-30T00:00:00Z",
        "server_url": "https://example.invalid",
        "openapi_json": {
            "openapi": "3.0.3",
            "info": {"title": "Probe", "version": "1"},
            "paths": {"/ping": {"get": {"operationId": operation, "responses": {"200": {"description": "OK"}}}}},
        },
    }


@pytest.fixture
def records(monkeypatch):
    rows = [{**service("existing"), "id": 1}, {**service("target", "previous"), "id": 2}]
    monkeypatch.setattr(launcher, "query_available_openapi_services", lambda tenant_id: rows)
    monkeypatch.setattr(launcher, "_tenant_mcp_servers", {})
    monkeypatch.setattr(launcher, "_tenant_mcp_apps", {})
    monkeypatch.setattr(launcher, "_mcp_management_app", None)
    return rows


@pytest.mark.asyncio
@pytest.mark.parametrize("spec", [INVALID, {}, None], ids=["conversion-error", "empty", "missing-row"])
async def test_failed_target_keeps_published_tenant_and_reports_failure(records, spec, mocker):
    launcher.refresh_openapi_services_by_tenant("tenant")
    previous = launcher._tenant_mcp_servers["tenant"]
    previous_app = launcher._tenant_mcp_apps["tenant"]
    if spec is None:
        records.pop()
    else:
        records[1]["openapi_json"] = spec
    register = mocker.patch.object(launcher, "register_openapi_service", wraps=launcher.register_openapi_service)
    transport = httpx.ASGITransport(app=launcher.get_mcp_management_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://mcp") as client:
        response = await client.post(
            "/tools/openapi_service/refresh", params={"tenant_id": "tenant", "target_service_name": "target"}
        )

    assert response.status_code == 200
    assert response.json()["data"]["target_registered"] is False
    assert "foo" not in response.text
    assert launcher._tenant_mcp_servers["tenant"] is previous
    assert launcher._tenant_mcp_apps["tenant"] is previous_app
    assert all(call.args[0] == "target" for call in register.call_args_list)


@pytest.mark.asyncio
@pytest.mark.parametrize("warm", [False, True], ids=["cold", "warm"])
async def test_successful_target_ignores_other_failure_and_preserves_available_services(records, warm):
    if warm:
        launcher.refresh_openapi_services_by_tenant("tenant")
        previous = launcher._tenant_mcp_servers["tenant"]._nexent_openapi_services
    records[1] = service("target", "replacement")
    records.insert(0, {**service("broken"), "openapi_json": INVALID})

    result = launcher.refresh_openapi_services_by_tenant("tenant", target_service_name="target")

    assert result["target_registered"] is True
    assert result["skipped"] == 1
    registry = launcher._tenant_mcp_servers["tenant"]._nexent_openapi_services
    assert set(registry) == {"existing", "target"}
    assert set(await registry["target"].get_tools()) == {"replacement"}
    if warm:
        assert registry["existing"] is previous["existing"]


def test_full_refresh_falls_back_only_to_the_same_available_service(records):
    records.append({**service("removed"), "id": 3})
    launcher.refresh_openapi_services_by_tenant("tenant")
    previous = launcher._tenant_mcp_servers["tenant"]._nexent_openapi_services
    records.pop()
    records[0].update(openapi_json=INVALID, update_time="2026-12-30T00:00:00.100000Z")
    records[1].update(id=4, openapi_json=INVALID)

    result = launcher.refresh_openapi_services_by_tenant("tenant")

    assert result == {"registered": 0, "skipped": 2, "total": 2}
    registry = launcher._tenant_mcp_servers["tenant"]._nexent_openapi_services
    assert registry == {"existing": previous["existing"]}


def test_full_refresh_drops_rolled_back_mount_when_restored_record_is_invalid(records):
    records[1]["update_time"] = "2026-12-30T00:00:00.100000Z"
    launcher.refresh_openapi_services_by_tenant("tenant", target_service_name="target")
    records[1].update(openapi_json=INVALID, update_time="2026-12-30T00:00:00Z")

    launcher.refresh_openapi_services_by_tenant("tenant")

    assert set(launcher._tenant_mcp_servers["tenant"]._nexent_openapi_services) == {"existing"}


def test_targeted_refresh_reloads_another_service_after_credentials_change(records, mocker):
    launcher.refresh_openapi_services_by_tenant("tenant")
    records[0].update(
        update_time="2026-12-30T00:00:01Z", server_url="https://changed.invalid", headers_template={"X-Example": "new"}
    )
    register = mocker.patch.object(launcher, "register_openapi_service", wraps=launcher.register_openapi_service)

    launcher.refresh_openapi_services_by_tenant("tenant", target_service_name="target")

    assert any(
        call.args[0] == "existing" and call.args[2:] == ("https://changed.invalid", {"X-Example": "new"})
        for call in register.call_args_list
    )


def test_app_build_failure_does_not_publish_a_partial_replacement(records, mocker):
    launcher.refresh_openapi_services_by_tenant("tenant")
    previous = launcher._tenant_mcp_servers["tenant"]
    previous_app = launcher._tenant_mcp_apps["tenant"]
    mocker.patch.object(launcher, "_build_tenant_mcp_app", side_effect=RuntimeError("app unavailable"))

    with pytest.raises(RuntimeError, match="app unavailable"):
        launcher.refresh_openapi_services_by_tenant("tenant", target_service_name="target")

    assert launcher._tenant_mcp_servers["tenant"] is previous
    assert launcher._tenant_mcp_apps["tenant"] is previous_app


def test_mount_failure_does_not_register_service(records, mocker):
    server = launcher.FastMCP("tenant")
    server._nexent_openapi_services = {}
    mocker.patch.object(server, "mount", side_effect=RuntimeError("mount rejected"))

    assert not launcher.register_openapi_service(
        "target", records[1]["openapi_json"], records[1]["server_url"], {}, mcp_server=server, tenant_id="tenant"
    )
    assert server._nexent_openapi_services == {}
