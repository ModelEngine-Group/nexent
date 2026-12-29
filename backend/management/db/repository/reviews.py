# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Authorized review-table queries and legacy repository mappings."""

from contracts.access.roles import has_any_role
from permission.authorization.rbac import has_permission
from permission.authorization.roles import is_super_admin
from management.db.agent.models import AgentRepository
from infrastructure.rdb.mcp_execution_records import McpMarketRecord
from infrastructure.rdb.resource_review_model import ResourceReview
from infrastructure.rdb.skill_execution_records import SkillRepository
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import aliased

REVIEW_MODELS = {
    "agent": (
        AgentRepository,
        "agent_repository_id",
        "publisher_tenant_id",
        "status",
        "agent_id",
    ),
    "skill": (
        SkillRepository,
        "skill_repository_id",
        "publisher_tenant_id",
        "status",
        "skill_id",
    ),
    "mcp": (
        McpMarketRecord,
        "market_id",
        "tenant_id",
        "review_status",
        "source_mcp_id",
    ),
}


def scope_conditions(resource_type, user_id, tenant_id, role):
    r = ResourceReview
    conditions = [r.delete_flag == "N", r.resource_type == resource_type]
    global_mcp = resource_type == "mcp" and is_super_admin(role)
    if not global_mcp:
        conditions.append(r.tenant_id == tenant_id)
    if not global_mcp and not any(
        has_permission(role, f"{resource_type}_market:{action}", tenant_id=tenant_id)
        for action in ("audit", "full_scope")
    ):
        conditions.append(r.submitted_user_id == user_id)
    return conditions


def authorized_scope(user_id, tenant_id, role):
    return or_(
        *(
            and_(*scope_conditions(kind, user_id, tenant_id, role))
            for kind in REVIEW_MODELS
        )
    )


def list_reviews(session, user_id, tenant_id, role, query):
    r = ResourceReview
    filters = [authorized_scope(user_id, tenant_id, role)]
    if query.resource_type != "all":
        filters.append(r.resource_type == query.resource_type)
    if query.status != "all":
        filters.append(r.review_status == query.status)
    if query.search:
        filters.append(
            r.resource_snapshot["payload"]["display_name"].astext.icontains(
                query.search, autoescape=True
            )
            | r.resource_snapshot["payload"]["name"].astext.icontains(
                query.search, autoescape=True
            )
            | r.resource_snapshot["payload"]["mcp_name"].astext.icontains(
                query.search, autoescape=True
            )
        )
    total = session.scalar(select(func.count()).select_from(r).where(*filters))
    rows = session.scalars(
        select(r)
        .where(*filters)
        .order_by(r.submitted_at.desc(), r.review_id.desc())
        .offset((query.page - 1) * query.page_size)
        .limit(query.page_size)
    ).all()
    return rows, int(total or 0)


def current_listing_owners(session, rows, *, for_update=False):
    """Map only the latest approval of each live listing, in one query per type."""
    owners = {}
    r = ResourceReview
    for kind, (model, key, tenant, status, source) in REVIEW_MODELS.items():
        ids = [
            row.review_id for row in rows
            if row.resource_type == kind and row.review_status == "approved" and row.repository_id is not None
        ]
        if not ids:
            continue
        approval = aliased(ResourceReview)
        latest = (
            select(approval.review_id)
            .where(
                approval.tenant_id == r.tenant_id,
                approval.resource_type == kind,
                approval.repository_id == r.repository_id,
                approval.delete_flag == "N",
                approval.review_status == "approved",
            )
            .order_by(approval.reviewed_at.desc().nulls_last(), approval.review_id.desc())
            .limit(1)
            .correlate(r)
            .scalar_subquery()
        )
        owner = model.user_id if kind == "mcp" else model.publisher_user_id
        if kind == "skill":
            owner = func.coalesce(func.nullif(model.skill_info_json["created_by"].astext, ""), owner)
        statement = (
            select(r.review_id, owner)
            .join(model, getattr(model, key) == r.repository_id)
            .where(
                r.review_id.in_(ids),
                r.review_id == latest,
                getattr(model, tenant) == r.tenant_id,
                getattr(model, source) == r.source_resource_id,
                getattr(model, status) == "shared",
                model.delete_flag == "N",
            )
        )
        if kind == "agent":
            statement = statement.where(model.version_no == r.version_no)
        if for_update:
            statement = statement.with_for_update(of=model)
        owners.update(session.execute(statement).all())
    return owners


def get_review(session, review_id, user_id, tenant_id, role, *, for_update=False):
    statement = select(ResourceReview).where(
        ResourceReview.review_id == review_id,
        authorized_scope(user_id, tenant_id, role),
    )
    if for_update:
        statement = statement.with_for_update().execution_options(
            populate_existing=True
        )
    return session.scalar(statement)
