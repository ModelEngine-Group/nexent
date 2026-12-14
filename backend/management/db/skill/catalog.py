# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import math
from typing import Any, Collection, Dict, List, Optional

from sqlalchemy import and_, false, func, or_, select, update
from sqlalchemy.orm import Session

from contracts.constants.constants import ASSET_OWNER_TENANT_ID, STATUS_NOT_SHARED, STATUS_PENDING_REVIEW, SYSTEM_USER_ID
from infrastructure.rdb.orm import as_dict, filter_property
from infrastructure.rdb.client import get_db_session
from management.db.repository_transactions import current_repository_session, lock_repository_source
from management.db.models import AgentInfo, SkillInfo, SkillInstance, SkillRepository

_UPDATE_ALLOWED_FIELDS = frozenset(
    {
        "name",
        "description",
        "source",
        "submitted_by",
        "category_id",
        "tags",
        "icon",
        "downloads",
        "skill_info_json",
        "skill_zip_base64",
        "status",
        "content",
    }
)


def insert_skill_repository_record(
    repository_data: Dict[str, Any],
    publisher_tenant_id: str,
    publisher_user_id: str,
    *,
    db_session: Session | None = None,
) -> int:
    """Insert a new skill repository listing record."""
    with get_db_session(db_session) as session:
        payload = {
            **repository_data,
            "publisher_tenant_id": publisher_tenant_id,
            "publisher_user_id": publisher_user_id,
            "created_by": publisher_user_id,
            "updated_by": publisher_user_id,
            "delete_flag": "N",
        }
        if payload.get("status") is None:
            payload["status"] = STATUS_NOT_SHARED


        new_record = SkillRepository(**filter_property(payload, SkillRepository))
        session.add(new_record)
        session.flush()
        return int(new_record.skill_repository_id)


def get_skill_repository_by_id_and_publisher(
    repository_id: int,
    publisher_tenant_id: Optional[str] = None,
    *,
    db_session: Session | None = None,
) -> Optional[dict]:
    """Fetch a repository listing scoped to the publisher tenant."""
    with get_db_session(db_session) as session:
        query = session.query(SkillRepository).filter(
            SkillRepository.skill_repository_id == repository_id,
            SkillRepository.delete_flag != "Y",
            or_(publisher_tenant_id is None, SkillRepository.publisher_tenant_id == publisher_tenant_id),
        )
        record = query.first()
        if record is not None and current_repository_session() is not None:
            lock_repository_source(session, "skill", publisher_tenant_id, record.skill_id)
            session.refresh(record)
        return as_dict(record) if record else None


def get_skill_repository_by_skill_id(
    skill_id: int,
    *,
    publisher_tenant_id: Optional[str] = None,
    statuses: Optional[Collection[str]] = None,
    db_session: Session | None = None,
) -> Optional[dict]:
    """Fetch an active repository listing by source skill_id."""
    with get_db_session(db_session) as session:
        lock_repository_source(session, "skill", publisher_tenant_id, skill_id)
        query = session.query(SkillRepository).filter(
            SkillRepository.skill_id == skill_id,
            SkillRepository.delete_flag != "Y",
        )
        if publisher_tenant_id is not None:
            query = query.filter(
                SkillRepository.publisher_tenant_id == publisher_tenant_id,
            )
        if statuses is not None:
            query = query.filter(SkillRepository.status.in_(list(statuses)))
        record = query.order_by(
            SkillRepository.update_time.desc().nulls_last(), SkillRepository.skill_repository_id.desc()
        ).first()
        return as_dict(record) if record else None


def count_skill_repository_agent_references(
    repository_id: int, source_skill_id: int, tenant_id: str
) -> int:
    """Count agents with a saved draft or current published binding to this listing."""
    statement = (
        select(func.count(SkillInstance.agent_id.distinct()))
        .select_from(SkillInstance)
        .join(SkillInfo, SkillInfo.skill_id == SkillInstance.skill_id)
        .join(
            AgentInfo,
            and_(
                AgentInfo.agent_id == SkillInstance.agent_id,
                AgentInfo.tenant_id == SkillInstance.tenant_id,
                AgentInfo.version_no == 0,
            ),
        )
        .where(
            SkillInstance.tenant_id == tenant_id,
            SkillInstance.delete_flag != "Y",
            AgentInfo.delete_flag != "Y",
            SkillInfo.delete_flag != "Y",
            or_(
                SkillInstance.version_no == 0,
                SkillInstance.version_no == AgentInfo.current_version_no,
            ),
            or_(
                and_(
                    SkillInfo.skill_id == source_skill_id,
                    or_(
                        SkillInfo.tenant_id.in_((tenant_id, ASSET_OWNER_TENANT_ID)),
                        SkillInfo.tenant_id.is_(None),
                    ),
                ),
                and_(
                    SkillInfo.source_repository_id == repository_id,
                    SkillInfo.tenant_id == tenant_id,
                ),
            ),
        )
    )
    with get_db_session() as session:
        return session.execute(statement).scalar_one()


def lock_skill_repository_source(skill_id: int, *, db_session: Session) -> bool:
    """Serialize listing mutations and deletion on the source Skill row."""
    deleted = db_session.scalar(
        select(SkillInfo.delete_flag).where(SkillInfo.skill_id == skill_id).with_for_update()
    )
    return deleted == "N"


def retire_inactive_skill_listings(
    skill_id: int,
    publisher_tenant_id: str,
    *,
    user_id: str | None,
    db_session: Session,
    keep_repository_id: int | None = None,
    include_pending_review: bool = False,
) -> None:
    """Soft-delete obsolete listings while preserving their snapshots for audit."""
    statuses = (STATUS_NOT_SHARED, STATUS_PENDING_REVIEW) if include_pending_review else (STATUS_NOT_SHARED,)
    statement = update(SkillRepository).where(
        SkillRepository.skill_id == skill_id,
        SkillRepository.publisher_tenant_id == publisher_tenant_id,
        SkillRepository.status.in_(statuses),
        SkillRepository.delete_flag != "Y",
    )
    if keep_repository_id is not None:
        statement = statement.where(SkillRepository.skill_repository_id != keep_repository_id)
    db_session.execute(statement.values(
        delete_flag="Y",
        update_time=func.now(),
        updated_by=user_id or SYSTEM_USER_ID,
    ))


def _apply_skill_repository_filters(
    query,
    *,
    publisher_tenant_id: str,
    status: Optional[str],
    skill_id: Optional[int],
    category_id: Optional[int],
    skill_ids: Optional[List[int]],
    publisher_skill_ids: Optional[Dict[str, List[int]]] = None,
    search: Optional[str],
    tag: Optional[str],
):
    query = query.filter(SkillRepository.delete_flag != "Y")
    if publisher_tenant_id is not None:
        query = query.filter(SkillRepository.publisher_tenant_id == publisher_tenant_id)
    if status:
        query = query.filter(SkillRepository.status == status)
    if skill_id is not None:
        query = query.filter(SkillRepository.skill_id == skill_id)
    if skill_ids is not None:
        query = query.filter(SkillRepository.skill_id.in_(skill_ids))
    if publisher_skill_ids is not None:
        scoped_predicates = [
            and_(
                SkillRepository.publisher_tenant_id == publisher,
                SkillRepository.skill_id.in_(scoped_skill_ids),
            )
            for publisher, scoped_skill_ids in publisher_skill_ids.items()
            if scoped_skill_ids
        ]
        query = query.filter(or_(*scoped_predicates) if scoped_predicates else false())
    if category_id is not None:
        query = query.filter(SkillRepository.category_id == category_id)
    if tag and tag.strip():
        query = query.filter(SkillRepository.tags.any(tag.strip()))

    keyword = (search or "").strip()
    if keyword:
        pattern = f"%{keyword}%"
        query = query.filter(
            or_(
                SkillRepository.name.ilike(pattern),
                SkillRepository.description.ilike(pattern),
                SkillRepository.source.ilike(pattern),
                SkillRepository.submitted_by.ilike(pattern),
                func.array_to_string(SkillRepository.tags, " ").ilike(pattern),
            )
        )
    return query


def list_skill_repository_summaries(
    publisher_tenant_id: Optional[str] = None,
    *,
    status: Optional[str] = None,
    skill_id: Optional[int] = None,
    skill_ids: Optional[List[int]] = None,
    category_id: Optional[int] = None,
    page: int = 1,
    page_size: int = 10,
    search: Optional[str] = None,
    tag: Optional[str] = None,
    sort_by_update_time: bool = False,
    publisher_skill_ids: Optional[Dict[str, List[int]]] = None,
    sort_by_published_time: bool = False,
    review_user_id: Optional[str] = None,
    creator_filter: tuple[str, bool] | None = None,
    publisher_skill_ids: Optional[Dict[str, List[int]]] = None,
) -> Dict[str, Any]:
    """List active repository summaries for a publisher tenant without heavy payloads."""
    safe_page = max(int(page or 1), 1)
    safe_page_size = max(int(page_size or 10), 1)

    with get_db_session() as session:
        query = session.query(
            SkillRepository.skill_repository_id,
            SkillRepository.publisher_tenant_id,
            SkillRepository.skill_id,
            SkillRepository.publisher_user_id,
            SkillRepository.submitted_by,
            SkillRepository.name,
            SkillRepository.description,
            SkillRepository.source,
            SkillRepository.status,
            SkillRepository.category_id,
            SkillRepository.tags,
            SkillRepository.icon,
            SkillRepository.downloads,
            SkillRepository.content,
            SkillRepository.published_at,
            SkillRepository.create_time,
            SkillRepository.update_time,
        )
        query = _apply_skill_repository_filters(
            query,
            publisher_tenant_id=publisher_tenant_id,
            status=status,
            skill_id=skill_id,
            skill_ids=skill_ids,
            category_id=category_id,
            search=search,
            tag=tag,
            publisher_skill_ids=publisher_skill_ids,
        )

        if review_user_id is not None:
            query = query.filter(or_(SkillRepository.status == "shared",
                SkillRepository.submitted_user_id == review_user_id,
                (SkillRepository.status == "not_shared") & (SkillRepository.publisher_user_id == review_user_id)))
        if creator_filter is not None:
            user_id, owned = creator_filter
            creator = SkillRepository.skill_info_json["created_by"].astext
            query = query.filter(
                creator == user_id if owned else creator.is_distinct_from(user_id)
            )
        total = query.count()
        order_by_fields = (
            (SkillRepository.update_time.desc(), SkillRepository.skill_repository_id.desc())
            if sort_by_update_time
            else (SkillRepository.skill_repository_id.desc(),)
        )
        if sort_by_published_time:
            order_by_fields = (SkillRepository.published_at.desc().nullslast(), SkillRepository.skill_repository_id.desc())
        rows = query.order_by(*order_by_fields).offset((safe_page - 1) * safe_page_size).limit(safe_page_size).all()

    items = [
        {
            "skill_repository_id": row.skill_repository_id,
            "publisher_tenant_id": getattr(row, "publisher_tenant_id", None),
            "skill_id": row.skill_id,
            "publisher_user_id": row.publisher_user_id,
            "submitted_by": row.submitted_by,
            "name": row.name,
            "description": row.description,
            "source": row.source,
            "status": row.status,
            "category_id": row.category_id,
            "tags": row.tags or [],
            "icon": row.icon,
            "downloads": row.downloads or 0,
            "content": row.content,
            "published_at": getattr(row, "published_at", None).isoformat() if getattr(row, "published_at", None) else None,
            "created_at": row.create_time.isoformat() if row.create_time else None,
            "update_time": row.update_time.isoformat() if row.update_time else None,
        }
        for row in rows
    ]
    return {
        "items": items,
        "pagination": {
            "page": safe_page,
            "page_size": safe_page_size,
            "total": total,
            "total_pages": math.ceil(total / safe_page_size) if total else 0,
        },
    }


def list_skill_repository_skill_refs(
    publisher_tenant_id: Optional[str] = None,
    *,
    status: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Return repository source identities before pagination."""
    with get_db_session() as session:
        query = session.query(
            SkillRepository.publisher_tenant_id,
            SkillRepository.skill_id,
        ).filter(SkillRepository.delete_flag != "Y")
        if publisher_tenant_id is not None:
            query = query.filter(
                SkillRepository.publisher_tenant_id == publisher_tenant_id
            )
        if status:
            query = query.filter(SkillRepository.status == status)
        rows = query.all()
    return [
        {
            "publisher_tenant_id": row.publisher_tenant_id,
            "skill_id": row.skill_id,
        }
        for row in rows
    ]


def list_skill_repository_tag_stats(publisher_tenant_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Return shared repository tags and their listing counts for one tenant."""
    with get_db_session() as session:
        rows = (
            session.query(
                func.unnest(SkillRepository.tags).label("tag"),
                func.count(SkillRepository.skill_repository_id).label("count"),
            )
            .filter(
                SkillRepository.delete_flag != "Y",
                or_(
                    publisher_tenant_id is None,
                    SkillRepository.publisher_tenant_id == publisher_tenant_id,
                ),
                SkillRepository.status == "shared",
            )
            .group_by("tag")
            .order_by("tag")
            .all()
        )
    return [{"tag": str(row.tag), "count": int(row.count)} for row in rows if row.tag]


def update_skill_repository_by_id(
    *,
    repository_id: int,
    publisher_tenant_id: str,
    user_id: str,
    updates: Dict[str, Any],
    publisher_user_id: str | None = None,
    db_session: Session | None = None,
) -> int:
    """Update a repository listing owned by the publisher tenant. Returns affected row count."""
    update_fields = {key: value for key, value in updates.items() if key in _UPDATE_ALLOWED_FIELDS}
    if not update_fields:
        return 0

    update_fields["updated_by"] = user_id
    if publisher_user_id is not None:
        update_fields["publisher_user_id"] = publisher_user_id

    with get_db_session(db_session) as session:
        result = session.execute(
            update(SkillRepository)
            .where(
                SkillRepository.skill_repository_id == repository_id,
                SkillRepository.publisher_tenant_id == publisher_tenant_id,
                SkillRepository.delete_flag != "Y",
            )
            .values(**update_fields)
        )
        return int(result.rowcount or 0)


def update_skill_repository_status_by_id(
    *,
    repository_id: int,
    status: str,
    user_id: str,
    filter_publisher_tenant_id: Optional[str] = None,
    publisher_tenant_id: Optional[str] = None,
    publisher_user_id: Optional[str] = None,
    submitted_by: Optional[str] = None,
    content: Optional[str] = None,
    expected_status: str | None = None,
    db_session: Session | None = None,
) -> int:
    """Update repository listing status by primary key. Returns affected row count."""
    update_values: Dict[str, Any] = {
        "status": status,
        "updated_by": user_id,
    }
    if publisher_tenant_id is not None:
        update_values["publisher_tenant_id"] = publisher_tenant_id
    if publisher_user_id is not None:
        update_values["publisher_user_id"] = publisher_user_id
    if submitted_by is not None:
        update_values["submitted_by"] = submitted_by
    if content is not None:
        update_values["content"] = content

    with get_db_session(db_session) as session:
        where_clauses = [
            SkillRepository.skill_repository_id == repository_id,
            SkillRepository.delete_flag != "Y",
        ]
        if filter_publisher_tenant_id is not None:
            where_clauses.append(SkillRepository.publisher_tenant_id == filter_publisher_tenant_id)
        if expected_status is not None:
            where_clauses.append(SkillRepository.status == expected_status)
        result = session.execute(update(SkillRepository).where(*where_clauses).values(**update_values))
        return int(result.rowcount or 0)


def reset_skill_repository_status(
    *,
    repository_id: int,
    skill_id: int,
    status: str,
    publisher_tenant_id: str,
    db_session: Session | None = None,
) -> int:
    """Set other active listings with the same skill and status to not_shared."""
    with get_db_session(db_session) as session:
        result = session.execute(
            update(SkillRepository)
            .where(
                SkillRepository.skill_id == skill_id,
                SkillRepository.status == status,
                SkillRepository.skill_repository_id != repository_id,
                SkillRepository.publisher_tenant_id == publisher_tenant_id,
                SkillRepository.delete_flag != "Y",
            )
            .values(status=STATUS_NOT_SHARED)
        )
        return int(result.rowcount or 0)


def increment_skill_repository_downloads(
    *,
    repository_id: int,
    user_id: Optional[str] = None,
    increment: int = 1,
) -> int:
    """Increment install count for a repository listing. Returns affected row count."""
    update_values: Dict[str, Any] = {
        "downloads": func.coalesce(SkillRepository.downloads, 0) + increment,
    }
    if user_id is not None:
        update_values["updated_by"] = user_id

    with get_db_session() as session:
        result = session.execute(
            update(SkillRepository)
            .where(
                SkillRepository.skill_repository_id == repository_id,
                SkillRepository.delete_flag != "Y",
            )
            .values(**update_values)
        )
        return int(result.rowcount or 0)


def list_skill_repository_by_skill_ids(
    skill_ids: List[int],
    *,
    statuses: Collection[str],
    publisher_tenant_id: str,
) -> List[dict]:
    """List repository rows for the given skills, scoped to publisher tenant and statuses."""
    if not skill_ids:
        return []

    status_list = list(statuses)
    with get_db_session() as session:
        rows = (
            session.query(
                SkillRepository.skill_repository_id,
                SkillRepository.skill_id,
                SkillRepository.status,
                SkillRepository.content,
                SkillRepository.downloads,
                SkillRepository.create_time,
            )
            .filter(
                SkillRepository.delete_flag != "Y",
                SkillRepository.publisher_tenant_id == publisher_tenant_id,
                SkillRepository.skill_id.in_(skill_ids),
                SkillRepository.status.in_(status_list),
            )
            .order_by(
                SkillRepository.skill_id,
                SkillRepository.create_time.desc(),
            )
            .all()
        )

    return [
        {
            "skill_repository_id": row.skill_repository_id,
            "skill_id": row.skill_id,
            "status": row.status,
            "content": row.content,
            "downloads": row.downloads,
            "create_time": row.create_time,
        }
        for row in rows
    ]
