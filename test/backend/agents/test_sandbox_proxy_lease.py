# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit coverage for sandbox proxy ownership and lease boundaries."""

import asyncio
import ipaddress
import logging
from unittest.mock import AsyncMock, Mock, call

import pytest
from contracts.configuration import SandboxAllowlist, SandboxAllowlistRule
from runtime.sandbox_proxy import ProxySource, SandboxProxyGate
from runtime.sandbox_proxy_process import SandboxProxyRuntime, render_squid_policy


@pytest.fixture
async def gate():
    proxy = SandboxProxyGate(proxy_port=34567, lease_seconds=5)
    yield proxy
    await proxy.close()


@pytest.mark.asyncio
async def test_revision_withdraws_old_connections_before_installing(gate):
    first = SandboxAllowlist(version=1, rules=[SandboxAllowlistRule(type="domain", address="test.example", port=443)])
    second = SandboxAllowlist(version=2)
    read = AsyncMock(side_effect=[first, first, second])
    applied = AsyncMock()
    assert await gate.reconcile(read, applied) == 1
    assert await gate.reconcile(read, applied) == 1
    applied.assert_awaited_once_with(first)

    async def observe_revocation(_):
        assert gate.applied_version is None

    applied.side_effect = observe_revocation
    assert await gate.reconcile(read, applied) == 2
    assert gate.applied_version == 2


@pytest.mark.asyncio
async def test_delayed_authority_response_cannot_extend_lease(gate, mocker):
    time = mocker.patch("runtime.sandbox_proxy.monotonic", return_value=1.0)

    async def delayed_read():
        time.return_value = 6.0
        return SandboxAllowlist(version=2)

    apply = AsyncMock()
    assert await gate.reconcile(delayed_read, apply) is None
    apply.assert_not_awaited()
    assert gate.applied_version is None


@pytest.mark.asyncio
async def test_disconnected_authority_and_stale_recovery_stay_closed(gate):
    latest = SandboxAllowlist(version=8)
    reader = AsyncMock(side_effect=[latest, OSError(), SandboxAllowlist(version=7), latest])
    applied = AsyncMock()
    assert await gate.reconcile(reader, applied) == 8
    assert await gate.reconcile(reader, applied) is None
    assert gate.applied_version is None
    assert await gate.reconcile(reader, applied) is None
    assert gate.applied_version is None
    assert await gate.reconcile(reader, applied) == 8
    assert applied.await_args_list == [call(latest), call(latest)]


@pytest.mark.asyncio
async def test_old_connection_cannot_write_after_reapply(gate):
    version = SandboxAllowlist(version=1)
    authority = AsyncMock(return_value=version)
    applied = AsyncMock()
    assert await gate.reconcile(authority, applied) == 1
    starting_generation = gate._generation
    gate.revoke()
    assert await gate.reconcile(authority, applied) == 1
    source = AsyncMock()
    source.read.return_value = b"data received before revocation"
    destination = Mock()
    await gate._copy(starting_generation, source, destination)
    destination.write.assert_not_called()


@pytest.mark.asyncio
async def test_cancelled_refresh_and_failed_apply_close_gate(gate):
    desired = SandboxAllowlist(version=1)
    applied = AsyncMock(side_effect=[OSError(), asyncio.CancelledError(), None])
    authority = AsyncMock(return_value=desired)
    assert await gate.reconcile(authority, applied) is None
    assert gate.applied_version is None
    with pytest.raises(asyncio.CancelledError):
        await gate.reconcile(authority, applied)
    assert gate.applied_version is None
    assert await gate.reconcile(authority, applied) == 1


@pytest.mark.asyncio
async def test_proxy_exit_reinstalls_the_same_policy_before_renewing(gate):
    latest = SandboxAllowlist(version=12)
    authority = AsyncMock(return_value=latest)
    apply = AsyncMock()
    assert await gate.reconcile(authority, apply) == 12
    assert await gate.reconcile(authority, apply, is_proxy_current=lambda: False) == 12
    assert apply.await_args_list == [call(latest), call(latest)]


@pytest.mark.asyncio
async def test_rejected_proxy_acknowledgment_prevents_forwarding(gate):
    desired = SandboxAllowlist(version=4)
    authority = AsyncMock(return_value=desired)
    acknowledge = AsyncMock(side_effect=ValueError("policy changed"))
    assert await gate.reconcile(authority, AsyncMock(), acknowledge=acknowledge) is None
    assert gate.applied_version is None
    acknowledge.assert_awaited_once_with(4)


@pytest.mark.asyncio
async def test_runtime_reads_policy_through_managed_io_and_stops_on_authority_loss(gate):
    proxy = Mock()
    proxy.compile = AsyncMock(return_value=("config", "hosts"))
    proxy.apply = AsyncMock()
    proxy.stop = AsyncMock()
    manager = SandboxProxyRuntime(gate, proxy)
    runner = AsyncMock(side_effect=[SandboxAllowlist(version=2), OSError()])
    assert await manager.refresh(runner) == 2
    runner.assert_awaited_once_with(manager.read_policy)
    proxy.apply.assert_awaited_once_with(("config", "hosts"))
    assert await manager.refresh(runner) is None
    proxy.stop.assert_awaited_once()
    assert gate.applied_version is None


@pytest.mark.asyncio
async def test_dns_pin_change_rotates_the_proxy_without_a_different_allowlist_version(gate):
    proxy = Mock()
    first = ("squid config", "192.168.44.10 shop.test.example")
    second = ("squid config", "192.168.44.11 shop.test.example")
    proxy.compile = AsyncMock(side_effect=[first, first, second])
    proxy.apply = AsyncMock()
    proxy.has_policy.side_effect = [True, False]
    manager = SandboxProxyRuntime(gate, proxy)
    runner = AsyncMock(return_value=SandboxAllowlist(version=6))
    assert [await manager.refresh(runner) for _ in range(3)] == [6, 6, 6]
    assert proxy.apply.await_args_list == [call(first), call(second)]


@pytest.mark.asyncio
async def test_squid_configuration_pins_exact_dns_authority_and_port(tmp_path, mocker):
    resolver = AsyncMock(return_value=[(0, 0, 0, "", ("192.168.44.10", 8443))])
    mocker.patch.object(asyncio.get_running_loop(), "getaddrinfo", new=resolver)
    desired = SandboxAllowlist(rules=[SandboxAllowlistRule(type="domain", address="shop.test.example", port=8443)])
    config, hosts = await render_squid_policy(
        desired, port=39001, hosts_path=tmp_path / "hosts", platform_networks=(ipaddress.ip_network("10.0.0.0/8"),),
    )
    assert resolver.await_args.args == ("shop.test.example.", 8443)
    assert hosts == "192.168.44.10 shop.test.example\n"
    assert "http_port 127.0.0.1:39001" in config
    assert "max_filedescriptors 1024" in config
    assert "logformat nexent %>p %rm %>rd %>rP %Ss %>Hs %tr %err_code" in config.splitlines()
    assert "access_log stdio:/dev/stdout nexent" in config.splitlines()
    assert "access_log none" not in config
    assert "acl rule_0_port port 8443" in config
    assert "acl rule_0_host dstdomain -n shop.test.example" in config
    assert "acl rule_0_ip dst 192.168.44.10" in config
    assert config.splitlines()[-1] == "http_access deny all"


@pytest.mark.asyncio
async def test_policy_rejects_a_dns_result_that_includes_platform_address(tmp_path, mocker):
    resolver = AsyncMock(return_value=[(0, 0, 0, "", ("192.168.44.10", 8443)), (0, 0, 0, "", ("10.0.0.1", 8443))])
    mocker.patch.object(asyncio.get_running_loop(), "getaddrinfo", new=resolver)
    desired = SandboxAllowlist(rules=[SandboxAllowlistRule(type="domain", address="shop.test.example", port=8443)])
    with pytest.raises(ValueError, match="ineligible address"):
        await render_squid_policy(
            desired, port=39001, hosts_path=tmp_path / "hosts", platform_networks=(ipaddress.ip_network("10.0.0.0/8"),),
        )


@pytest.mark.asyncio
async def test_unregistered_or_wrong_source_is_aborted(gate, mocker):
    attachment = ProxySource("owned-container", "10.100.0.2", "10.100.0.3")
    connection = Mock()
    connection.get_extra_info.return_value = ("10.100.0.4", 12345)
    gate._accept(attachment, Mock(), connection)
    connection.transport.abort.assert_called_once_with()
    assert not gate._connections

    listener = Mock()
    listener.sockets = [Mock()]
    listener.sockets[0].getsockname.return_value = (attachment.runtime_ip, 39000)
    listener.start_serving = AsyncMock()
    listener.wait_closed = AsyncMock()
    mocker.patch("runtime.sandbox_proxy.asyncio.start_server", new=AsyncMock(return_value=listener))
    assert await gate.bind(attachment, 39000) == 39000
    assert await gate.reconcile(AsyncMock(return_value=SandboxAllowlist()), AsyncMock()) == 0
    connection.reset_mock()
    gate._accept(attachment, Mock(), connection)
    connection.transport.abort.assert_called_once_with()
    assert not gate._connections


@pytest.mark.parametrize("runtime_ip", ["0.0.0.0", "127.0.0.1", "10.100.0.2", "::1"])
def test_source_registration_requires_distinct_specific_addresses(runtime_ip):
    with pytest.raises(ValueError, match="distinct sandbox and Runtime"):
        ProxySource("owned-container", "10.100.0.2", runtime_ip)


@pytest.mark.parametrize(("outcome", "status", "decision"), [
    ("TCP_MISS", 200, "allow"), ("TCP_MISS", 403, "allow"), ("TCP_DENIED", 403, "deny"),
    ("TCP_TUNNEL", 200, "allow"), ("NONE_NONE", 0, "error"),
])
def test_access_outcome_is_not_inferred_from_status_alone(gate, caplog, outcome, status, decision):
    caplog.set_level(logging.INFO)
    source = ProxySource("owned-container", "10.100.0.2", "10.100.0.3")
    gate.audit.register(41235, source, 6)
    gate.audit.record(f"41235 GET site.example 8080 {outcome} {status} 19 -".encode())
    assert f"decision={decision}" in caplog.text
    assert "method=GET host=site.example port=8080" in caplog.text
    assert f"status={status} elapsed_ms=19" in caplog.text
    assert "sandbox=owned-container" in caplog.text
    assert "version=6" in caplog.text


def test_untrusted_access_fields_are_never_logged_verbatim(gate, caplog):
    caplog.set_level(logging.INFO)
    source = ProxySource("owned-container", "10.100.0.2", "10.100.0.3")
    gate.audit.register(41235, source, 6)
    for host in ("a.test/private", "user:private@a.test", "a.test?private", "a.test%0Aprivate", "x" * 254):
        gate.audit.record(f"41235 GET {host} 80 TCP_DENIED 403 1 ERR_ACCESS_DENIED".encode())
    gate.audit.record(b"41235 private a.test 80 TCP_DENIED 403 1 ERR_ACCESS_DENIED")
    gate.audit.record(b"41235 GET a.test 80 private 401 1 -")
    gate.audit.record(b"41235 GET a.test 80 TCP_MISS 200 2 private")
    gate.audit.record(b"\xff private")
    assert "private" not in caplog.text
    assert "x" * 254 not in caplog.text
    assert "decision=deny" in caplog.text


@pytest.mark.asyncio
async def test_invalid_peer_is_never_attributed_as_owner(gate, caplog):
    caplog.set_level(logging.INFO)
    source = ProxySource("owned-container", "10.100.0.2", "10.100.0.3")
    writer = Mock()
    writer.get_extra_info.return_value = ("10.100.0.4", 12345)
    gate._accept(source, Mock(), writer)
    assert "reason=source_mismatch" in caplog.text
    assert "sandbox=owned-container" not in caplog.text
    writer.transport.abort.assert_called_once()


def test_tunnel_handshake_is_logged_before_close_without_tunnel_data(gate, caplog):
    caplog.set_level(logging.INFO)
    source = ProxySource("verified-pod", "10.100.0.2", "10.100.0.3")
    audit = gate.audit.register(41235, source, 6)
    for part in (b"CON", b"NECT [2001:db8::1]:443 HTTP/1.1\r", b"\nCookie: private\r\n\r\n"):
        audit.observe(part, response=False)
    assert "event=tunnel_open" not in caplog.text
    for part in (b"HTTP/1.1 2", b"00 Connection established\r\n\r\nprivate", b"HTTP/1.1 200 OK\r\n"):
        audit.observe(part, response=True)
    assert caplog.text.count("event=tunnel_open") == 1
    assert "method=CONNECT host=2001:db8::1 port=443 status=200" in caplog.text
    assert "private" not in caplog.text
    audit.revoked = True
    caplog.clear()
    gate.audit.record(b"41235 CONNECT [2001:db8::1] 443 TCP_TUNNEL 200 1000 -")
    assert "decision=allow" not in caplog.text


def test_retiring_old_socket_does_not_discard_a_new_owner_on_the_same_port(gate, caplog):
    caplog.set_level(logging.INFO)
    old = gate.audit.register(41235, ProxySource("old", "10.100.0.2", "10.100.0.3"), 6)
    current = gate.audit.register(41235, ProxySource("current", "10.100.0.4", "10.100.0.5"), 7)
    gate.audit.release(41235, old)
    caplog.clear()
    gate.audit.record(b"41235 GET shop.example 80 TCP_MISS 503 30 ERR_CONNECT_FAIL")
    assert "decision=error" in caplog.text
    assert "sandbox=current" in caplog.text and "sandbox=old" not in caplog.text
    gate.audit.record(b"41235 POST api.example 8080 TCP_MISS 201 2 -")
    assert current.target == "target_scope=last_completed method=POST host=api.example port=8080"
    assert caplog.text.count("event=access") == 2
    gate.audit.release(41235, current)
    gate.audit.record(b"41235 GET ignored.example 80 TCP_MISS 200 2 -")
    assert "ignored.example" not in caplog.text


@pytest.mark.asyncio
async def test_authority_recovery_records_once_and_never_logs_error_message(gate, caplog):
    caplog.set_level(logging.INFO)
    policy = SandboxAllowlist(version=8)
    read = AsyncMock(side_effect=[policy, policy, OSError("private"), policy])
    for expected in (8, 8, None, 8):
        assert await gate.reconcile(read, AsyncMock()) == expected
    assert caplog.text.count("state=active") == 2
    assert caplog.text.count("state=closed reason=authority_failed") == 1
    assert "private" not in caplog.text
