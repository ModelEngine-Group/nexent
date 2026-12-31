# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Agent routes through the Gateway.

The case creates real Agents and groups in temporary tenants. Every account,
group and Agent belongs to the case and is removed when it ends.
"""

from uuid import uuid4

import pytest

from shared.asset_registry import mark_asset_state, register_asset
from shared.factories.ownership import register_owned_http
from shared.factories.tenant import with_isolated_accounts
from shared.group_hierarchy import unique_name
from shared.http import assert_status, client

pytestmark = [pytest.mark.case_id("AGENT-GRANT-D2-001"), pytest.mark.stage("D2")]

CASE_ID = "AGENT-GRANT-D2-001"
AGENTS = "owned_agents"
GROUPS = "owned_groups"
UPDATE = "/agent/update"
DETAIL = "/agent/search_info"
GRANT_LIST = "/grant/list"
DRAFT_LISTS = ("/agent/list", "/agent/list/page")
UNKNOWN_ID = 10 ** 9

# The Management service keeps these bodies; the Gateway forwards them unchanged.
NOT_ACCESSIBLE = {"message": "Agent is not accessible"}
NOT_EDITABLE = {"message": "You do not have permission to edit this agent"}
NOT_FOUND = {"message": "Agent not found."}
GRANT_LIST_DENIED = {"message": "No permission to access this agent"}
GRANT_LIST_MISSING = {"message": "agent not found"}
INVALID_GRANT = {"message": {"code": "VALIDATION_ERROR"}}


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
        "tenant_id": admin.tenant_id, "group_name": unique_name("agd2001"), "user_ids": [member.user_id],
    })
    assert_status(response, 201)
    group_id = int(response.json()["data"]["group_id"])
    register_owned_http(admin, "owned_groups", group_id, f"/groups/{group_id}")
    return group_id


async def remove_group(admin, group_id):
    response = await request(admin, "DELETE", f"/groups/{group_id}")
    assert_status(response, (200, 404))
    mark_asset_state(GROUPS, str(group_id), "DELETED")


class Agents:
    """Create Agents as one owner and remove them when the test ends."""

    def __init__(self, owner):
        self.owner = owner
        self.ids = []
        self.tag = uuid4().hex[:6]

    async def create(self, label, **fields):
        """Create one Agent; ``fields`` are the grant-related request fields."""
        response = await request(self.owner, "POST", UPDATE, json={
            "name": f"agd2001_{uuid4().hex[:8]}", "display_name": f"Grant {label} {self.tag}",
            "description": "Owned by the Agent grant contract", "model_ids": [], **fields,
        })
        assert_status(response, 200)
        agent_id = int(response.json()["agent_id"])
        register_asset(AGENTS, str(agent_id), agent_id, owner_case_id=CASE_ID, cleanup={
            "service": "config", "identity": self.owner.id, "method": "DELETE",
            "path": "/agent", "json": {"agent_id": agent_id}, "allowed_statuses": [200, 404],
        })
        self.ids.append(agent_id)
        return agent_id

    async def remove_all(self):
        for agent_id in reversed(self.ids):
            response = await request(self.owner, "DELETE", "/agent", json={"agent_id": agent_id})
            assert_status(response, (200, 404))
            mark_asset_state(AGENTS, str(agent_id), "DELETED")
        self.ids = []


async def detail(identity, agent_id):
    """Return the detail response of one Agent for ``identity``."""
    return await request(identity, "POST", DETAIL, json={"agent_id": agent_id, "version_no": 0})


async def grants_of(identity, agent_id):
    """Return the stored grants of one Agent as the grant list route reports them."""
    response = await request(identity, "GET", GRANT_LIST, params={"resource_type": "agent", "resource_id": agent_id})
    assert_status(response, 200)
    data = response.json()["data"]
    assert (data["resource_type"], str(data["resource_id"]), data["scope"]) == ("agent", str(agent_id), "groups")
    return sorted((item["group_id"], item["action"]) for item in data["items"])


async def grant_list(identity, agent_id):
    """Return the grant list response of one Agent for ``identity``."""
    return await request(identity, "GET", GRANT_LIST, params={"resource_type": "agent", "resource_id": agent_id})


async def listed(identity, path):
    """Return the Agents ``identity`` sees in one draft list, keyed by ID."""
    response = await request(identity, "GET", path)
    assert_status(response, 200)
    body = response.json()
    return {item["agent_id"]: item for item in (body if isinstance(body, list) else body["items"])}


async def assert_absent(identity, agent_id):
    """Check that ``identity`` finds the Agent in neither draft list."""
    for path in DRAFT_LISTS:
        assert agent_id not in await listed(identity, path), path


@pytest.mark.asyncio
@with_isolated_accounts
async def test_grant_field_decides_access(
    tenant_a_admin, tenant_a_user, tenant_a_dev, tenant_a_user2, tenant_b_admin,
):
    editors = await create_group(tenant_a_admin, tenant_a_user)
    viewers = await create_group(tenant_a_admin, tenant_a_dev)
    foreign = await create_group(tenant_b_admin, tenant_b_admin)
    owned = Agents(tenant_a_admin)
    try:
        agent_id = await owned.create("Shared", grant=grant((editors, "edit"), (viewers, "view")))
        shared = [(editors, "edit"), (viewers, "view")]

        # The creator edits, and the stored grants are exactly the requested ones.
        response = await detail(tenant_a_admin, agent_id)
        assert_status(response, 200)
        assert response.json()["permission"] == "EDIT"
        assert await grants_of(tenant_a_admin, agent_id) == shared
        # The member of the editor group edits; the member of the viewer group only views.
        # Both read the grants and find the Agent with the same permission in each draft list.
        for member, permission in ((tenant_a_user, "EDIT"), (tenant_a_dev, "READ_ONLY")):
            response = await detail(member, agent_id)
            assert_status(response, 200)
            assert response.json()["permission"] == permission
            assert await grants_of(member, agent_id) == shared
            for path in DRAFT_LISTS:
                assert (await listed(member, path))[agent_id]["permission"] == permission

        # A member without a grant is denied on the Agent and on its grant list, and does not find it.
        response = await detail(tenant_a_user2, agent_id)
        assert (response.status_code, response.json()) == (403, NOT_ACCESSIBLE)
        response = await grant_list(tenant_a_user2, agent_id)
        assert (response.status_code, response.json()) == (403, GRANT_LIST_DENIED)
        await assert_absent(tenant_a_user2, agent_id)

        # An administrator of another tenant receives the answers for an unknown Agent.
        for caller, agent in ((tenant_b_admin, agent_id), (tenant_a_admin, UNKNOWN_ID)):
            response = await detail(caller, agent)
            assert (response.status_code, response.json()) == (404, NOT_FOUND)
            response = await grant_list(caller, agent)
            assert (response.status_code, response.json()) == (404, GRANT_LIST_MISSING)
            await assert_absent(caller, agent)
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
    owned = Agents(tenant_a_admin)
    try:
        # Both kinds of fields in one request: only the grant field is stored.
        agent_id = await owned.create(
            "Both", grant=grant((viewers, "view")), ingroup_permission="EDIT", group_ids=[editors],
        )
        assert await grants_of(tenant_a_admin, agent_id) == [(viewers, "view")]

        # Older callers that send only the two legacy fields are still served.
        agent_id = await owned.create("Legacy", ingroup_permission="EDIT", group_ids=[editors])
        assert await grants_of(tenant_a_admin, agent_id) == [(editors, "edit")]
        response = await detail(tenant_a_user, agent_id)
        assert_status(response, 200)
        assert response.json()["permission"] == "EDIT"

        # Explicit private access overrides the creator's default group grants.
        agent_id = await owned.create("Ungranted", grant=grant())
        response = await detail(tenant_a_admin, agent_id)
        assert_status(response, 200)
        assert response.json()["permission"] == "EDIT"
        assert await grants_of(tenant_a_admin, agent_id) == []
        for member in (tenant_a_user, tenant_a_user2):
            response = await detail(member, agent_id)
            assert (response.status_code, response.json()) == (403, NOT_ACCESSIBLE)
    finally:
        await owned.remove_all()
        await remove_group(tenant_a_admin, viewers)
        await remove_group(tenant_a_admin, editors)


@pytest.mark.asyncio
@with_isolated_accounts
async def test_update_keeps_its_status_codes(tenant_a_admin, tenant_a_user, tenant_a_dev, tenant_b_admin):
    editors = await create_group(tenant_a_admin, tenant_a_user)
    viewers = await create_group(tenant_a_admin, tenant_a_dev)
    foreign = await create_group(tenant_b_admin, tenant_b_admin)
    owned = Agents(tenant_a_admin)
    try:
        agent_id = await owned.create("Shared", grant=grant((editors, "edit"), (viewers, "view")))
        shared = [(editors, "edit"), (viewers, "view")]
        display_name = (await detail(tenant_a_admin, agent_id)).json()["display_name"]

        # A viewer may change neither the Agent nor its grants.
        for fields in ({"display_name": "Changed"}, {"grant": grant((editors, "edit"))}):
            response = await request(tenant_a_dev, "POST", UPDATE, json={"agent_id": agent_id, **fields})
            assert (response.status_code, response.json()) == (403, NOT_EDITABLE)
        assert await grants_of(tenant_a_admin, agent_id) == shared
        assert (await detail(tenant_a_admin, agent_id)).json()["display_name"] == display_name

        # An editor group member replaces the grants through the update route.
        response = await request(
            tenant_a_user, "POST", UPDATE, json={"agent_id": agent_id, "grant": grant((editors, "edit"))},
        )
        assert_status(response, 200)
        assert response.json() == {"agent_id": agent_id}
        assert await grants_of(tenant_a_admin, agent_id) == [(editors, "edit")]
        # The member downgrades its own group to view and can no longer change the Agent.
        response = await request(
            tenant_a_user, "POST", UPDATE, json={"agent_id": agent_id, "grant": grant((editors, "view"))},
        )
        assert_status(response, 200)
        assert await grants_of(tenant_a_admin, agent_id) == [(editors, "view")]
        response = await request(
            tenant_a_user, "POST", UPDATE, json={"agent_id": agent_id, "display_name": "Again"},
        )
        assert (response.status_code, response.json()) == (403, NOT_EDITABLE)

        # Invalid requests keep their status codes and change nothing.
        response = await request(
            tenant_a_admin, "POST", UPDATE, json={"agent_id": agent_id, "grant": grant((foreign, "edit"))},
        )
        assert (response.status_code, response.json()) == (400, INVALID_GRANT)
        response = await request(
            tenant_a_admin, "POST", UPDATE, json={"agent_id": agent_id, "grant": {"scope": "unknown", "items": []}},
        )
        assert_status(response, 422)
        assert await grants_of(tenant_a_admin, agent_id) == [(editors, "view")]

        # An unknown Agent is reported as missing.
        response = await request(tenant_a_admin, "POST", UPDATE, json={"agent_id": UNKNOWN_ID, "display_name": "Changed"})
        assert (response.status_code, response.json()) == (404, NOT_FOUND)
    finally:
        await owned.remove_all()
        await remove_group(tenant_b_admin, foreign)
        await remove_group(tenant_a_admin, viewers)
        await remove_group(tenant_a_admin, editors)


@pytest.mark.asyncio
@with_isolated_accounts
async def test_delete_removes_the_agent_and_its_grants(tenant_a_admin, tenant_a_user):
    editors = await create_group(tenant_a_admin, tenant_a_user)
    owned = Agents(tenant_a_admin)
    try:
        agent_id = await owned.create("Shared", grant=grant((editors, "edit")))
        assert await grants_of(tenant_a_admin, agent_id) == [(editors, "edit")]

        # The creator deletes the Agent; its grants go with it.
        response = await request(tenant_a_admin, "DELETE", "/agent", json={"agent_id": agent_id})
        assert_status(response, 200)
        assert response.json() == {}
        mark_asset_state(AGENTS, str(agent_id), "DELETED")
        owned.ids.remove(agent_id)
        for caller in (tenant_a_admin, tenant_a_user):
            response = await detail(caller, agent_id)
            assert (response.status_code, response.json()) == (404, NOT_FOUND)
            response = await grant_list(caller, agent_id)
            assert (response.status_code, response.json()) == (404, GRANT_LIST_MISSING)
            await assert_absent(caller, agent_id)
    finally:
        await owned.remove_all()
        await remove_group(tenant_a_admin, editors)
