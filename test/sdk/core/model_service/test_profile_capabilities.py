# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Complete capability contracts preserve unknown state and reject undeclared fields."""

import pytest
from nexent.core.model_service.profiles.contracts import ProfileCapabilities
from pydantic import ValidationError


@pytest.mark.parametrize(
    "group,field",
    [
        ("modalities", "input"),
        ("modalities", "output"),
        ("response", "supported_finish_reasons"),
    ],
)
def test_empty_list_is_explicit_and_not_missing(group, field):
    value = ProfileCapabilities.model_validate({group: {field: []}})
    assert getattr(getattr(value, group), field) == []
    with pytest.raises(ValidationError):
        ProfileCapabilities.model_validate({group: {field: ["same", "same"]}})
