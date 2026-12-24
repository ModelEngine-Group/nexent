# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Local MCP writes preserve the existing owner, public and group edit rules."""

import pytest

from management.services.mcp.permission import can_edit_mcp_record


@pytest.mark.parametrize("owner,groups,permission,role,memberships,expected", [
    ("actor", "1", "PRIVATE", "DEV", [], True),
    ("other", None, "READ_ONLY", "USER", [], True),
    ("other", "1", "EDIT", "DEV", [1], True),
    ("other", "1", "READ_ONLY", "DEV", [1], False),
    ("other", "1", "READ_ONLY", "ADMIN", [1], True),
    ("other", "1", "PRIVATE", "ADMIN", [1], False),
    ("other", "1", "EDIT", "ADMIN", [2], False),
    ("other", "1", "EDIT", "DEV", [2], False),
    ("other", "", "EDIT", "DEV", [1], False),
    ("other", " 1, 2 ", "EDIT", "DEV", [2], True),
])
def test_record_edit_permission(owner, groups, permission, role, memberships, expected):
    record = {"created_by": owner, "group_ids": groups, "ingroup_permission": permission}
    assert can_edit_mcp_record(record, "actor", role, memberships) is expected


@pytest.mark.parametrize("role,memberships,permission,expected", [
    (["ADMIN"], [1], "READ_ONLY", True),       # multi-role management still edits
    (["USER", "ADMIN"], [1], "READ_ONLY", True),
    (["R10001"], [1], "EDIT", True),           # custom role edits a group EDIT grant
    (["R10001"], [1], "READ_ONLY", False),     # custom role read-only on READ grant
    (["R10001"], [2], "EDIT", False),          # no group intersection
    (["DEV", "R10001"], [1], "EDIT", True),
])
def test_record_edit_permission_multi_role(role, memberships, permission, expected):
    record = {"created_by": "other", "group_ids": "1", "ingroup_permission": permission}
    assert can_edit_mcp_record(record, "actor", role, memberships) is expected
