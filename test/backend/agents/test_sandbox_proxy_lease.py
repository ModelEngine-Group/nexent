# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit coverage for sandbox proxy ownership and lease boundaries."""

import asyncio
import ipaddress
import logging
from unittest.mock import ANY, AsyncMock, Mock, call

import pytest

from contracts.system.configuration import SandboxAllowlist, SandboxAllowlistRule
from runtime.sandbox_proxy import ProxySource, SandboxProxyGate
from runtime.sandbox_proxy_http import HttpRelay
from runtime.sandbox_proxy_process import CompiledPolicy, SandboxProxyRuntime, render_squid_policy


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
    relay = HttpRelay(source, destination, lambda: starting_generation == gate._generation)
    with pytest.raises(ConnectionAbortedError):
        await relay._copy(source, destination, b"")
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
@pytest.mark.parametrize("failure", ["rollback", "expired", "unavailable"])
async def test_superseded_receipt_never_renews_without_a_timely_new_version(gate, mocker, failure):
    from infrastructure.system_configuration.sandbox_proxy_status import PolicySuperseded

    clock = mocker.patch("runtime.sandbox_proxy.monotonic", return_value=0.0)
    old = SandboxAllowlist(version=4)
    assert await gate.reconcile(AsyncMock(return_value=old), AsyncMock()) == 4
    clock.return_value = 4.0
    ack = AsyncMock(side_effect=PolicySuperseded(6))

    async def read():
        if not ack.await_count:
            return old
        if failure == "unavailable":
            raise OSError()
        if failure == "expired":
            clock.return_value = 5.0
        return SandboxAllowlist(version=5 if failure == "rollback" else 6)

    apply = AsyncMock()
    assert await gate.reconcile(read, apply, acknowledge=ack) is None
    assert gate.applied_version is None
    ack.assert_awaited_once_with(4, 5.0)
    apply.assert_not_awaited()
    assert await gate.reconcile(AsyncMock(return_value=old), apply) is None


@pytest.mark.asyncio
async def test_renewal_cadence_accounts_for_slow_refresh(mocker):
    from runtime import sandbox_proxy_lifecycle as lifecycle

    controller = Mock(refresh=AsyncMock())
    mocker.patch.object(lifecycle, "monotonic", side_effect=[0.0, 1.75, 2.0, 5.0])
    sleep = mocker.patch.object(lifecycle.asyncio, "sleep", side_effect=[None, asyncio.CancelledError()])
    proxy = lifecycle.RuntimeSandboxProxy(controller, AsyncMock())
    with pytest.raises(asyncio.CancelledError):
        await proxy._task
    assert [c.args[0] for c in sleep.await_args_list] == [0.25, 0]


@pytest.mark.asyncio
async def test_isolated_proxy_io_keeps_attachment_checks_out_of_renewal(mocker):
    from runtime.sandbox_proxy_lifecycle import RuntimeSandboxProxy

    gate = Mock(wait_ready=AsyncMock(return_value=1), bind=AsyncMock())
    controller = Mock(gate=gate, refresh=AsyncMock(), close=AsyncMock())
    policy, source = AsyncMock(), AsyncMock()
    proxy = RuntimeSandboxProxy(controller, policy, source)
    verify = Mock()
    pending = []
    mocker.patch.object(proxy, "_wait", side_effect=pending.append)
    try:
        proxy.attach("uid", "10.10.1.2", "10.10.1.3", verify=verify)
        await pending.pop()
        await gate.bind.await_args.kwargs["verify"]()
        source.assert_awaited_once_with(verify)
        policy.assert_not_awaited()
        await asyncio.sleep(0)
        assert controller.refresh.await_args.args == (policy,)
    finally:
        await proxy.close()


@pytest.mark.parametrize("actual, advanced", [(3, True), (1, False)])
def test_only_locked_newer_version_can_signal_conflict(mocker, actual, advanced):
    from infrastructure.system_configuration import sandbox_proxy_status as status

    db = mocker.patch.object(status, "configuration_database")
    session = db.session.return_value.__enter__.return_value
    repo = mocker.patch.object(status, "SystemConfigurationRepository").return_value
    repo.load_sandbox_allowlist.return_value.version = actual
    with pytest.raises(ValueError) as error:
        status.acknowledge_proxy_policy("runtime", 2, deadline=status.monotonic() + 5, complete=True)
    assert isinstance(error.value, status.PolicySuperseded) is advanced
    repo.lock_configuration.assert_called_once_with(session)
    assert all("INSERT" not in str(c.args[0]) for c in session.execute.call_args_list)


@pytest.mark.parametrize("complete", [True, False])
def test_db_receipt_uses_remaining_time_after_db_clock_sample(mocker, complete):
    from datetime import datetime, timezone, timedelta
    from infrastructure.system_configuration import sandbox_proxy_status as status

    db = mocker.patch.object(status, "configuration_database")
    session = db.session.return_value.__enter__.return_value
    anchor = datetime.now(timezone.utc)
    session.scalar.return_value = anchor
    session.execute.return_value.rowcount = 1
    repo = mocker.patch.object(status, "SystemConfigurationRepository").return_value
    repo.load_sandbox_allowlist.return_value.version = 7
    mocker.patch.object(status, "monotonic", side_effect=[10, 11, 11.3, 11.5, 11.8])
    status.acknowledge_proxy_policy("runtime", 7, deadline=12, complete=complete)
    params = session.execute.call_args.args[1]
    assert params["until"] == anchor + timedelta(seconds=1)
    assert params["complete"] is complete and params["lease"] == 12


@pytest.mark.parametrize("clock", [[12], [1, 12], [1, 2, 12], [1, 2, 3, 12], [1, 2, 3, 4, 12]])
def test_expired_ack_raises_before_transaction_can_commit(mocker, clock):
    from infrastructure.system_configuration import sandbox_proxy_status as status

    db = mocker.patch.object(status, "configuration_database")
    repo = mocker.patch.object(status, "SystemConfigurationRepository").return_value
    repo.load_sandbox_allowlist.return_value.version = 7
    mocker.patch.object(status, "monotonic", side_effect=clock)
    with pytest.raises(TimeoutError):
        status.acknowledge_proxy_policy("runtime", 7, deadline=12, complete=True)
    if len(clock) == 1:
        db.session.assert_not_called()
    else:
        assert db.session.return_value.__exit__.call_args.args[0] is TimeoutError


@pytest.mark.asyncio
async def test_receipt_budget_starts_before_authority_io(gate, mocker):
    clock = mocker.patch("runtime.sandbox_proxy.monotonic", return_value=20.0)

    async def read():
        clock.return_value = 24.0
        return SandboxAllowlist(version=7)

    ack = AsyncMock()
    assert await gate.reconcile(read, AsyncMock(), acknowledge=ack) == 7
    ack.assert_awaited_once_with(7, 25.0)


@pytest.mark.asyncio
async def test_rejected_proxy_acknowledgment_prevents_forwarding(gate):
    desired = SandboxAllowlist(version=4)
    authority = AsyncMock(return_value=desired)
    acknowledge = AsyncMock(side_effect=ValueError("policy changed"))
    assert await gate.reconcile(authority, AsyncMock(), acknowledge=acknowledge) is None
    assert gate.applied_version is None
    acknowledge.assert_awaited_once_with(4, ANY)


@pytest.mark.asyncio
async def test_runtime_reads_policy_through_managed_io_and_stops_on_authority_loss(gate):
    proxy = Mock()
    files = CompiledPolicy("config", "hosts", {})
    proxy.compile = AsyncMock(return_value=files)
    proxy.apply = AsyncMock()
    proxy.stop = AsyncMock()
    manager = SandboxProxyRuntime(gate, proxy)
    runner = AsyncMock(side_effect=[SandboxAllowlist(version=2), OSError()])
    assert await manager.refresh(runner) == 2
    runner.assert_awaited_once_with(manager.read_policy)
    proxy.apply.assert_awaited_once_with(files)
    assert await manager.refresh(runner) is None
    proxy.stop.assert_awaited_once()
    assert gate.applied_version is None


@pytest.mark.asyncio
async def test_dns_pin_change_rotates_the_proxy_without_a_different_allowlist_version(gate):
    proxy = Mock()
    first = CompiledPolicy("squid config", "192.168.44.10 shop.test.example", {})
    second = CompiledPolicy("squid config", "192.168.44.11 shop.test.example", {})
    proxy.compile = AsyncMock(side_effect=[first, first, second])
    proxy.apply = AsyncMock()
    proxy.has_policy.side_effect = [True, False]
    manager = SandboxProxyRuntime(gate, proxy)
    runner = AsyncMock(return_value=SandboxAllowlist(version=6))
    assert [await manager.refresh(runner) for _ in range(3)] == [6, 6, 6]
    assert proxy.apply.await_args_list == [call(first), call(second)]


@pytest.mark.asyncio
async def test_squid_configuration_pins_exact_dns_authority_and_port(tmp_path, mocker):
    desired = SandboxAllowlist(rules=[SandboxAllowlistRule(type="domain", address="shop.test.example", port=8443)])
    compiled = await render_squid_policy(
        desired, resolved={"shop.test.example": frozenset(["192.168.44.10"])},
        port=39001, hosts_path=tmp_path / "hosts", platform_networks=(ipaddress.ip_network("10.0.0.0/8"),),
    )
    config, hosts = compiled.config, compiled.hosts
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
    desired = SandboxAllowlist(rules=[SandboxAllowlistRule(type="domain", address="shop.test.example", port=8443)])
    with pytest.raises(ValueError, match="ineligible address"):
        await render_squid_policy(
            desired, resolved={"shop.test.example": frozenset(["192.168.44.10", "10.0.0.1"])},
            port=39001, hosts_path=tmp_path / "hosts", platform_networks=(ipaddress.ip_network("10.0.0.0/8"),),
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


@pytest.mark.asyncio
async def test_tunnel_handshake_is_logged_before_close_without_tunnel_data(gate, caplog):
    caplog.set_level(logging.INFO)
    source = ProxySource("verified-pod", "10.100.0.2", "10.100.0.3")
    audit = gate.audit.register(41235, source, 6)
    audit.set_target(b"CONNECT", "2001:db8::1", 443)
    client = asyncio.StreamReader()
    writer = Mock()
    writer.drain = AsyncMock()
    relay = HttpRelay(client, writer, lambda: True)
    for part in (b"CON", b"NECT [2001:db8::1]:443 HTTP/1.0\r", b"\nCookie: private\r\n\r\n"):
        client.feed_data(part)
    target, request = await relay.request()
    assert target.host == "2001:db8::1"
    assert "event=tunnel_open" not in caplog.text
    upstream = Mock()
    upstream.drain = AsyncMock()
    reader = asyncio.StreamReader()
    reader.feed_data(b"HTTP/1.1 2")
    task = asyncio.create_task(relay.exchange(request, reader, upstream, audit, Mock()))
    await asyncio.sleep(0)
    assert "event=tunnel_open" not in caplog.text
    reader.feed_data(b"00 Connection established\r\n\r\nprivate")
    reader.feed_eof()
    client.feed_eof()
    await asyncio.wait_for(task, timeout=1)
    writer.write.assert_any_call(b"private")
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
    assert current.target == "method=- host=- port=-"  # Late access records never set the active target.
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
