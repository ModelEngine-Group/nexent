# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Model grant persistence shared by the model configuration writers."""

from contracts.errors.exceptions import ValidationError
from contracts.access.resource_grant import ModelGrantRequest
from permission.authorization import grant_storage
from permission.authorization.grants import GrantScope, ResourceType


class ModelGrantValidationError(ValueError):
    """Model grants name a group that cannot receive access."""


def save_model_grant(session, *, tenant_id, model_id, actor_id, grant=None):
    """Write explicit grants or the everyone default for a new model."""
    grant = ModelGrantRequest.model_validate(grant) if grant is not None else None
    try:
        grant_storage.replace(
            session,
            tenant_id=tenant_id or "",
            resource_type=ResourceType.MODEL,
            resource_id=str(model_id),
            actor_id=actor_id or "",
            scope=GrantScope(grant.scope) if grant is not None else GrantScope.ALL,
            items=[(item.group_id, item.action) for item in grant.items] if grant is not None else (),
        )
    except ValidationError as exc:
        raise ModelGrantValidationError(str(exc)) from exc
