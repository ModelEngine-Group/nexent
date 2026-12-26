# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""The Creator permissions section reads and replaces Agent grants on the Runtime side.

The editable-grant check that precedes these functions has its own tests; here the
draft row, the session and the grant storage writes are served from memory.
"""

from contextlib import nullcontext

import pytest
from pydantic import ValidationError

from contracts.nl2agent.configuration import PermissionPatch
from permission.authorization.grants import GrantScope
from tools.nl2agent.configuration_fields import ConfigurationError, permission_grant_items
from infrastructure.rdb import nl2agent_configuration as creator_configuration
from infrastructure.rdb.agent_record import AgentInfo

TENANT = "tenant-a"
GROUPS = [{"group_id": 7, "name": "Dev"}, {"group_id": 8, "name": "Ops"}]


@pytest.fixture
def row(mocker):
    """An editable draft row whose summary columns show an earlier grant."""
    row = AgentInfo(
        agent_id=7, tenant_id=TENANT, version_no=0, is_main_agent=True, is_a2a=False,
        group_ids="7", ingroup_permission="EDIT",
    )
    mocker.patch.object(creator_configuration, "_configuration_draft", return_value=row)
    session = object()
    mocker.patch.object(creator_configuration, "get_db_session", side_effect=lambda: nullcontext(session))
    mocker.patch.object(creator_configuration, "_groups", return_value=GROUPS)
    return row


def grant_of(*items):
    return {"scope": "groups", "items": [{"group_id": group_id, "action": action} for group_id, action in items]}


def save(patch):
    return creator_configuration.save_draft_configuration(7, TENANT, "author", "permissions", patch)


class TestReadPermissions:
    def test_the_section_shows_the_grants_of_the_grant_table(self, row, mocker):
        read = mocker.patch.object(
            creator_configuration, "read_agent_grant_items", return_value=[{"group_id": 7, "action": "view"}],
        )

        section = creator_configuration.read_draft_configuration(7, TENANT, "author", "permissions")

        # The row's summary columns say ``7, EDIT``; the section reports the grant table.
        assert section == {
            "grant": {"scope": "groups", "items": [{"group_id": 7, "action": "view"}]},
            "is_main_agent": True,
            "is_a2a": False,
            "groups": GROUPS,
        }
        assert read.call_args.kwargs == {"tenant_id": TENANT, "agent_id": 7}

    def test_an_agent_without_grants_shows_an_empty_grant(self, row, mocker):
        mocker.patch.object(creator_configuration, "read_agent_grant_items", return_value=[])

        section = creator_configuration.read_draft_configuration(7, TENANT, "author", "permissions")

        assert section["grant"] == {"scope": "groups", "items": []}


class TestSavePermissions:
    def test_a_grant_patch_replaces_the_grants_and_reports_the_change(self, row, mocker):
        replace = mocker.patch.object(
            creator_configuration, "replace_agent_grant", return_value=("8", "READ_ONLY"),
        )

        changed = save({"grant": grant_of((8, "view")), "is_a2a": True})

        assert changed == ["is_a2a", "grant"]
        assert row.is_a2a is True
        assert replace.call_args.kwargs == {
            "agent_id": 7, "tenant_id": TENANT, "actor_id": "author", "items": [(8, "view")],
        }
        # The legacy columns keep a summary of the grants that were written.
        assert (row.group_ids, row.ingroup_permission) == ("8", "READ_ONLY")

    def test_a_patch_without_a_grant_leaves_the_grants_untouched(self, row, mocker):
        replace = mocker.patch.object(creator_configuration, "replace_agent_grant")

        assert save({"is_main_agent": False}) == ["is_main_agent"]

        assert row.is_main_agent is False
        replace.assert_not_called()
        assert (row.group_ids, row.ingroup_permission) == ("7", "EDIT")

    def test_an_empty_grant_removes_every_group_grant(self, row, mocker):
        replace = mocker.patch.object(creator_configuration, "replace_agent_grant", return_value=("", "PRIVATE"))

        assert save({"grant": grant_of()}) == ["grant"]

        assert replace.call_args.kwargs["items"] == []
        assert (row.group_ids, row.ingroup_permission) == ("", "PRIVATE")

    def test_an_unknown_group_is_rejected_before_anything_is_written(self, row, mocker):
        replace = mocker.patch.object(creator_configuration, "replace_agent_grant")

        with pytest.raises(ConfigurationError, match="invalid_permission_groups"):
            save({"grant": grant_of((99, "view")), "is_a2a": True})

        replace.assert_not_called()
        assert row.is_a2a is False
        assert (row.group_ids, row.ingroup_permission) == ("7", "EDIT")

    def test_the_row_is_locked_before_the_grants_are_replaced(self, row, mocker):
        """Every Agent grant writer locks the row first and takes the grant lock second."""
        order = []
        lock_options = {}

        def lock(*_args, **kwargs):
            order.append("row-lock")
            lock_options.update(kwargs)
            return row

        mocker.patch.object(creator_configuration, "_configuration_draft", side_effect=lock)
        mocker.patch.object(
            creator_configuration, "replace_agent_grant",
            side_effect=lambda *_args, **_kwargs: order.append("grant-write") or ("8", "READ_ONLY"),
        )

        save({"grant": grant_of((8, "view"))})

        assert order == ["row-lock", "grant-write"]
        assert lock_options == {"for_update": True}

    def test_the_save_records_the_editor(self, row, mocker):
        mocker.patch.object(creator_configuration, "replace_agent_grant", return_value=("8", "READ_ONLY"))

        save({"grant": grant_of((8, "view"))})

        assert row.updated_by == "author"


@pytest.mark.parametrize(
    "patch,expected",
    [
        ({"is_a2a": True}, None),
        ({"grant": None}, None),
        ({"grant": {"scope": "all", "items": []}}, GrantScope.ALL),
        ({"grant": {"scope": "groups", "items": []}}, []),
        (
            {"grant": {"scope": "groups", "items": [
                {"group_id": 7, "action": "edit"}, {"group_id": 8, "action": "view"},
            ]}},
            [(7, "edit"), (8, "view")],
        ),
    ],
)
def test_permission_grant_items(patch, expected):
    assert permission_grant_items(patch, groups=lambda: GROUPS) == expected


def test_permission_grant_items_rejects_a_group_of_another_tenant():
    with pytest.raises(ConfigurationError, match="invalid_permission_groups"):
        permission_grant_items({"grant": grant_of((7, "view"), (99, "edit"))}, groups=lambda: GROUPS)


class TestPermissionPatch:
    def test_the_patch_accepts_a_grant_and_the_agent_flags(self):
        patch = PermissionPatch.model_validate({"grant": grant_of((7, "edit")), "is_main_agent": False, "is_a2a": True})

        assert (patch.grant.items[0].group_id, patch.grant.items[0].action) == (7, "edit")
        assert (patch.is_main_agent, patch.is_a2a) == (False, True)

    @pytest.mark.parametrize(
        "legacy", [{"group_ids": [7]}, {"group_ids": "7", "ingroup_permission": "EDIT"}, {"ingroup_permission": "READ_ONLY"}]
    )
    def test_the_legacy_group_fields_are_rejected(self, legacy):
        """Grants travel only in ``grant``; the old columns are no longer request fields."""
        with pytest.raises(ValidationError):
            PermissionPatch.model_validate(legacy)

    @pytest.mark.parametrize(
        "grant",
        [
            {"scope": "unknown", "items": []},
            {"scope": "groups", "items": [{"group_id": 0, "action": "view"}]},
            {"scope": "groups", "items": [{"group_id": 7, "action": "view"}, {"group_id": 7, "action": "edit"}]},
            {"scope": "groups", "items": [{"group_id": 7}]},
        ],
    )
    def test_an_unsupported_grant_is_rejected(self, grant):
        with pytest.raises(ValidationError):
            PermissionPatch.model_validate({"grant": grant})
