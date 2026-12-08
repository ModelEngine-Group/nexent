# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve Run-owned Workbench mount overrides using shared storage."""

from fastapi import HTTPException
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from contracts.agentos import WorkbenchDebugSkillLookup, WorkbenchSkillLookup
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb.workbench_mounts import read_workbench_skill_mounts
from infrastructure.redis.workbench_debug_grant import WorkbenchDebugGrantUnavailable, read_workbench_debug_grant


def fetch_workbench_skill_mounts(
    lookup: WorkbenchSkillLookup | WorkbenchDebugSkillLookup, actor: ServicePrincipal,
) -> dict[int, dict]:
    debug = isinstance(lookup, WorkbenchDebugSkillLookup)
    try:
        if debug:
            mounts = read_workbench_debug_grant(lookup, actor)
        else:
            mounts = read_workbench_skill_mounts(lookup, actor.user_id, actor.tenant_id)
    except ValueError as exc:
        if not debug:
            raise HTTPException(status_code=409, detail={"code": "AGENTOS_SKILL_REVISION_MISMATCH"}) from exc
        raise HTTPException(status_code=503, detail={"code": "AGENTOS_WORKBENCH_SCOPE_UNAVAILABLE"}) from exc
    except (RedisError, SQLAlchemyError, WorkbenchDebugGrantUnavailable) as exc:
        raise HTTPException(status_code=503, detail={"code": "AGENTOS_WORKBENCH_SCOPE_UNAVAILABLE"}) from exc
    if mounts is None:
        raise HTTPException(status_code=404, detail={"code": "AGENTOS_SKILL_NOT_FOUND"})
    return {mount.skill_id: mount.config_values for mount in mounts.mounts}
