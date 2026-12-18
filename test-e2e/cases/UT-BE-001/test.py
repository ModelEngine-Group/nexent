# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""D1 backend unit contracts derived from the functional baseline.

These tests import production modules directly and never import Nexent's old
``test`` package. External services and databases are replaced at the module
boundary; assertions describe user-visible policy, not implementation calls.
"""

from __future__ import annotations

import permission.authentication.session as depends_dependencies
from types import SimpleNamespace

import pytest
from fastapi import HTTPException


STAGE = pytest.mark.stage("D1")


@STAGE
@pytest.mark.case_id("UT-BE-001")
def test_permission_core_flow(monkeypatch: pytest.MonkeyPatch) -> None:
    import permission.authorization.dependencies as depends
    from permission.authorization import rbac
    from permission.authorization.models import CurrentUser
    from permission.authorization.tenant_scope import resolve_tenant_scope

    monkeypatch.setattr(depends_dependencies, "_gateway_identity", lambda kind="session": None)
    monkeypatch.setattr(depends_dependencies, "get_current_user_context", lambda token: ("u1", "t1", "ADMIN"))
    user = depends_dependencies.authenticate("Bearer verified", None)
    assert user == CurrentUser("u1", "t1", "ADMIN", roles=("ADMIN",))

    monkeypatch.setattr(rbac, "_INITIALIZED", True)
    monkeypatch.setattr(rbac, "_ROLE_PERMISSIONS", {"ADMIN": {"agent:read"}})
    monkeypatch.setattr(depends, "has_permission", rbac.has_permission)
    assert depends.require("agent:read")(user) is user
    assert resolve_tenant_scope(user, None) == "t1"




def _profile(version: str = "2026-01") -> SimpleNamespace:
    return SimpleNamespace(
        context_window_tokens=128_000,
        max_input_tokens=120_000,
        max_output_tokens=8_000,
        default_output_reserve_tokens=4_000,
        tokenizer_family="openai",
        capability_profile_version=version,
    )
