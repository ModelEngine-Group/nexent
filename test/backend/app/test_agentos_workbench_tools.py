# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from contracts.errors.exceptions import ValidationError
from infrastructure.rdb import workbench_skill_records


@pytest.fixture
def catalog(monkeypatch):
    row = {"tool_id": 8, "name": "shared", "class_name": "SharedTool", "source": "local",
           "params": [{"name": "enabled", "default": False}, {"name": "limit", "default": 10}]}
    session = Mock()
    session.execute.return_value.mappings.return_value.all.return_value = [row]
    monkeypatch.setattr(workbench_skill_records, "get_db_session", lambda: nullcontext(session))
    return session


def test_mounted_tool_overlays_only_declared_parameters(catalog):
    skills = [
        {"skill_id": 5, "name": "first", "tool_ids": [8], "config": {"enabled": True, "unrelated": "a"}},
        {"skill_id": 3, "name": "second", "tool_ids": [8], "config": {"enabled": True, "unrelated": "b"}},
    ]
    row, = workbench_skill_records.read_workbench_derived_tools(7, 3, "tenant-a", skills)
    assert row["params"] == [{"name": "enabled", "default": True}, {"name": "limit", "default": 10}]
    assert row["workbench_skill_ids"] == [3, 5]
    assert row["instance_params"] == {}
    catalog.execute.assert_called_once()


def test_conflicting_mounted_tool_overlays_fail_closed(catalog):
    skills = [
        {"skill_id": 5, "name": "first", "tool_ids": [8], "config": {"enabled": True}},
        {"skill_id": 3, "name": "second", "tool_ids": [8], "config": {"enabled": False}},
    ]
    with pytest.raises(ValidationError, match="enabled"):
        workbench_skill_records.read_workbench_derived_tools(7, 3, "tenant-a", skills)


def test_mount_without_tool_dependencies_skips_catalog_read(catalog):
    assert not workbench_skill_records.read_workbench_derived_tools(7, 3, "tenant-a", [])
    catalog.execute.assert_not_called()


def test_official_mount_merges_explicit_tool_once_and_preserves_stored_options(catalog):
    row = catalog.execute.return_value.mappings.return_value.all.return_value[0]
    row.update(is_available=True, tool_instance_id=31, mount_base_params={"enabled": True, "limit": 12})
    skill = {"skill_id": 5, "name": "official-alias", "tool_ids": [8], "config": {},
             "shared_tool": {"tool_id": 8, "requires_binding": False, "overrides": {"enabled": False}}}
    mounted, = workbench_skill_records.read_workbench_derived_tools(7, 3, "tenant-a", [skill])
    assert mounted["instance_params"] == {"enabled": False, "limit": 12}
    assert mounted["workbench_skill_ids"] == [5]
    assert row["mount_base_params"] == {"enabled": True, "limit": 12}


@pytest.mark.parametrize(("instances", "overrides", "require_binding", "error"), [
    (0, {}, True, "enabled shared Tool"),
    (1, {"observer": "untrusted"}, False, "Unknown Tool configuration"),
    (2, {}, False, "Ambiguous shared Tool"),
])
def test_invalid_official_mount_fails_closed(catalog, instances, overrides, require_binding, error):
    row = catalog.execute.return_value.mappings.return_value.all.return_value[0]
    row.update(is_available=True, tool_instance_id=31 if instances else None, mount_base_params={})
    if instances == 2:
        catalog.execute.return_value.mappings.return_value.all.return_value.append({**row, "tool_instance_id": 32})
    skill = {"skill_id": 5, "name": "official-alias", "tool_ids": [8], "config": {},
             "shared_tool": {"tool_id": 8, "requires_binding": require_binding, "overrides": overrides}}
    with pytest.raises(ValidationError, match=error):
        workbench_skill_records.read_workbench_derived_tools(7, 3, "tenant-a", [skill])
