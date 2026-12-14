# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Preview and apply a tenant's Excel user import in one bounded transaction."""

from collections import Counter, defaultdict
from dataclasses import asdict

from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from contracts.constants.constants import ASSET_OWNER_TENANT_ID, DEFAULT_TENANT_ID, TENANT_ADMIN_ROLES
from contracts.errors.exceptions import InvalidUsernameError, NotFoundException
from contracts.roles import ORDINARY_ROLES, SPECIAL_ROLES, has_any_role, normalize_roles
from infrastructure.rdb.client import get_db_session
from infrastructure.system_configuration.runtime import get_config_snapshot
from management.db.configuration.tenant import tenant_exists
from management.db.identity.account import (
    create_account, lock_username_writes, normalize_username, username_keys, username_owners,
)
from management.db.identity.group import add_user_to_group
from management.db.identity.membership import active_admin_count, lock_tenants, locked_members
from management.db.identity.models import TenantGroupInfo, TenantGroupUser, UserAccount, UserTenant
from management.db.identity.roles import write_roles
from management.db.identity.user_tenant import get_user_tenant_by_user_id, insert_user_tenant
from management.services.permission.identity.managed_deletion import bulk_user_operation, check_managed_user_scope
from management.services.permission.identity.user_import_cache import ImportBatchError, ImportCache
from management.services.permission.identity.user_import_workbook import (
    INPUT_HEADERS, RESULT_FIELDS, RESULT_HEADERS, ImportRow, read_import_workbook, write_workbook,
)
from management.utils.account_passwords import generate_temporary_password, hash_password, validate_password_strength

_ROLE_LABELS = {
    "管理员": "ADMIN", "administrator": "ADMIN", "admin": "ADMIN",
    "开发者": "DEV", "developer": "DEV",
    "普通用户": "USER", "用户": "USER", "regular user": "USER",
    "运维人员": "OPS", "运维管理员": "OPS", "运维": "OPS", "operations": "OPS",
}
_EMAIL = TypeAdapter(EmailStr)
_CACHE = ImportCache()


def authorize_import(actor_id, tenant_id):
    check_managed_user_scope(get_user_tenant_by_user_id(actor_id), tenant_id)
    _check_tenant(tenant_id)
    return actor_id, tenant_id


def _check_tenant(tenant_id, session=None):
    if tenant_id in {DEFAULT_TENANT_ID, ASSET_OWNER_TENANT_ID} or not tenant_exists(tenant_id, db_session=session):
        raise NotFoundException("Tenant not found")


def _email(value):
    try:
        normalized = str(_EMAIL.validate_python(value)).lower()
        return normalized if len(normalized) <= 255 else ""
    except ValidationError:
        return ""


def _split(value):
    return list(dict.fromkeys(item.strip() for item in value.replace("，", ",").split(",") if item.strip()))


def _choices(row, groups, issues):
    roles = []
    for name in _split(row.roles):
        role = _ROLE_LABELS.get(name.casefold(), name.upper())
        if role not in ORDINARY_ROLES:
            issues.append({"code": "role_unknown", "value": name[:100]})
        else:
            roles.append(role)
    if row.roles and not roles and not _split(row.roles):
        issues.append({"code": "role_missing"})
    group_ids = []
    for name in _split(row.groups):
        matches = groups.get(name, ())
        if len(matches) != 1:
            issues.append({"code": "group_ambiguous" if matches else "group_unknown", "value": name[:100]})
        else:
            group_ids.append(matches[0])
    if row.groups and not group_ids and not _split(row.groups):
        issues.append({"code": "group_missing"})
    return normalize_roles(roles, ordinary_only=True, allow_empty=True), sorted(group_ids)


def _plan(session, owner, rows, *, lock=False):
    actor_id, tenant_id = owner
    emails = [_email(row.email) for row in rows]
    duplicates = Counter(emails)
    names = []
    for row in rows:
        try:
            names.append(normalize_username(row.name) if row.name else "")
        except InvalidUsernameError:
            names.append(None)
    keys = username_keys({name for name in names if name}, session)
    name_counts = Counter(keys[name] for name in names if name)
    existing_name_owners = username_owners(set(name_counts), session)
    accounts = defaultdict(list)
    account_query = (
        select(UserAccount, UserTenant.tenant_id)
        .outerjoin(UserTenant, (UserTenant.user_id == UserAccount.user_id) & (UserTenant.delete_flag == "N"))
        .where(UserAccount.delete_flag == "N", func.lower(UserAccount.user_email).in_(set(emails) - {""}))
        .order_by(UserAccount.user_id)
    )
    if lock:
        account_query = account_query.with_for_update(of=UserAccount)
    for account, member_tenant in session.execute(account_query):
        accounts[account.user_email.lower()].append((account, member_tenant))

    groups = defaultdict(list)
    group_query = select(TenantGroupInfo.group_name, TenantGroupInfo.group_id).where(
        TenantGroupInfo.tenant_id == tenant_id, TenantGroupInfo.delete_flag == "N",
    ).order_by(TenantGroupInfo.group_id)
    if lock:
        group_query = group_query.with_for_update(read=True)
    for name, group_id in session.execute(group_query):
        groups[name].append(group_id)
    group_names = {group_id: name for name, group_ids in groups.items() for group_id in group_ids}
    existing_groups = defaultdict(list)
    target_ids = [account.user_id for matches in accounts.values() for account, tenant in matches if tenant == tenant_id]
    for user_id, group_id in session.execute(
        select(TenantGroupUser.user_id, TenantGroupUser.group_id).where(
            TenantGroupUser.user_id.in_(target_ids),
            TenantGroupUser.group_id.in_(group_names),
            TenantGroupUser.delete_flag == "N",
        ).order_by(TenantGroupUser.group_id),
    ):
        existing_groups[user_id].append(group_id)

    result = []
    for row, email, name in zip(rows, emails, names):
        issues = []
        matches = accounts.get(email, ())
        target = matches[0][0] if len(matches) == 1 and matches[0][1] == tenant_id else None
        old_roles = normalize_roles(target.user_roles, allow_empty=True) if target else ()
        action = "update" if target else "create"
        if not email:
            issues.append({"code": "email_invalid"})
        elif duplicates[email] > 1:
            issues.append({"code": "email_duplicate"})
        elif matches and not target:
            issues.append({"code": "email_unavailable"})
        if row.invalid_cells and (set(row.invalid_cells) - ({"password"} if target else set())):
            issues.append({"code": "cell_invalid"})
        if name is None or (not name and not target):
            issues.append({"code": "name_invalid"})
        elif name:
            name_key = keys[name]
            if name_counts[name_key] > 1:
                issues.append({"code": "name_duplicate"})
            name_owner = existing_name_owners.get(name_key)
            if name_owner and (target is None or target.user_id != name_owner):
                issues.append({"code": "name_unavailable"})
        if has_any_role(old_roles, SPECIAL_ROLES):
            issues.append({"code": "account_protected"})
        roles, group_ids = _choices(row, groups, issues)
        if not target and row.password and not validate_password_strength(row.password):
            issues.append({"code": "password_weak"})
        new_roles = roles or old_roles or ("USER",)
        if target and target.user_id == actor_id and has_any_role(old_roles, TENANT_ADMIN_ROLES) and not has_any_role(
            new_roles, TENANT_ADMIN_ROLES,
        ):
            issues.append({"code": "self_admin"})
        result.append({
            "line": row.line, "name": row.name, "email": email or row.email, "roles": row.roles, "groups": row.groups,
            "action": "problem" if issues else action, "issues": issues,
            "user_id": target.user_id if target else None, "old_roles": list(old_roles),
            "existing_name": target.username if target else None,
            "new_roles": list(new_roles), "group_ids": group_ids,
            "result_groups": [group_names[group_id] for group_id in (
                group_ids if row.groups else existing_groups.get(target.user_id if target else None, ())
            )],
        })
    return result


def _summary(plan):
    counts = Counter(item["action"] for item in plan)
    return {"total": len(plan), "create": counts["create"], "update": counts["update"], "problem": counts["problem"]}


def _public_preview(plan):
    fields = ("line", "name", "email", "roles", "groups", "action", "issues")
    return [{field: item[field] for field in fields} for item in plan]


def preview_import(owner, payload):
    rows = read_import_workbook(payload)
    with get_db_session() as session:
        plan = _plan(session, owner, rows)
    batch_id = _CACHE.prepare(owner, {"rows": [asdict(row) for row in rows], "plan": plan})
    return {"batch_id": batch_id, "summary": _summary(plan), "rows": _public_preview(plan)}


def export_problems(owner, batch_id):
    preview = _CACHE.preview(batch_id, owner)
    rows = [
        ImportRow(**row).work_values()
        for row, plan in zip(preview["rows"], preview["plan"]) if plan["action"] == "problem"
    ]
    if not rows:
        raise ImportBatchError("no_problem_rows")
    return write_workbook(INPUT_HEADERS, rows)


def _check_admin_count(session, tenant_id, plan):
    delta = sum(
        has_any_role(item["new_roles"], TENANT_ADMIN_ROLES) - has_any_role(item["old_roles"], TENANT_ADMIN_ROLES)
        for item in plan
    )
    final_count = active_admin_count(session, tenant_id) + delta
    if final_count < 1:
        raise ImportBatchError("last_admin")
    if delta > 0 and final_count > get_config_snapshot().get("MAX_ADMINS_PER_TENANT"):
        raise ImportBatchError("admin_limit")


def _replace_groups(session, tenant_id, user_id, ids, actor_id):
    tenant_groups = select(TenantGroupInfo.group_id).where(TenantGroupInfo.tenant_id == tenant_id)
    active = (
        TenantGroupUser.user_id == user_id, TenantGroupUser.delete_flag == "N",
        TenantGroupUser.group_id.in_(tenant_groups),
    )
    previous = set(session.scalars(select(TenantGroupUser.group_id).where(*active)))
    wanted = set(ids)
    if previous - wanted:
        session.execute(
            update(TenantGroupUser).where(*active, TenantGroupUser.group_id.in_(previous - wanted))
            .values(delete_flag="Y", updated_by=actor_id)
        )
    for group_id in sorted(wanted - previous):
        add_user_to_group(group_id, user_id, actor_id, db_session=session)


def _apply(session, owner, rows, plan):
    actor_id, tenant_id = owner
    for item in plan:
        if item["user_id"] and item["old_roles"] != item["new_roles"]:
            write_roles(session, item, item["new_roles"], actor_id)

    results = []
    for row, item in zip(rows, plan):
        user_id = item["user_id"]
        password = ""
        name = item["existing_name"] or ""
        if not user_id:
            password = row.password or generate_temporary_password()
            account = create_account(
                item["email"], hash_password(password), db_session=session, created_by=actor_id,
                must_change_password=True, username=row.name,
            )
            user_id = account["user_id"]
            name = account["username"]
            insert_user_tenant(user_id, tenant_id, created_by=actor_id, db_session=session, roles=item["new_roles"])
        if row.groups:
            _replace_groups(session, tenant_id, user_id, item["group_ids"], actor_id)
        results.append({
            "email": item["email"], "name": name, "roles": ", ".join(item["new_roles"]),
            "groups": ", ".join(item["result_groups"]),
            "action": item["action"], "password": password,
        })
    return results


def execute_import(owner, batch_id):
    actor_id, tenant_id = owner
    with bulk_user_operation(tenant_id) as connection:
        preview = _CACHE.preview(batch_id, owner, renew=True)
        if _summary(preview["plan"])["problem"]:
            raise ImportBatchError("preview_has_problems")
        rows = [ImportRow(**row) for row in preview["rows"]]
        with Session(connection) as session, session.begin():
            lock_tenants(session, [tenant_id])
            lock_username_writes(session)
            check_managed_user_scope(locked_members(session, [actor_id]).get(actor_id), tenant_id)
            _check_tenant(tenant_id, session)
            plan = _plan(session, owner, rows, lock=True)
            if plan != preview["plan"]:
                raise ImportBatchError("preview_changed")
            _check_admin_count(session, tenant_id, plan)
            results = _apply(session, owner, rows, plan)
        available = _CACHE.finish(batch_id, owner, results)
    if not available:
        results = [{**row, "password": ""} for row in results]
    return {"batch_id": batch_id, "summary": _summary(plan), "rows": results, "result_available": available}


def export_result(owner, batch_id):
    def result_workbook(rows):
        return write_workbook(RESULT_HEADERS, (
            tuple((row[field] or "已有用户，密码不变") if field == "password" else row[field] for field in RESULT_FIELDS)
            for row in rows
        ))

    return _CACHE.consume_result(batch_id, owner, result_workbook)


def discard_import(owner, batch_id):
    _CACHE.discard(batch_id, owner)
