# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Account management shared by API-key gates with current membership authorization."""

from dataclasses import dataclass

from sqlalchemy import select

from contracts.access.authentication import AuthenticatedIdentity, CredentialKind
from contracts.access.northbound_identity import AccountUpdate, NewTenant, ResetPassword
from contracts.constants.constants import ASSET_OWNER_TENANT_ID, DEFAULT_TENANT_ID
from contracts.errors.exceptions import ForbiddenError, NotFoundException, ValidationError
from infrastructure.rdb.account_record import TenantGroupInfo
from infrastructure.rdb.client import bound_ambient_session, get_db_session
from management.db.identity.group import add_user_to_group, lock_tenant_groups
from management.db.identity.roles import replace_member_roles
from management.db.identity.user_tenant import get_user_role_by_tenant
from management.services.identity import password_reset, tenants, user_import, users
from management.services.skill.transfer import get_official_skills_with_status
from permission.authorization.roles import is_super_admin, is_tenant_admin


@dataclass(frozen=True)
class Administrator:
    user_id: str
    home: str
    roles: tuple[str, ...]

    @classmethod
    def resolve(cls, identity: AuthenticatedIdentity):
        if identity.kind != CredentialKind.API_KEY:
            raise ForbiddenError("API key required")
        roles = get_user_role_by_tenant(identity.user_id, identity.tenant_id)
        if not (is_super_admin(roles) or is_tenant_admin(roles)):
            raise ForbiddenError("Administrator required")
        return cls(identity.user_id, identity.tenant_id, roles)

    def require_super_admin(self):
        if not is_super_admin(self.roles):
            raise ForbiddenError("Super administrator required")

    def scope(self, tenant_id=None):
        selected = self.home if tenant_id is None else tenant_id
        if selected != self.home:
            self.require_super_admin()
        if selected in {DEFAULT_TENANT_ID, ASSET_OWNER_TENANT_ID}:
            raise NotFoundException("Tenant not found")
        return selected

    @property
    def requester(self):
        return {"requester_role": self.roles, "requester_tenant_id": self.home}

    def list_users(self, tenant_id, **filters):
        result = users.get_users_for_requester(
            self.scope(tenant_id), **filters, search_cas_username=bool(filters.get("search")), **self.requester,
        )
        # The browser contract historically calls the email field "username".
        for item in result["users"]:
            item["email"] = item.pop("username")
            item["username"] = item.pop("display_name", None)
        return result

    def update(self, user_id: str, change: AccountUpdate):
        # Join the existing role writer's transaction so a group failure also rolls back roles.
        with get_db_session() as session, bound_ambient_session(session):
            target, _, roles = replace_member_roles(self.user_id, user_id, change.roles)
            tenant_id = self.scope(target["tenant_id"])
            result = {"id": user_id, "roles": list(roles)}
            if change.group_ids is not None:
                wanted = set(change.group_ids)
                lock_tenant_groups(session, tenant_id)
                valid = session.scalars(select(TenantGroupInfo.group_id).where(
                    TenantGroupInfo.tenant_id == tenant_id, TenantGroupInfo.delete_flag == "N",
                    TenantGroupInfo.group_id.in_(wanted),
                ))
                if set(valid) != wanted:
                    raise NotFoundException("Group not found")
                additions = user_import.remove_replaced_groups(session, tenant_id, user_id, wanted, self.user_id)
                for group_id in additions:
                    add_user_to_group(group_id, user_id, self.user_id, db_session=session)
                result["group_ids"] = sorted(wanted)
            return result

    def reset(self, user_id: str, token_id: int, payload: ResetPassword):
        if not token_id:
            raise ForbiddenError("Missing credential identifier")
        binding = f"api-key:{token_id}"
        proof = password_reset.verify_reset_actor(
            self.user_id, user_id, binding, payload.admin_password.get_secret_value(),
        )
        password = (payload.password.get_secret_value() if payload.password is not None
                    else password_reset.propose_reset_password(self.user_id, user_id, binding, proof))
        password_reset.reset_user_password(self.user_id, user_id, binding, proof, password)
        return {"password": password}

    def create_tenant(self, payload: NewTenant):
        self.require_super_admin()
        if payload.skill_names:
            available = {item["name"] for item in get_official_skills_with_status(tenant_id=self.home)}
            if not set(payload.skill_names) <= available:
                raise ValidationError("Unknown official skill")
        return tenants.create_tenant(
            payload.tenant_name, created_by=self.user_id, skill_names=payload.skill_names,
            locale=payload.locale, initial_admin=payload.initial_admin,
        )
