# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Sandbox allowlist input and optimistic update validation."""

from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from contracts.configuration import (
    SandboxAllowlist,
    SandboxAllowlistRule,
    SandboxAllowlistUpdate,
)
from infrastructure.system_configuration.sandbox_proxy_status import effective_proxy_policy
from ops.services import system_configuration as service
from pydantic import ValidationError


def test_rules_are_canonical_and_pairs_remain_distinct():
    result = SandboxAllowlist(rules=[
        SandboxAllowlistRule(type="domain", address="API.Example.Org.", port=443),
        SandboxAllowlistRule(type="domain", address="api.example.org", port=8443),
        SandboxAllowlistRule(type="ip", address="2001:0db8:0::3", port=443),
    ])
    assert [(rule.address, rule.port) for rule in result.rules] == [
        ("api.example.org", 443), ("api.example.org", 8443), ("2001:db8::3", 443),
    ]


@pytest.mark.parametrize("kind,address,port", [
    ("domain", "*.example.org", 443), ("domain", "https://example.org", 443),
    ("domain", "example.org:443", 443), ("domain", "service.svc.cluster.local", 443),
    ("domain", "not-a-domain", 443), ("ip", "127.0.0.1", 443), ("ip", "169.254.169.254", 80),
    ("ip", "10.20.30.40/24", 80), ("ip", "10.20.30.40", "443"), ("ip", "10.20.30.40", 65536),
    ("ip", "10.20.30.40", True),
])
def test_invalid_or_protected_targets_are_rejected(kind, address, port):
    with pytest.raises(ValidationError):
        SandboxAllowlistRule(type=kind, address=address, port=port)


def test_duplicate_pair_is_rejected_even_with_different_remark():
    with pytest.raises(ValidationError, match="Duplicate"):
        SandboxAllowlist(rules=[
            SandboxAllowlistRule(type="domain", address="API.EXAMPLE.ORG.", port=443),
            SandboxAllowlistRule(type="domain", address="api.example.org", port=443, remark="duplicate"),
        ])


def test_save_checks_expected_version_and_does_not_claim_effective_policy(mocker):
    session = mocker.Mock()
    row = SimpleNamespace(configuration_value={"version": 4, "rules": []})
    mocker.patch.object(service.configuration_database, "session", return_value=nullcontext(session))
    mocker.patch.object(service.repository, "lock_configuration")
    mocker.patch.object(service.repository, "sandbox_allowlist_row", return_value=row)
    save = mocker.patch.object(service.repository, "write_sandbox_allowlist")
    publish = mocker.patch.object(service, "publish_configuration_change")
    mocker.patch.object(service, "NEXENT_SANDBOX_NETWORK_MODE", "restricted")
    rule = SandboxAllowlistRule(type="ip", address="10.20.30.40", port=8080)
    with pytest.raises(service.SandboxAllowlistConflict):
        service.save_sandbox_allowlist(SandboxAllowlistUpdate(expected_version=3, rules=[rule]), actor="admin")
    save.assert_not_called()
    publish.assert_not_called()

    result = service.save_sandbox_allowlist(SandboxAllowlistUpdate(expected_version=4, rules=[rule]), actor="admin")
    assert result["desired_version"] == 5 and result["status"] == "pending" and result["applied_version"] is None
    assert save.call_args.args[2]["version"] == 5
    publish.assert_called_once()


@pytest.mark.parametrize('versions,applied', [
    ([], None), ([7], 7), ([6], None), ([7, 6], None), ([6, 7], None), ([None, 7], None), ([None], None),
])
def test_only_unexpired_agreement_certifies_an_applied_version(versions, applied, mocker):
    session = mocker.Mock()
    session.scalars.return_value.all.return_value = versions
    assert effective_proxy_policy(session, 7) == applied
    sql = str(session.scalars.call_args.args[0])
    assert "delete_flag = 'N'" in sql and "expires_at > clock_timestamp()" in sql
    assert "CASE WHEN confirmed_until > clock_timestamp() THEN policy_version END" in sql
