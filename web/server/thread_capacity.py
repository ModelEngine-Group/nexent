# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Access control for process-local thread diagnostics exposed through Gateway."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from contracts.access.roles import has_any_role
from permission.identity.context import trusted_identity

if TYPE_CHECKING:
    from nexent.core.concurrency import ThreadManager


def operator_thread_capacity(manager: ThreadManager) -> JSONResponse:
    """Read the local snapshot for a verified platform administrator."""
    identity = trusted_identity()
    if not identity or identity.get("kind") != "session":
        raise HTTPException(status_code=401, detail="Authentication required")
    roles = identity.get("roles")
    if not has_any_role(identity.get("role") if roles is None else roles, {"SU"}):
        raise HTTPException(status_code=403, detail="Super administrator role required")
    return JSONResponse(jsonable_encoder(manager.snapshot()), headers={"Cache-Control": "no-store"})
