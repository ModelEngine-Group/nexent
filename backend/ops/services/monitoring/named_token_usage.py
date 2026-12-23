# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Join published personal usage to the authorized tenant's current user directory."""

from collections import defaultdict

from sqlalchemy import select

from infrastructure.rdb.account_access import get_cas_identities
from infrastructure.rdb.account_record import TenantGroupInfo, TenantGroupUser, UserAccount, UserTenant
from infrastructure.rdb.client import get_db_session
from ops.services.monitoring.query import days_inclusive, token_usage_snapshot
from ops.services.monitoring.token_usage import summarize_usage_values


def token_user_directory(tenant, *, group, user_id, cas_viewer):
    members = select(UserTenant.user_id, UserAccount.user_email).join(
        UserAccount, UserAccount.user_id == UserTenant.user_id,
    ).where(
        UserTenant.tenant_id == tenant, UserTenant.delete_flag == "N", UserAccount.delete_flag == "N",
    ).distinct()
    if user_id is not None:
        members = members.where(UserTenant.user_id == user_id)
    if group is not None:
        memberships = select(TenantGroupUser.user_id).join(
            TenantGroupInfo, TenantGroupInfo.group_id == TenantGroupUser.group_id,
        ).where(
            TenantGroupInfo.tenant_id == tenant, TenantGroupInfo.delete_flag == "N", TenantGroupUser.delete_flag == "N",
        )
        if group == "ungrouped":
            members = members.where(UserTenant.user_id.not_in(memberships))
        else:
            members = members.where(UserTenant.user_id.in_(memberships.where(TenantGroupUser.group_id == group)))
    with get_db_session() as session:
        emails = dict(session.execute(members).tuples().all())
    cas = get_cas_identities(user for user, email in emails.items() if cas_viewer or not email)
    return {
        user: cas.get(user, {}).get("cas_username") or email or user
        for user, email in emails.items()
    }


def read_named_token_usage(service, *, tenant, start, end, group, cas_viewer,
                           search="", page=1, page_size=20, user_id=None):
    directory = token_user_directory(tenant, group=group, user_id=user_id, cas_viewer=cas_viewer)
    if user_id is not None and user_id not in directory:
        return None
    needle = search.strip().casefold()
    selected = {user: name for user, name in directory.items() if needle in name.casefold()}
    rows, _, covered_days, status = token_usage_snapshot(service, tenant=tenant, start=start, end=end)
    by_user = defaultdict(list)
    for row in rows:
        owner = row.get("initiator_user_id")
        if row["initiator_source"] == "interactive" and owner in selected:
            by_user[owner].append(row)
    fully_covered = status["coverage_state"] == "covered"

    if user_id is not None:
        usage = by_user[user_id]
        by_day = {row["statistic_date"]: row for row in usage}
        daily = []
        for day in days_inclusive(start, end):
            label = day.isoformat()
            day_rows = [by_day[label]] if label in by_day else []
            daily.append({"statistic_date": label, **summarize_usage_values(day_rows, covered=day in covered_days)})
        return {"data": {
            "user_id": user_id, "username": directory[user_id],
            "total": summarize_usage_values(usage, covered=fully_covered), "daily": daily,
        }, **status}

    items = [
        {"user_id": user, "username": name, **summarize_usage_values(by_user[user], covered=fully_covered)}
        for user, name in selected.items()
    ]
    items.sort(key=lambda item: (
        item["total_tokens"] is None, -int(item["total_tokens"] or 0), item["user_id"],
    ))
    offset = (page - 1) * page_size
    return {"data": {"items": items[offset:offset + page_size], "total": len(items)}, **status}
