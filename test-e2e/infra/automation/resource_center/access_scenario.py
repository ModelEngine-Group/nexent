# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Role registration, per-type scopes and legacy decision authorization proofs."""

from datetime import datetime, timezone
import uuid

from sqlalchemy import delete

from nexent.authz import table as authz_table
from management.db.models import UserTenant, RolePermission
from management.db.repository.reviews import REVIEW_MODELS


def access_contract(fixture):
    from sqlalchemy import delete
    roles = {}
    for role in ("ADMIN", "DEV", "ASSET_OWNER", "USER", "SU", "OPS"):
        actor = str(uuid.uuid4())
        roles[role] = actor
        with fixture.factory.begin() as session:
            fixture.add_user(session, actor, role)
            for kind in REVIEW_MODELS:
                fixture.add(session, kind, 600 + len(roles), submitted_user_id=actor,
                            submitted_at=datetime.now(timezone.utc))
        response = fixture.get(user=actor, params={"page_size":100})
        if role in {"USER", "OPS"}:
            assert response.status_code == 403, f"{role}: {response.status_code} {response.text}"
        else:
            assert response.status_code == 200, f"{role}: {response.status_code} {response.text}"
            if role in {"DEV", "ASSET_OWNER"}:
                assert response.json()["pagination"]["total"] == 3
                assert all(row["submitted_user_id"] == actor and not row["allowed_actions"] for row in response.json()["items"])
            elif role in {"ADMIN", "SU"}:
                assert response.json()["pagination"]["total"] > 3
    for key in ("user_id", "tenant_id", "submitter_id", "scope"):
        assert fixture.get(user=fixture.mine, params={key:fixture.admin}).status_code == 400
    # Review access follows the RESOURCE permission catalog after custom roles (#4655);
    # revoking the market permission denies access even when the visibility URL remains.
    with fixture.factory.begin() as session:
        session.execute(delete(RolePermission).where(
            RolePermission.user_role == "DEV",
            RolePermission.permission_category == "RESOURCE",
            RolePermission.permission_type.in_([f"{kind}_market" for kind in REVIEW_MODELS]),
        ))
    authz_table.refresh()
    assert fixture.get(user=roles["DEV"]).status_code == 403
    with fixture.factory.begin() as session:
        for kind in REVIEW_MODELS:
            session.add(RolePermission(user_role="DEV", permission_category="RESOURCE",
                permission_type=f"{kind}_market", permission_subtype="view"))
    authz_table.refresh()
    assert fixture.get(user=roles["DEV"]).status_code == 200
    with fixture.factory.begin() as session:
        for kind in REVIEW_MODELS:
            session.add(RolePermission(user_role="USER", permission_category="RESOURCE",
                permission_type=f"{kind}_market", permission_subtype="view"))
    authz_table.refresh()
    ordinary = fixture.get(user=roles["USER"], params={"page_size":100})
    assert ordinary.status_code == 200
    assert ordinary.json()["pagination"]["total"] == 3
    assert all(row["submitted_user_id"] == roles["USER"] and not row["allowed_actions"]
               for row in ordinary.json()["items"])
    skill_read = fixture.request("GET", "/repository/skill", user=roles["USER"])
    assert skill_read.status_code == 200, skill_read.text
    for role in ("SU",):
        response = fixture.get(user=roles[role], params={"page_size":100}).json()
        assert any(row["resource_type"] == "mcp" and row["repository_id"] == "101" for row in response["items"])
        assert any(row["submitted_user_id"] != roles[role] for row in response["items"] if row["resource_type"] != "mcp")
    for kind in REVIEW_MODELS:
        assert fixture.get(f"/reviews/{kind}/101", user=fixture.admin).status_code == 404
        assert fixture.decision(kind, 1, user=fixture.mine).status_code == 403
        assert fixture.decision(kind, 101).status_code == 404
        assert fixture.client.post(f"/reviews/{kind}/1/decision", json={"decision":"approve"}).status_code == 401
        for owner in (fixture.admin, fixture.other):
            identifier = 800 if owner == fixture.admin else 801
            with fixture.factory.begin() as session:
                fixture.add(session, kind, identifier, submitted_user_id=owner)
            assert fixture.decision(kind, identifier).status_code == 200
        safe = fixture.get(f"/reviews/{kind}/1").json()
        assert "secret" not in str(safe["resource_detail"])
    # Repeating a status must not bypass the original ownership/role gate.
    for kind in ("agent", "skill"):
        before = fixture.get(f"/reviews/{kind}/1").json()
        response = fixture.request("PATCH", f"/repository/{kind}/1/status", user=fixture.other,
            json={"status":"pending_review", "content":"Unauthorized replacement"})
        assert response.status_code in {401,403}, response.text
        after = fixture.get(f"/reviews/{kind}/1").json()
        assert (after["review_id"],after["submit_description"]) == (before["review_id"],before["submit_description"])

    before = fixture.get("/reviews/mcp/1").json()
    response = fixture.request("PUT", "/mcp-tools/community/1", user=fixture.other,
        json={"market_id":1, "description":"Unauthorized snapshot", "content":"Unauthorized submission"})
    assert response.status_code in {401, 403}, response.text
    after = fixture.get("/reviews/mcp/1").json()
    assert (after["review_id"], after["description"], after["submit_description"]) == (
        before["review_id"], before["description"], before["submit_description"])
