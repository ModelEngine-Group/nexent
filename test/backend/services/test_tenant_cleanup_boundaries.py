# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Tenant removal must not start a local cascade before Runtime confirms cleanup."""

from unittest.mock import call

import pytest

from management.services.identity import tenants


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [tenants.RuntimeServiceUnavailableError, tenants.RuntimeServiceTimeoutError])
async def test_runtime_outage_stops_local_cascade(mocker, failure):
    mocker.patch.object(tenants, "tenant_exists", return_value=True)
    deactivate = mocker.patch.object(tenants, "deactivate_tenant_models", side_effect=failure("offline"))
    cleanup = mocker.patch.object(tenants, "prepare_tenant_cleanup")
    users = mocker.patch.object(tenants, "get_users_by_tenant_id")
    with pytest.raises(failure):
        await tenants.delete_tenant("t", "admin")
    deactivate.assert_awaited_once_with("admin", "t")
    cleanup.assert_not_called()
    users.assert_not_called()


@pytest.mark.asyncio
async def test_only_stale_name_row_is_removed_for_missing_tenant(mocker):
    mocker.patch.object(tenants, "tenant_exists", return_value=False)
    mocker.patch.object(tenants, "get_single_config_info", return_value={"tenant_config_id": 12})
    remove = mocker.patch.object(tenants, "delete_config_by_tenant_config_id")
    deactivate = mocker.patch.object(tenants, "deactivate_tenant_models")
    with pytest.raises(tenants.NotFoundException):
        await tenants.delete_tenant("t", "admin")
    remove.assert_called_once_with(12)
    deactivate.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("listing_failed", [True, False])
async def test_skill_cleanup_stays_in_target_tenant(mocker, tmp_path, listing_failed):
    mocker.patch.object(tenants, "CONTAINER_SKILLS_PATH", str(tmp_path))
    db = mocker.patch.object(tenants, "skill_db")
    for name in ("tenant", "neighbor"):
        (tmp_path / name).mkdir()
    if listing_failed:
        db.delete_skill_instances_by_tenant.side_effect = RuntimeError("unavailable")
        db.list_skills.side_effect = RuntimeError("unavailable")
    else:
        db.list_skills.return_value = [{"name": "a"}, {}, {"name": "b"}]
        db.delete_skill.side_effect = [RuntimeError("unavailable"), None]
    await tenants._delete_skills_for_tenant("tenant", "actor")
    db.delete_skill_instances_by_tenant.assert_called_once_with("tenant", "actor")
    assert not (tmp_path / "tenant").exists() and (tmp_path / "neighbor").exists()
    if listing_failed:
        db.delete_skill.assert_not_called()
    else:
        assert db.delete_skill.call_args_list == [call("a", "tenant", "actor"), call("b", "tenant", "actor")]


def test_listing_filters_missing_tenants_before_paging(mocker):
    mocker.patch.object(tenants, "get_all_tenant_ids", return_value=["a", "gone", "b"])
    mocker.patch.object(tenants, "get_existing_tenant_ids", return_value=["a", "b"])
    read = mocker.patch.object(tenants, "get_tenant_info", side_effect=tenants.NotFoundException("gone"))
    page = tenants.get_tenants_paginated(page=2, page_size=1)
    assert page["total"] == 2 and page["data"][0]["tenant_id"] == "b"
    read.assert_called_once_with("b", verified_exists=True)
    mocker.patch.object(tenants, "get_single_config_info", side_effect=[None, {"config_value": "taken"}])
    assert tenants.check_tenant_name_exists("taken", exclude_tenant_id="a")
