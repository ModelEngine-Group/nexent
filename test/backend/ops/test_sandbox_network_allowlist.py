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
    ("ip", "10.20.30.40", True), ("ip", "fe80::1%eth0", 443),
    ("ip", "::ffff:127.0.0.1", 443), ("ip", "::ffff:169.254.169.254", 80),
])
def test_invalid_or_protected_targets_are_rejected(kind, address, port):
    with pytest.raises(ValidationError):
        SandboxAllowlistRule(type=kind, address=address, port=port)


def test_mapped_address_cannot_duplicate_the_same_ipv4_target():
    mapped = SandboxAllowlistRule(type="ip", address="::ffff:192.0.2.1", port=443)
    assert mapped.address == "192.0.2.1"
    with pytest.raises(ValidationError, match="Duplicate"):
        SandboxAllowlistUpdate(expected_version=0, rules=[
            mapped, SandboxAllowlistRule(type="ip", address="192.0.2.1", port=443),
        ])


def test_duplicate_pair_is_rejected_even_with_different_remark():
    with pytest.raises(ValidationError, match="Duplicate"):
        SandboxAllowlist(rules=[
            SandboxAllowlistRule(type="domain", address="API.EXAMPLE.ORG.", port=443),
            SandboxAllowlistRule(type="domain", address="api.example.org", port=443, remark="duplicate"),
        ])


@pytest.mark.parametrize("notification", ["published", "degraded"])
def test_save_checks_expected_version_and_does_not_claim_effective_policy(mocker, notification):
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

    unchanged = service.save_sandbox_allowlist(SandboxAllowlistUpdate(expected_version=4, rules=[]), actor="admin")
    assert unchanged["desired_version"] == 4 and unchanged["rules"] == []
    save.assert_not_called()
    publish.assert_not_called()

    if notification == "degraded":
        publish.side_effect = ConnectionError("notification unavailable")
    result = service.save_sandbox_allowlist(SandboxAllowlistUpdate(expected_version=4, rules=[rule]), actor="admin")
    assert result["desired_version"] == 5 and result["status"] == "pending" and result["applied_version"] is None
    assert result["notification"] == notification
    save.assert_called_once_with(session, row, {"version": 5, "rules": [rule.model_dump()]}, "admin")
    publish.assert_called_once_with([service.SANDBOX_NETWORK_ALLOWLIST_KEY])


@pytest.mark.parametrize("mode,receipt,status", [
    ("restricted", 7, "applied"), ("restricted", None, "pending"), ("disabled", None, "inactive"),
])
def test_read_status_requires_a_current_receipt_in_restricted_mode(mocker, mode, receipt, status):
    session = mocker.Mock()
    mocker.patch.object(service.configuration_database, "session", return_value=nullcontext(session))
    mocker.patch.object(service.repository, "load_sandbox_allowlist", return_value=SandboxAllowlist(version=7))
    mocker.patch.object(service, "NEXENT_SANDBOX_NETWORK_MODE", mode)
    read_receipt = mocker.patch.object(service, "effective_proxy_policy", return_value=receipt)
    assert service.read_sandbox_allowlist() == {
        "network_mode": mode, "rules": [], "desired_version": 7, "applied_version": receipt, "status": status,
    }
    if mode == "restricted":
        read_receipt.assert_called_once_with(session, 7)
    else:
        read_receipt.assert_not_called()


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
