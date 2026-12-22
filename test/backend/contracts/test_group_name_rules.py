# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""The name rules of the group create and update request models.

A group name is stored without surrounding whitespace, may be at most
GROUP_NAME_MAX_LENGTH characters long and may not contain the separator of
the tree location, because the location is displayed as a slash-separated
path of names.
"""
import ast
from pathlib import Path

import pytest
from pydantic import ValidationError as RequestValidationError

from contracts.access.identity import (
    GROUP_NAME_MAX_LENGTH,
    GroupCreateRequest,
    GroupUpdateRequest,
    normalize_group_name,
)

MODEL = Path(__file__).resolve().parents[3] / "infrastructure/rdb/account_record.py"
TOO_LONG = "String should have at most 100 characters"
TOO_SHORT = "String should have at least 1 character"
SEPARATOR = "Group name cannot contain '/'"

REJECTED_NAMES = [
    pytest.param("", TOO_SHORT, id="empty"),
    pytest.param("   ", TOO_SHORT, id="spaces-only"),
    pytest.param("\t\n", TOO_SHORT, id="tabs-and-newlines-only"),
    pytest.param("x" * (GROUP_NAME_MAX_LENGTH + 1), TOO_LONG, id="one-character-too-long"),
    pytest.param(f" {'x' * (GROUP_NAME_MAX_LENGTH + 1)} ", TOO_LONG, id="too-long-after-trimming"),
    pytest.param("R&D/EMEA", SEPARATOR, id="separator-inside"),
    pytest.param("/Sales", SEPARATOR, id="leading-separator"),
    pytest.param("Sales/", SEPARATOR, id="trailing-separator"),
]

ACCEPTED_NAMES = [
    pytest.param("  Sales  ", "Sales", id="trimmed"),
    pytest.param("R&D EMEA", "R&D EMEA", id="other-characters-kept"),
    pytest.param("研发部", "研发部", id="non-latin"),
    pytest.param("x" * GROUP_NAME_MAX_LENGTH, "x" * GROUP_NAME_MAX_LENGTH, id="exactly-at-the-limit"),
    pytest.param(
        f" {'x' * GROUP_NAME_MAX_LENGTH} ",
        "x" * GROUP_NAME_MAX_LENGTH,
        id="at-the-limit-after-trimming",
    ),
]


@pytest.mark.parametrize("name, expected", ACCEPTED_NAMES)
def test_create_request_keeps_the_name_without_surrounding_whitespace(name, expected):
    request = GroupCreateRequest(tenant_id="tenant-a", group_name=name)

    assert request.group_name == expected


@pytest.mark.parametrize("name, message", REJECTED_NAMES)
def test_create_request_rejects_a_name_that_breaks_the_rules(name, message):
    with pytest.raises(RequestValidationError, match=message):
        GroupCreateRequest(tenant_id="tenant-a", group_name=name)


@pytest.mark.parametrize("name, expected", ACCEPTED_NAMES)
def test_update_request_keeps_the_name_without_surrounding_whitespace(name, expected):
    request = GroupUpdateRequest(group_name=name)

    assert request.group_name == expected


@pytest.mark.parametrize("name, message", REJECTED_NAMES)
def test_update_request_rejects_a_name_that_breaks_the_rules(name, message):
    with pytest.raises(RequestValidationError, match=message):
        GroupUpdateRequest(group_name=name)


def test_update_request_still_allows_an_update_that_leaves_the_name_alone():
    """The name is optional on an update: a description-only change sends no name."""
    assert GroupUpdateRequest(group_description="New text").group_name is None
    assert GroupUpdateRequest().group_name is None


def test_the_name_limit_is_the_width_of_the_storage_column():
    """The model file is read as source so the check needs neither a database nor the ORM."""
    tree = ast.parse(MODEL.read_text(encoding="utf-8"))
    model_class = next(
        node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "TenantGroupInfo"
    )
    group_name = next(
        statement for statement in model_class.body
        if isinstance(statement, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "group_name" for target in statement.targets)
    )
    length = ast.unparse(group_name.value.args[0])

    assert length == f"String({GROUP_NAME_MAX_LENGTH})"


ALL_NAMES = REJECTED_NAMES + ACCEPTED_NAMES


@pytest.mark.parametrize(
    "name",
    [item.values[0] for item in ALL_NAMES],
    ids=[item.id for item in ALL_NAMES],
)
def test_request_models_and_the_group_write_agree_on_every_name(name):
    """A request the models accept is a name the write stores, and the other way round.

    The write checks the name again for callers that do not come through the
    request models. Both read the same rule, so the two can never disagree on
    whether a name is acceptable or on what is stored.
    """
    try:
        stored_by_write = normalize_group_name(name)
    except ValueError:
        stored_by_write = None

    for model in (GroupCreateRequest, GroupUpdateRequest):
        # The create model requires the tenant as well.
        fields = {"tenant_id": "tenant-a"} if model is GroupCreateRequest else {}
        try:
            request = model(group_name=name, **fields)
        except RequestValidationError:
            accepted = None
        else:
            accepted = request.group_name

        assert accepted == stored_by_write
