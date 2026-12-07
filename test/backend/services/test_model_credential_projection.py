# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from copy import deepcopy

import pytest

from management.utils.model_credentials import sanitize_model_credentials


@pytest.mark.parametrize("secret,configured", [("fixture-secret", True), ("", False), (None, False)])
def test_model_presence_flags_without_secrets_or_source_mutation(secret, configured):
    row = {"model_id": 1, "model_type": "stt", "api_key": secret,
           "access_token": secret, "http_headers": {"Authorization": secret}}
    before = deepcopy(row)
    assert sanitize_model_credentials([row]) == [{
        "model_id": 1, "model_type": "stt", "has_api_key": configured,
        "has_access_token": configured,
    }]
    assert row == before


def test_nested_credentials_are_removed_without_adding_model_flags():
    assert sanitize_model_credentials({"extra": [{"api_key": "fixture", "access_token": "token", "keep": 0}]}) == {
        "extra": [{"keep": 0}]
    }
