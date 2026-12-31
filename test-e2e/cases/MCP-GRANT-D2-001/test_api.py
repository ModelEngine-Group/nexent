# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""MCP service routes through the Gateway.

The case creates real groups and MCP services in temporary tenants. Every
service is created without the protocol health check, so no MCP endpoint is
needed. Every account, group and service belongs to the case and is removed
when it ends.
"""

from uuid import uuid4

import pytest

from shared.asset_registry import mark_asset_state, register_asset
from shared.factories.ownership import register_owned_http
from shared.factories.tenant import with_isolated_accounts
from shared.group_hierarchy import unique_name
from shared.http import assert_status, client

pytestmark = [pytest.mark.case_id("MCP-GRANT-D2-001"), pytest.mark.stage("D2")]

CASE_ID = "MCP-GRANT-D2-001"
SERVICES = "owned_mcp_services"
GROUPS = "owned_groups"
ADD = "/mcp/add"
UPDATE = "/mcp/update"
LIST = "/mcp/list"
GRANT_LIST = "/grant/list"
URL = "https://mcp.example.test/service"
UNKNOWN_ID = 10 ** 9

# The Management service keeps these bodies; the Gateway forwards them unchanged.
NOT_FOUND = {"message": "MCP record not found"}
NOT_EDITABLE = {"message": "No permission to edit this MCP service"}
INVALID_GRANT = {"message": {"code": "VALIDATION_ERROR"}}
ADDED = "Successfully added MCP service"
UPDATED = {"message": "Successfully updated MCP service", "status": "success"}
DELETED = {"message": "Successfully deleted MCP service", "status": "success"}


def grant(*items):
    """Build the grant field from ``(group_id, action)`` pairs."""
    return {"scope": "groups", "items": [{"group_id": group_id, "action": action} for group_id, action in items]}


async def request(identity, method, path, **kwargs):
    """Send one request in the session of ``identity``."""
    async with client("config", token=identity.access_token) as api:
        return await api.request(method, path, **kwargs)


async def create_group(admin, member):
    """Create one case-owned group of the admin's tenant that holds ``member``."""
    response = await request(admin, "POST", "/groups", json={
        "tenant_id": admin.tenant_id, "group_name": unique_name("mgd2001"), "user_ids": [member.user_id],
    })
    assert_status(response, 201)
    group_id = int(response.json()["data"]["group_id"])
    register_owned_http(admin, "owned_groups", group_id, f"/groups/{group_id}")
    return group_id


async def remove_group(admin, group_id):
    response = await request(admin, "DELETE", f"/groups/{group_id}")
    assert_status(response, (200, 404))
    mark_asset_state(GROUPS, str(group_id), "DELETED")


class Services:
    """Create MCP services as one owner and remove them when the test ends."""

    def __init__(self, owner):
        self.owner = owner
        self.ids = []
        self.names = {}

    async def create(self, label, **fields):
        """Create one service; ``fields`` are the grant-related request fields."""
        mcp_id = await self.send_create(label, **fields)
        register_asset(SERVICES, str(mcp_id), mcp_id, owner_case_id=CASE_ID, cleanup={
            "service": "config", "identity": self.owner.id, "method": "DELETE",
            "path": f"/mcp/{mcp_id}", "allowed_statuses": [200, 404],
        })
        self.ids.append(mcp_id)
        return mcp_id

    async def send_create(self, label, **fields):
        """Send one create request as the owner and return the ID of the created service."""
        name = f"mgd2001_{uuid4().hex[:8]}"
        response = await request(self.owner, "POST", ADD, json={
            "name": name, "server_url": URL, "description": f"Grant {label}", "skip_health_check": True, **fields,
        })
        assert_status(response, 200)
        body = response.json()
        assert (body["message"], body["status"]) == (ADDED, "success")
        mcp_id = int(body["mcp_id"])
        self.names[mcp_id] = name
        return mcp_id

    async def remove_all(self):
        for mcp_id in reversed(self.ids):
            response = await request(self.owner, "DELETE", f"/mcp/{mcp_id}")
            assert_status(response, (200, 404))
            mark_asset_state(SERVICES, str(mcp_id), "DELETED")
        self.ids = []


async def record(identity, mcp_id):
    """Return the record response of one service for ``identity``."""
    return await request(identity, "GET", f"/mcp/record/{mcp_id}")


async def listed(identity):
    """Return the services ``identity`` sees, keyed by ID."""
    response = await request(identity, "GET", LIST)
    assert_status(response, 200)
    return {item["mcp_id"]: item for item in response.json()["remote_mcp_server_list"]}


async def grants_of(identity, mcp_id):
    """Return the stored grants of one service as the grant list route reports them."""
    response = await request(identity, "GET", GRANT_LIST, params={"resource_type": "mcp", "resource_id": mcp_id})
    assert_status(response, 200)
    data = response.json()["data"]
    assert (data["resource_type"], str(data["resource_id"]), data["scope"]) == ("mcp", str(mcp_id), "groups")
    return sorted((item["group_id"], item["action"]) for item in data["items"])


async def grant_list(identity, mcp_id):
    """Return the grant list response of one service for ``identity``."""
    return await request(identity, "GET", GRANT_LIST, params={"resource_type": "mcp", "resource_id": mcp_id})


async def change(identity, services, mcp_id, **fields):
    """Send one update; the route needs the current name and URL of the service."""
    return await request(identity, "PUT", UPDATE, json={
        "mcp_id": mcp_id, "name": services.names[mcp_id], "server_url": URL, **fields,
    })


@pytest.mark.asyncio
@with_isolated_accounts
async def test_grant_field_decides_access(
    tenant_a_admin, tenant_a_user, tenant_a_dev, tenant_a_user2, tenant_b_admin,
):
    editors = await create_group(tenant_a_admin, tenant_a_user)
    viewers = await create_group(tenant_a_admin, tenant_a_dev)
    foreign = await create_group(tenant_b_admin, tenant_b_admin)
    owned = Services(tenant_a_admin)
    try:
        mcp_id = await owned.create("Shared", grant=grant((editors, "edit"), (viewers, "view")))
        shared = [(editors, "edit"), (viewers, "view")]

        # The creator edits, and the stored grants are exactly the requested ones.
        assert (await listed(tenant_a_admin))[mcp_id]["permission"] == "EDIT"
        assert await grants_of(tenant_a_admin, mcp_id) == shared
        # The member of the editor group edits; the member of the viewer group only views.
        # Both read the record and the grants and find the service with the same permission in the list.
        for member, permission in ((tenant_a_user, "EDIT"), (tenant_a_dev, "READ_ONLY")):
            response = await record(member, mcp_id)
            assert_status(response, 200)
            assert response.json()["mcp_name"] == owned.names[mcp_id]
            assert (await listed(member))[mcp_id]["permission"] == permission
            assert await grants_of(member, mcp_id) == shared

        # A member without a grant is not served the record or the grants and does not find the service.
        for path, read in (("record", record), ("grants", grant_list)):
            response = await read(tenant_a_user2, mcp_id)
            assert (response.status_code, response.json()) == (404, NOT_FOUND), path
        assert mcp_id not in await listed(tenant_a_user2)

        # An administrator of another tenant receives the answers for an unknown service.
        for caller, service in ((tenant_b_admin, mcp_id), (tenant_a_admin, UNKNOWN_ID)):
            for read in (record, grant_list):
                response = await read(caller, service)
                assert (response.status_code, response.json()) == (404, NOT_FOUND)
            assert service not in await listed(caller)
    finally:
        await owned.remove_all()
        await remove_group(tenant_b_admin, foreign)
        await remove_group(tenant_a_admin, viewers)
        await remove_group(tenant_a_admin, editors)


@pytest.mark.asyncio
@with_isolated_accounts
async def test_legacy_fields_yield_to_the_grant_field(tenant_a_admin, tenant_a_user, tenant_a_user2):
    editors = await create_group(tenant_a_admin, tenant_a_user)
    viewers = await create_group(tenant_a_admin, tenant_a_user2)
    owned = Services(tenant_a_admin)
    try:
        # Both kinds of fields in one request: only the grant field is stored.
        mcp_id = await owned.create(
            "Both", grant=grant((viewers, "view")), ingroup_permission="EDIT", group_ids=str(editors),
        )
        assert await grants_of(tenant_a_admin, mcp_id) == [(viewers, "view")]

        # Older callers that send only the two legacy fields are still served.
        mcp_id = await owned.create("Legacy", ingroup_permission="EDIT", group_ids=str(editors))
        assert await grants_of(tenant_a_admin, mcp_id) == [(editors, "edit")]
        response = await record(tenant_a_user, mcp_id)
        assert_status(response, 200)
        assert (await listed(tenant_a_user))[mcp_id]["permission"] == "EDIT"

        # Without any grant field the service is created and has no grant.
        mcp_id = await owned.create("Ungranted")
        assert (await listed(tenant_a_admin))[mcp_id]["permission"] == "EDIT"
        assert await grants_of(tenant_a_admin, mcp_id) == []
        for member in (tenant_a_user, tenant_a_user2):
            response = await record(member, mcp_id)
            assert (response.status_code, response.json()) == (404, NOT_FOUND)
    finally:
        await owned.remove_all()
        await remove_group(tenant_a_admin, viewers)
        await remove_group(tenant_a_admin, editors)


@pytest.mark.asyncio
@with_isolated_accounts
async def test_update_keeps_its_status_codes(
    tenant_a_admin, tenant_a_user, tenant_a_dev, tenant_a_user2, tenant_b_admin,
):
    editors = await create_group(tenant_a_admin, tenant_a_user)
    viewers = await create_group(tenant_a_admin, tenant_a_dev)
    foreign = await create_group(tenant_b_admin, tenant_b_admin)
    owned = Services(tenant_a_admin)
    try:
        mcp_id = await owned.create("Shared", grant=grant((editors, "edit"), (viewers, "view")))
        shared = [(editors, "edit"), (viewers, "view")]
        held = (await listed(tenant_a_admin))[mcp_id]["description"]

        # A viewer may change neither the service nor its grants; a member without a grant is not served.
        response = await change(tenant_a_dev, owned, mcp_id, description="Changed")
        assert (response.status_code, response.json()) == (403, NOT_EDITABLE)
        response = await change(tenant_a_dev, owned, mcp_id, grant=grant((editors, "edit")))
        assert (response.status_code, response.json()) == (403, NOT_EDITABLE)
        response = await change(tenant_a_user2, owned, mcp_id, description="Changed")
        assert (response.status_code, response.json()) == (404, NOT_FOUND)
        assert await grants_of(tenant_a_admin, mcp_id) == shared
        assert (await listed(tenant_a_admin))[mcp_id]["description"] == held

        # An editor group member replaces the grants through the update route.
        response = await change(tenant_a_user, owned, mcp_id, grant=grant((editors, "edit")))
        assert (response.status_code, response.json()) == (200, UPDATED)
        assert await grants_of(tenant_a_admin, mcp_id) == [(editors, "edit")]
        # The member downgrades its own group to view and can no longer change the service.
        response = await change(tenant_a_user, owned, mcp_id, grant=grant((editors, "view")))
        assert (response.status_code, response.json()) == (200, UPDATED)
        assert await grants_of(tenant_a_admin, mcp_id) == [(editors, "view")]
        response = await change(tenant_a_user, owned, mcp_id, description="Again")
        assert (response.status_code, response.json()) == (403, NOT_EDITABLE)

        # A grant that names a group of another tenant is refused by both routes before anything is stored.
        count = len(await listed(tenant_a_admin))
        response = await request(tenant_a_admin, "POST", ADD, json={
            "name": f"mgd2001_{uuid4().hex[:8]}", "server_url": URL, "skip_health_check": True,
            "grant": grant((foreign, "edit")),
        })
        assert (response.status_code, response.json()) == (400, INVALID_GRANT)
        response = await change(tenant_a_admin, owned, mcp_id, grant=grant((foreign, "edit")))
        assert (response.status_code, response.json()) == (400, INVALID_GRANT)
        assert len(await listed(tenant_a_admin)) == count

        # An unsupported grant scope and an unknown service keep their status codes and change nothing.
        response = await change(tenant_a_admin, owned, mcp_id, grant={"scope": "unknown", "items": []})
        assert_status(response, 422)
        response = await request(tenant_a_admin, "PUT", UPDATE, json={
            "mcp_id": UNKNOWN_ID, "name": "mgd2001_unknown", "server_url": URL,
        })
        assert (response.status_code, response.json()) == (404, NOT_FOUND)
        assert await grants_of(tenant_a_admin, mcp_id) == [(editors, "view")]
    finally:
        await owned.remove_all()
        await remove_group(tenant_b_admin, foreign)
        await remove_group(tenant_a_admin, viewers)
        await remove_group(tenant_a_admin, editors)


@pytest.mark.asyncio
@with_isolated_accounts
async def test_delete_removes_the_service_and_its_grants(tenant_a_admin, tenant_a_user):
    editors = await create_group(tenant_a_admin, tenant_a_user)
    owned = Services(tenant_a_admin)
    try:
        mcp_id = await owned.create("Shared", grant=grant((editors, "edit")))
        assert await grants_of(tenant_a_admin, mcp_id) == [(editors, "edit")]

        # The creator deletes the service; its grants go with it.
        response = await request(tenant_a_admin, "DELETE", f"/mcp/{mcp_id}")
        assert (response.status_code, response.json()) == (200, DELETED)
        mark_asset_state(SERVICES, str(mcp_id), "DELETED")
        owned.ids.remove(mcp_id)
        for caller in (tenant_a_admin, tenant_a_user):
            for read in (record, grant_list):
                response = await read(caller, mcp_id)
                assert (response.status_code, response.json()) == (404, NOT_FOUND)
            assert mcp_id not in await listed(caller)
    finally:
        await owned.remove_all()
        await remove_group(tenant_a_admin, editors)
