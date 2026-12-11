# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""AIDP knowledge base routes through the Gateway.

The case creates real knowledge bases in the AIDP endpoint of the test
environment. The accounts, the groups and the knowledge bases belong to the
case and are removed when it ends.
"""

from uuid import uuid4

import pytest
import pytest_asyncio

from shared.aidp import create_payload
from shared.asset_registry import AssetDependencyError, mark_asset_state
from shared.auth import sign_in
from shared.factories.ownership import register_owned_http
from shared.factories.tenant import with_isolated_accounts
from shared.group_hierarchy import unique_name
from shared.http import assert_status, client

pytestmark = [pytest.mark.case_id("KB-GRANT-D2-007"), pytest.mark.stage("D2")]

BASE = "/aidp-mgmt/knowledge-bases"
PERMISSIONS = "/aidp-mgmt/aidp-permissions"
GRANT_LIST = "/grant/list"
OWNED = "aidp_knowledge_bases"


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
        "tenant_id": admin.tenant_id, "group_name": unique_name("kgd2007"), "user_ids": [member.user_id],
    })
    assert_status(response, 201)
    group_id = int(response.json()["data"]["group_id"])
    register_owned_http(admin, "owned_groups", group_id, f"/groups/{group_id}")
    return group_id


async def remove_group(admin, group_id):
    response = await request(admin, "DELETE", f"/groups/{group_id}")
    assert_status(response, (200, 404))
    mark_asset_state("owned_groups", str(group_id), "DELETED")


class KnowledgeBases:
    """Create knowledge bases as one owner and remove them when the test ends."""

    def __init__(self, owner):
        self.owner = owner
        self.ids = []
        self.tag = uuid4().hex[:8]

    async def create(self, label, **fields):
        """Create one knowledge base; ``fields`` are the grant-related request fields."""
        response = await request(
            self.owner, "POST", BASE,
            json=await create_payload(self.owner, f"kgd2007-{self.tag}-{label}", **fields),
        )
        assert_status(response, 200)
        body = response.json()
        kds_id = str(body["kds_id"])
        register_owned_http(self.owner, OWNED, kds_id, f"{BASE}/{kds_id}")
        self.ids.append(kds_id)
        return kds_id, body

    async def remove_all(self):
        for kds_id in reversed(self.ids):
            response = await request(self.owner, "DELETE", f"{BASE}/{kds_id}")
            assert_status(response, (200, 404))
            mark_asset_state(OWNED, kds_id, "DELETED")
        self.ids = []


async def grants_of(identity, kds_id):
    """Return the stored grants of one knowledge base as the grant list route reports them."""
    response = await request(
        identity, "GET", GRANT_LIST, params={"resource_type": "aidp_kb", "resource_id": kds_id},
    )
    assert_status(response, 200)
    data = response.json()["data"]
    assert (data["resource_type"], data["resource_id"], data["scope"]) == ("aidp_kb", kds_id, "groups")
    return sorted((item["group_id"], item["action"]) for item in data["items"])


async def detail_of(identity, kds_id):
    response = await request(identity, "GET", f"{BASE}/{kds_id}")
    assert_status(response, 200)
    return response.json()


def assert_denied(response, identity, kds_id, required):
    """Check the error body of a caller who lacks ``required`` on the knowledge base."""
    assert response.status_code == 403, response.text
    assert response.json() == {
        "message": f"User {identity.user_id} lacks {required} permission on {kds_id}",
        "code": "AIDP_PERMISSION_DENIED", "kb_id": kds_id, "required": required,
    }


def assert_missing(response, identity, kds_id):
    """Check the error body of a request for a knowledge base the tenant does not hold."""
    assert response.status_code == 404, response.text
    body = response.json()
    assert body["code"] == "AIDP_KB_NOT_FOUND"
    assert body["kb_id"] == kds_id
    assert body["message"] == f"AIDP knowledge base {kds_id} not found in tenant {identity.tenant_id}"


@pytest_asyncio.fixture
async def aidp_routes():
    """Report a missing dependency when the deployment serves no AIDP routes."""
    manager = await sign_in("super_admin")
    async with client("config", token=manager.access_token) as api:
        probe = await api.get(BASE)
    if probe.status_code == 404:
        raise AssetDependencyError(
            "services", "aidp_management", detail="This deployment serves no AIDP management routes",
        )
    assert_status(probe, 200)


@pytest.mark.asyncio
@with_isolated_accounts
async def test_grant_field_decides_access(
    tenant_a_admin, tenant_a_user, tenant_a_dev, tenant_a_user2, tenant_b_admin, aidp_routes,
):
    editors = await create_group(tenant_a_admin, tenant_a_user)
    viewers = await create_group(tenant_a_admin, tenant_a_dev)
    foreign = await create_group(tenant_b_admin, tenant_b_admin)
    owned = KnowledgeBases(tenant_a_admin)
    try:
        kds_id, body = await owned.create("shared", grant=grant((editors, "edit"), (viewers, "view")))
        path = f"{BASE}/{kds_id}"

        # The response keeps its shape, and the creator edits.
        assert body["permission"] == "EDIT"
        assert await grants_of(tenant_a_admin, kds_id) == [(editors, "edit"), (viewers, "view")]
        # The member of the editor group edits, the member of the viewer group only views.
        for member, permission in ((tenant_a_user, "EDIT"), (tenant_a_dev, "READ_ONLY")):
            detail = await detail_of(member, kds_id)
            assert (detail["kds_id"], detail["permission"]) == (kds_id, permission)
            assert (detail["ingroup_permission"], detail["group_ids"]) == ("READ_ONLY", sorted((editors, viewers)))
            assert await grants_of(member, kds_id) == [(editors, "edit"), (viewers, "view")]

        # A member without a grant is denied on the knowledge base and on its grant list.
        assert_denied(await request(tenant_a_user2, "GET", path), tenant_a_user2, kds_id, "READ")
        denied = await request(
            tenant_a_user2, "GET", GRANT_LIST, params={"resource_type": "aidp_kb", "resource_id": kds_id},
        )
        assert_status(denied, 403)
        assert denied.json() == {"message": f"User {tenant_a_user2.user_id} lacks READ permission on {kds_id}"}

        # An administrator of another tenant gets the same answer as for an unknown knowledge base.
        assert_missing(await request(tenant_b_admin, "GET", path), tenant_b_admin, kds_id)
        assert_missing(await request(tenant_a_admin, "GET", f"{BASE}/kgd2007-missing"), tenant_a_admin, "kgd2007-missing")
    finally:
        await owned.remove_all()
        await remove_group(tenant_b_admin, foreign)
        await remove_group(tenant_a_admin, viewers)
        await remove_group(tenant_a_admin, editors)


@pytest.mark.asyncio
@with_isolated_accounts
async def test_legacy_fields_yield_to_the_grant_field(tenant_a_admin, tenant_a_user, tenant_a_user2, aidp_routes):
    editors = await create_group(tenant_a_admin, tenant_a_user)
    viewers = await create_group(tenant_a_admin, tenant_a_user2)
    owned = KnowledgeBases(tenant_a_admin)
    try:
        # Both kinds of fields in one request: only the grant field is stored.
        kds_id, _ = await owned.create(
            "both", grant=grant((viewers, "view")), ingroup_permission="EDIT", group_ids=[editors],
        )
        assert await grants_of(tenant_a_admin, kds_id) == [(viewers, "view")]

        # Older callers that send only the two legacy fields are still served.
        kds_id, body = await owned.create("legacy", ingroup_permission="READ_ONLY", group_ids=[viewers])
        assert body["permission"] == "EDIT"
        assert await grants_of(tenant_a_admin, kds_id) == [(viewers, "view")]

        # Without any grant field the knowledge base is created and has no grant.
        kds_id, body = await owned.create("ungranted")
        assert body["permission"] == "EDIT"
        assert await grants_of(tenant_a_admin, kds_id) == []
        assert_denied(await request(tenant_a_user, "GET", f"{BASE}/{kds_id}"), tenant_a_user, kds_id, "READ")
        assert_denied(await request(tenant_a_user2, "GET", f"{BASE}/{kds_id}"), tenant_a_user2, kds_id, "READ")
    finally:
        await owned.remove_all()
        await remove_group(tenant_a_admin, viewers)
        await remove_group(tenant_a_admin, editors)


@pytest.mark.asyncio
@with_isolated_accounts
async def test_update_and_delete_keep_their_status_codes(
    tenant_a_admin, tenant_a_user, tenant_a_dev, tenant_a_user2, tenant_b_admin, aidp_routes,
):
    editors = await create_group(tenant_a_admin, tenant_a_user)
    viewers = await create_group(tenant_a_admin, tenant_a_dev)
    foreign = await create_group(tenant_b_admin, tenant_b_admin)
    owned = KnowledgeBases(tenant_a_admin)
    try:
        kds_id, _ = await owned.create("shared", grant=grant((editors, "edit"), (viewers, "view")))
        path = f"{BASE}/{kds_id}"
        permission_path = f"{PERMISSIONS}/{kds_id}"
        shared = [(editors, "edit"), (viewers, "view")]

        # A viewer may neither change the knowledge base nor its grants nor delete it.
        for response in (
            await request(tenant_a_dev, "PUT", path, json={"description": "Changed"}),
            await request(tenant_a_dev, "PATCH", permission_path, json={"grant": grant()}),
            await request(tenant_a_dev, "DELETE", path),
        ):
            assert_denied(response, tenant_a_dev, kds_id, "EDIT")
        assert await grants_of(tenant_a_admin, kds_id) == shared

        # An editor group member replaces the grants through both update routes.
        response = await request(tenant_a_user, "PATCH", permission_path, json={"grant": grant((editors, "edit"))})
        assert_status(response, 200)
        assert response.json() == {"success": True, "permissions_saved": True, "metadata_status": "unchanged"}
        assert await grants_of(tenant_a_admin, kds_id) == [(editors, "edit")]
        response = await request(
            tenant_a_user, "PUT", path, json={"description": "New description", "grant": grant((editors, "view"))},
        )
        assert_status(response, 200)
        assert await grants_of(tenant_a_admin, kds_id) == [(editors, "view")]
        # The member became a viewer and can no longer change the knowledge base.
        assert_denied(
            await request(tenant_a_user, "PUT", path, json={"description": "Again"}), tenant_a_user, kds_id, "EDIT",
        )

        # Invalid requests keep their status codes and change nothing.
        response = await request(tenant_a_admin, "PUT", path, json={"grant": grant((editors, "edit"))})
        assert_status(response, 400)
        assert_status(await request(tenant_a_admin, "PATCH", permission_path, json={}), 422)
        assert_status(await request(tenant_a_admin, "PATCH", permission_path, json={"name": "New name"}), 422)
        response = await request(tenant_a_admin, "PATCH", permission_path, json={"grant": grant((foreign, "edit"))})
        assert_status(response, 400)
        assert "are not part of tenant" in response.json()["message"]
        assert await grants_of(tenant_a_admin, kds_id) == [(editors, "view")]

        # An unknown knowledge base is reported as missing by every route.
        missing = "kgd2007-missing"
        for response in (
            await request(tenant_a_admin, "GET", f"{BASE}/{missing}"),
            await request(tenant_a_admin, "PUT", f"{BASE}/{missing}", json={"description": "Changed"}),
            await request(tenant_a_admin, "PATCH", f"{PERMISSIONS}/{missing}", json={"grant": grant()}),
            await request(tenant_a_admin, "DELETE", f"{BASE}/{missing}"),
        ):
            assert_missing(response, tenant_a_admin, missing)

        # The creator deletes the knowledge base; its grants go with it.
        response = await request(tenant_a_admin, "DELETE", path)
        assert_status(response, 200)
        assert response.json() == {"success": True}
        mark_asset_state(OWNED, kds_id, "DELETED")
        owned.ids.remove(kds_id)
        assert_missing(await request(tenant_a_admin, "GET", path), tenant_a_admin, kds_id)
        response = await request(
            tenant_a_admin, "GET", GRANT_LIST, params={"resource_type": "aidp_kb", "resource_id": kds_id},
        )
        assert_missing(response, tenant_a_admin, kds_id)
    finally:
        await owned.remove_all()
        await remove_group(tenant_b_admin, foreign)
        await remove_group(tenant_a_admin, viewers)
        await remove_group(tenant_a_admin, editors)
