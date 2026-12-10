# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Owned disposable group assets for the group-hierarchy formal cases.

These helpers create UUID-named groups through the real management API and assert
against the deployed PostgreSQL container discovered by ``shared.postgres``. They
only ever touch the case-owned groups they create, and release them in reverse
creation order through the real delete endpoint with a soft-delete safety sweep so
no residue survives a failed assertion. No shared tenant data, account or service
process is modified. Connection identity comes from the machine-local test-home
configuration and the PostgreSQL container environment, never from hardcoded paths
or secrets.
"""

from __future__ import annotations

from uuid import uuid4

from shared.http import client
from shared.postgres import postgres_sql


def literal(value) -> str:
    """Quote a scalar for a PostgreSQL literal without exposing it in logs."""
    return "'" + str(value).replace("'", "''") + "'"


def unique_name(prefix: str) -> str:
    """Return a collision-free group name owned by one case run."""
    return f"{prefix}-{uuid4().hex[:12]}"


class GroupFixture:
    """Track case-owned groups and release them through the product delete path."""

    def __init__(self, api, tenant_id: str):
        self.api = api
        self.tenant_id = tenant_id
        self.created: list[int] = []
        self.names: list[str] = []

    async def create(self, name: str, *, parent=None, description=None, user_ids=None):
        body = {"tenant_id": self.tenant_id, "group_name": name}
        if description is not None:
            body["group_description"] = description
        if parent is not None:
            body["parent_group_id"] = parent
        if user_ids is not None:
            body["user_ids"] = user_ids
        response = await self.api.post("/groups", json=body)
        if response.status_code == 201:
            self.created.append(int(response.json()["data"]["group_id"]))
            self.names.append(name)
        return response

    async def cleanup(self) -> None:
        # Delete children before parents through the real endpoint; tolerate groups
        # already removed by the assertions themselves.
        for group_id in reversed(self.created):
            await self.api.delete(f"/groups/{group_id}")
        # Safety sweep: soft-delete any tracked group still active plus its memberships,
        # mirroring the product's own remove_group semantics, so a mid-test failure leaves
        # no active residue. Scoped strictly to the case-owned IDs.
        if self.created:
            ids = ",".join(str(group_id) for group_id in self.created)
            postgres_sql(
                "UPDATE nexent.tenant_group_info_t SET delete_flag='Y' "
                f"WHERE group_id IN ({ids}) AND delete_flag='N';"
            )
            postgres_sql(
                "UPDATE nexent.tenant_group_user_t SET delete_flag='Y' "
                f"WHERE group_id IN ({ids}) AND delete_flag='N';"
            )


def admin_client(token: str):
    """An HTTP client bound to the management service through the gateway."""
    return client("config", token=token, trust_env=False)