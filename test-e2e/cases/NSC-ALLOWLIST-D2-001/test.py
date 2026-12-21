# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify the Ops allowlist HTTP surface with substituted storage."""

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from management.services.permission.identity.session import authenticate
from ops.api.application import create_app
from ops.services.system_configuration import SandboxAllowlistConflict
from permissions.models import CurrentUser

PATH = "/system_configurations/sandbox_network_allowlist"


@pytest.mark.case_id("NSC-ALLOWLIST-D2-001")
@pytest.mark.stage("D2")
def test_sandbox_allowlist_http_contract():
    app = create_app()
    pending = {"desired_version": 1, "applied_version": None, "status": "pending"}
    su = CurrentUser("sandbox-su", "tenant", "SU", roles=("SU",))
    user = CurrentUser("sandbox-user", "tenant", "USER", roles=("USER",))
    rule = {"type": "domain", "address": "API.Example.Org.", "port": 443}
    request = {"expected_version": 0, "rules": [rule]}

    grants = {"ops.configuration:read", "ops.configuration:update"}
    with (
        TestClient(app) as client,
        patch("permissions.operations.has_permission", side_effect=lambda roles, permission: permission in grants),
        patch("ops.api.system_configurations.read_sandbox_allowlist", return_value=pending) as read,
        patch("ops.api.system_configurations.save_sandbox_allowlist", return_value=pending) as save,
    ):
        app.dependency_overrides[authenticate] = lambda: user
        assert client.get(PATH).status_code == 403
        assert client.put(PATH, json=request).status_code == 403
        read.assert_not_called()
        save.assert_not_called()

        app.dependency_overrides[authenticate] = lambda: su
        grants.remove("ops.configuration:read")
        assert client.get(PATH).status_code == 403
        read.assert_not_called()
        save.assert_not_called()
        grants.add("ops.configuration:read")
        grants.remove("ops.configuration:update")
        assert client.get(PATH).json() == pending
        assert client.put(PATH, json=request).status_code == 403
        read.assert_called_once_with()
        save.assert_not_called()
        grants.add("ops.configuration:update")
        assert client.put(PATH, json=request).json() == pending
        args, kwargs = save.call_args
        assert kwargs["actor"] == "sandbox-su"
        assert (args[0].expected_version, args[0].rules[0].address, args[0].rules[0].port) == (0, "api.example.org", 443)

        assert client.put(PATH, json={**request, "rules": [rule, rule]}).status_code == 422
        assert save.call_count == 1
        save.side_effect = SandboxAllowlistConflict("internal-conflict-marker")
        conflict = client.put(PATH, json=request)
        assert conflict.status_code == 409
        assert conflict.json()["detail"]["code"] == "ALLOWLIST_VERSION_CONFLICT"
        assert "internal-conflict-marker" not in conflict.text
