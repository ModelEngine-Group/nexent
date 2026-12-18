# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""D1 backend unit contracts derived from the functional baseline.

These tests import production modules directly and never import Nexent's old
``test`` package. External services and databases are replaced at the module
boundary; assertions describe user-visible policy, not implementation calls.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException


STAGE = pytest.mark.stage("D1")






def _profile(version: str = "2026-01") -> SimpleNamespace:
    return SimpleNamespace(
        context_window_tokens=128_000,
        max_input_tokens=120_000,
        max_output_tokens=8_000,
        default_output_reserve_tokens=4_000,
        tokenizer_family="openai",
        capability_profile_version=version,
    )








@STAGE
@pytest.mark.case_id("UT-BE-006")
def test_auth_helpers_trust_only_validated_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    import permission.authentication.session as auth_utils
    import permission.authentication.northbound as northbound_auth

    # Account persistence is an external boundary of this credential-helper case.
    monkeypatch.setattr(northbound_auth, "require_active_account", lambda user_id: {"user_id": user_id})
    monkeypatch.setattr(northbound_auth, "get_token_by_access_key", lambda key: None)
    from contracts.errors.exceptions import TokenExpiredError
    with pytest.raises(TokenExpiredError):
        northbound_auth.authenticate_api_key("Bearer unsigned.payload.claims")
    monkeypatch.setattr(
        northbound_auth,
        "get_token_by_access_key",
        lambda key: {"user_id": "u1", "delete_flag": "N"} if key == "verified" else None,
    )
    monkeypatch.setattr(northbound_auth, "get_user_tenant_by_user_id", lambda user_id: {"tenant_id": "t1"})
    identity = northbound_auth.authenticate_api_key("Bearer verified")
    assert (identity.user_id, identity.tenant_id) == ("u1", "t1")
    assert auth_utils.resolve_tenant_id_from_user_tenant_record({"tenant_id": "t1"}) == "t1"
