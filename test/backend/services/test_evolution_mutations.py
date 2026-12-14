# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from types import SimpleNamespace as Row

import pytest

from contracts.errors.exceptions import AppException
from management.services.evolution.mutations import check_approval, revise_content


def test_revision_preserves_field_and_parent():
    change = dict(
        component="tool_config",
        field_path="params.top_k",
        binding_id=2,
        before=1,
        after=2,
        type="integer",
        min=1,
        max=5,
    )
    delta, changes = revise_content(change, [change], 3)
    assert delta["before"] == 2 and changes[0]["before"] == 1
    assert changes[0]["after"] == 3 and change["after"] == 2
    with pytest.raises(AppException):
        revise_content(change, [change], True)


def test_only_complete_validated_candidate_is_approvable():
    row = Row(result="ACCEPTED")
    c = Row(validation={"destination": {"agent_id": 9}, "full": {"report_evaluation_id": 1}})
    check_approval(row, c, {"agent_id": 9})
    for target in ({"agent_id": 7}, None):
        with pytest.raises(AppException):
            check_approval(row, c, target)
    row.result = "REJECTED"
    with pytest.raises(AppException):
        check_approval(row, c, {"agent_id": 9})
