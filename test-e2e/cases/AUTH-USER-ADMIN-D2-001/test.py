# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""D2: managed password reset through the real HTTP and PostgreSQL paths."""

import pytest

from local_auth_http import bearer, native_runtime, runtime
from managed_user_http import INITIAL_PASSWORD, create_user, user_admin

pytestmark = [pytest.mark.case_id("AUTH-USER-ADMIN-D2-001"), pytest.mark.stage("D2")]


def test_reset_requires_verification_and_rotates_persisted_credentials(user_admin):
    from infrastructure.rdb.client import db_client
    from management.db.identity.account import get_account
    from management.db.identity.models import Role
    from management.utils.account_passwords import verify_password

    # Sign-in resolves current tenant roles after the password has changed.
    Role.__table__.create(db_client.engine, checkfirst=True)

    _, admin = create_user(user_admin, "reset-admin", "ADMIN")
    target, old_access = create_user(user_admin, "reset-user")
    url = "/api/users/" + target + "/password-reset"
    headers = bearer(admin)
    invalid = user_admin.post(url + "/verify", headers=headers, json={"password": "wrong-password"})
    assert invalid.status_code == 400
    assert invalid.json()["code"] == "110104"
    assert user_admin.post(url, headers=headers, json={"proof": "invalid", "password": "Temporary456"}).status_code == 403

    verification = user_admin.post(url + "/verify", headers=headers, json={"password": INITIAL_PASSWORD})
    assert verification.status_code == 200, verification.text
    proof = verification.json()["data"]["proof"]
    generated = user_admin.post(url + "/generate", headers=headers, json={"proof": proof})
    assert generated.status_code == 200
    temporary = generated.json()["data"]["password"]
    assert len(temporary) == 16
    response = user_admin.post(url, headers=headers, json={"proof": proof, "password": temporary})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["data"]["password"] == temporary
    account = get_account(target)
    assert account["must_change_password"] is True
    assert account["password_hash"] != temporary and verify_password(temporary, account["password_hash"])
    assert account["token_version"] == 1
    assert user_admin.get("/api/user/session", headers=bearer(old_access)).status_code == 401
    assert user_admin.post(url, headers=headers, json={"proof": proof, "password": "Temporary456"}).status_code == 403

    signin = "/api/user/signin"
    identity = {"email": "reset-user@example.com"}
    assert user_admin.post(signin, json={**identity, "password": INITIAL_PASSWORD}).status_code == 401
    fresh = user_admin.post(signin, json={**identity, "password": temporary})
    assert fresh.status_code == 200, fresh.text
    assert fresh.json()["data"]["user"]["must_change_password"] is True


def test_reset_enforces_actor_and_target_scope(user_admin):
    from sqlalchemy import update

    from infrastructure.rdb.client import get_db_session
    from infrastructure.rdb.account_record import UserAccount, UserTenant

    admin_id, admin = create_user(user_admin, "tenant-admin", "ADMIN")
    super_id, super_admin = create_user(user_admin, "super-admin", "SU")
    second_admin, _ = create_user(user_admin, "other-admin", "ADMIN")
    owner_id, _ = create_user(user_admin, "asset-owner", "ASSET_OWNER")
    external_id, _ = create_user(user_admin, "enterprise")
    outside_id, _ = create_user(user_admin, "other-tenant")
    regular_id, regular = create_user(user_admin, "regular")
    with get_db_session() as db:
        db.execute(update(UserAccount).where(UserAccount.user_id == external_id)
                   .values(password_hash=None, password_login_enabled=False))
        db.execute(update(UserTenant).where(UserTenant.user_id == outside_id).values(tenant_id="outside"))

    def verify(actor, target):
        return user_admin.post(f"/api/users/{target}/password-reset/verify",
                               headers=bearer(actor), json={"password": INITIAL_PASSWORD})

    for target in (admin_id, super_id, owner_id, second_admin, outside_id):
        assert verify(admin, target).status_code == 403
    assert verify(regular, admin_id).status_code == 403
    assert verify(super_admin, super_id).status_code == 403
    for target in (owner_id, second_admin, outside_id, regular_id):
        assert verify(super_admin, target).status_code == 200
    enterprise = verify(admin, external_id)
    assert enterprise.status_code == 400
    assert enterprise.json()["code"] == "110105"
    assert "Enterprise sign-in" in enterprise.json()["message"]
