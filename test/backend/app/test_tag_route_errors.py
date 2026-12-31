# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Preserve tag operation status and conflict metadata across endpoints."""

from inspect import isawaitable
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from management.api.tag import management as tags


BODY = SimpleNamespace(status="ACTIVE", sort_order=1, targets=[], document_ids=["doc"],
                       predicates=[], value_ids=[1], resource_ids=["a"])


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint,method,args", [
    (tags.list_tag_libraries, "list_libraries", ()),
    (tags.list_tag_definitions, "list_definitions", (1,)),
    (tags.update_tag_definition, "update_definition", (1, 2, BODY)),
    (tags.update_tag_definition_status, "set_definition_status", (1, 2, BODY)),
    (tags.update_tag_definition_order, "set_definition_order", (1, 2, BODY)),
    (tags.move_tag_definition_to_top, "move_definition_to_top", (1, 2)),
    (tags.get_tag_definition_usage, "get_definition_usage", (1, 2)),
    (tags.delete_tag_definition, "delete_definition", (1, 2)),
    (tags.create_tag_value, "create_value", (1, 2, BODY)),
    (tags.update_tag_value, "update_value", (1, 2, 3, BODY)),
    (tags.update_tag_value_status, "set_value_status", (1, 2, 3, BODY)),
    (tags.update_tag_value_order, "set_value_order", (1, 2, 3, BODY)),
    (tags.get_tag_value_usage, "get_value_usage", (1, 2, 3)),
    (tags.delete_tag_value, "delete_value", (1, 2, 3)),
    (tags.get_document_tag_batch_status, "get_document_tag_batch_status", (BODY,)),
    (tags.replace_resource_tag_assignments_bulk, "replace_resource_assignments_bulk", ("agent", BODY)),
    (tags.filter_resource_tag_assignments, "filter_resource_ids_for_caller", ("agent", BODY)),
    (tags.get_document_tag_projection_status, "get_document_projection_status", ("document", "doc")),
    (tags.get_resource_legacy_flat_tags_projection, "get_legacy_flat_tags_projection", ("agent", "a")),
    (tags.get_resource_tag_assignments, "get_resource_assignments", ("agent", "a")),
    (tags.replace_resource_tag_assignments, "replace_resource_assignments", ("agent", "a", BODY)),
])
@pytest.mark.parametrize("error,status", [
    (tags.ValidationError, 400),
    (tags.TagManagementNotFoundError, 404),
    (tags.TagManagementConflictError, 409),
])
async def test_service_errors(mocker, endpoint, method, args, error, status):
    mocker.patch.object(tags, "require_tag_management")
    mocker.patch.object(tags, "get_current_user_context", return_value=("actor", "tenant", "ADMIN"))
    mocker.patch.object(tags, "_assignment_caller", return_value="caller")
    failure = error("blocked", details={"bindings": 1}) if status == 409 else error("blocked")
    operation = mocker.patch.object(tags.TagManagementService, method, side_effect=failure)
    with pytest.raises(HTTPException) as caught:
        result = endpoint(*args, authorization="token")
        if isawaitable(result):
            await result
    operation.assert_called_once()
    assert caught.value.status_code == status
    if status == 409:
        assert caught.value.detail == {"message": "blocked", "details": {"bindings": 1}}


def test_denied_definition_delete_never_writes(mocker):
    mocker.patch.object(tags, "require_tag_management", side_effect=PermissionError("denied"))
    mocker.patch.object(tags, "get_current_user_context", return_value=("actor", "tenant", "USER"))
    delete = mocker.patch.object(tags.TagManagementService, "delete_definition")
    with pytest.raises(HTTPException) as caught:
        tags.delete_tag_definition(1, 2, authorization="token")
    assert caught.value.status_code == 403
    delete.assert_not_called()
