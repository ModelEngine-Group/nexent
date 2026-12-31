# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Exercise DNS expiry at the Runtime-to-Squid boundary."""

import asyncio
import ipaddress
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import dns.asyncresolver
import dns.message
import dns.resolver
import dns.rrset
import pytest

from contracts.system.configuration import SandboxAllowlist, SandboxAllowlistRule
from runtime.sandbox_proxy import ProxySource, SandboxProxyGate
from runtime.sandbox_proxy_dns import resolve
from runtime.sandbox_proxy_process import SandboxProxyRuntime, SquidPolicyProcess

HOST = "data.example"
A, B = "192.168.44.10", "192.168.44.11"
SOURCE = ProxySource("owned", "10.100.0.2", "10.100.0.3")
REQUEST = b"GET http://data.example/ HTTP/1.1\r\nHost: data.example\r\n\r\n"
OK = b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n"


def policy(version=1, host=HOST):
    return SandboxAllowlist(version=version, rules=[
        SandboxAllowlistRule(type="domain", address=host, port=80),
        SandboxAllowlistRule(type="ip", address=A, port=80),
    ])


def answer(host, family, ttl, addresses):
    query = dns.message.make_query(host, family)
    reply = dns.message.make_response(query)
    if addresses:
        reply.answer.append(dns.rrset.from_text(host, ttl, "IN", family, *addresses))
    question = query.question[0]
    wire = dns.message.from_wire(reply.to_wire())
    return dns.resolver.Answer(question.name, question.rdtype, question.rdclass, wire)


async def until(predicate):
    async with asyncio.timeout(1):
        while not predicate():
            await asyncio.sleep(0)


class Harness:
    now = 100.0
    ttl = 1
    addresses = (A,)

    def __init__(self, mocker):
        self.gate = SandboxProxyGate(proxy_port=39001, lease_seconds=12)
        self.proxy = SquidPolicyProcess(
            executable=Path.cwd() / "squid", uid=1, gid=1, port=39001,
            platform_networks=(ipaddress.ip_network("10.0.0.0/8"),),
        )
        self.proxy.apply = AsyncMock()
        self.proxy.has_policy = lambda files: self.proxy.apply.await_args.args[0] == files
        self.runtime = SandboxProxyRuntime(self.gate, self.proxy)
        self.policy = policy()
        self.runtime.read_policy = lambda: self.policy
        self.lookup = AsyncMock(side_effect=self.resolve)
        mocker.patch.object(dns.asyncresolver.Resolver, "resolve", self.lookup)
        mocker.patch("runtime.sandbox_proxy_dns.monotonic", lambda: self.now)
        self.hosts = {}
        mocker.patch("runtime.sandbox_proxy_dns.read_sources",
                     lambda: (self.hosts, dns.asyncresolver.Resolver(configure=False)))
        self.gate._sources[SOURCE] = Mock(wait_closed=AsyncMock())
        self.writes = []
        self.readers = []
        self.before_connect = Mock()
        mocker.patch("runtime.sandbox_proxy.asyncio.open_connection", self.connect)

    async def resolve(self, host, family, **kwargs):
        assert kwargs["search"] is False and host == HOST + "."
        return answer(host, family, self.ttl, self.addresses if family == "A" else ())

    async def io(self, function):
        return function()

    async def refresh(self):
        return await self.runtime.refresh(self.io)

    async def connect(self, *_):
        self.before_connect()
        reader = asyncio.StreamReader()
        self.readers.append(reader)
        writer = Mock(drain=AsyncMock())
        writer.get_extra_info.return_value = ("127.0.0.1", 30000 + len(self.readers))
        writer.write.side_effect = lambda data: self.writes.append((self.proxy.apply.await_args.args[0].hosts, data))
        return reader, writer

    def request(self, payload=REQUEST):
        reader = asyncio.StreamReader()
        writer = Mock(drain=AsyncMock())
        writer.get_extra_info.return_value = (SOURCE.sandbox_ip, 51000)
        self.gate._accept(SOURCE, reader, writer)
        reader.feed_data(payload)
        return writer


@pytest.fixture
async def env(mocker):
    harness = Harness(mocker)
    yield harness
    await harness.runtime.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("crossing", ["before_request", "loopback", "installation"])
async def test_never_submit_expired_pins(env, crossing):
    def rotate(*_):
        env.now = 101
        env.addresses = (B,)

    if crossing == "installation":
        env.proxy.apply.side_effect = rotate
    assert await env.refresh() == 1
    if crossing == "loopback":
        env.before_connect.side_effect = rotate
    else:
        rotate()
    env.request()
    await until(lambda: env.writes)
    assert env.writes[0][0] == f"{B} {HOST}\n"
    assert len(env.writes) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("ttl", [1, 2, 5])
async def test_positive_ttl_coalesces_and_renews_without_reload_or_lease(env, ttl):
    env.ttl = ttl
    assert await env.refresh() == 1
    deadline = env.gate._deadline
    env.now += ttl - 0.01
    env.request()
    await until(lambda: env.writes)
    assert env.lookup.await_count == 2
    env.now = 100 + ttl
    for _ in range(10):
        env.request()
    await until(lambda: len(env.writes) == 11)
    assert env.lookup.await_count == 4
    assert env.gate._deadline == deadline
    assert env.proxy.apply.await_count == 1


@pytest.mark.asyncio
async def test_zero_ttl_never_shared_with_queue_or_keepalive(env):
    env.ttl = 0
    assert await env.refresh() == 1
    env.request(REQUEST * 2)
    env.request()
    await until(lambda: len(env.writes) == 2)
    assert env.lookup.await_count == 6
    for reader in list(env.readers):
        reader.feed_data(OK)
    await until(lambda: len(env.writes) == 3)
    assert env.lookup.await_count == 8
    assert env.proxy.apply.await_count == 1


@pytest.mark.asyncio
async def test_expiry_during_header_serialization_discards_empty_loopback(env, mocker):
    assert await env.refresh() == 1
    original = env.gate.audit.register

    def expire(*args):
        env.now = 101
        env.addresses = (B,)
        return original(*args)

    mocker.patch.object(env.gate.audit, "register", expire)
    env.request()
    await until(lambda: env.writes)
    assert len(env.readers) == 2
    assert [pins for pins, _ in env.writes] == [f"{B} {HOST}\n"]


@pytest.mark.asyncio
async def test_pipeline_checks_again_without_replaying_post(env):
    assert await env.refresh() == 1
    post = REQUEST.replace(b"GET", b"POST").replace(b"\r\n\r\n", b"\r\nContent-Length: 3\r\n\r\nabc")
    env.request(post + REQUEST)
    await until(lambda: len(env.writes) == 2)
    env.now += 1
    env.addresses = (B,)
    env.readers[0].feed_data(OK)
    await until(lambda: len(env.writes) == 3)
    assert b"POST" in env.writes[0][1] and env.writes[1][1] == b"abc"
    assert b"GET" in env.writes[-1][1] and env.writes[-1][0] == f"{B} {HOST}\n"


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [(), (A, "10.0.0.1"), ("127.0.0.1",), ("169.254.1.1",), "timeout", "servfail"])
async def test_failure_drops_only_affected_stream_and_denies_body_without_replay(env, bad):
    assert await env.refresh() == 1
    old = env.request()
    await until(lambda: env.writes)
    env.now += 1
    if isinstance(bad, tuple):
        env.addresses = bad
    else:
        env.lookup.side_effect = TimeoutError if bad == "timeout" else dns.resolver.NoNameservers
    denied = env.request(REQUEST.replace(b"GET", b"POST").replace(
        b"\r\n\r\n", b"\r\nExpect: 100-continue\r\nContent-Length: 10\r\n\r\n"))
    await until(lambda: denied.write.called)
    assert b"503" in denied.write.call_args.args[0]
    assert b"connection: close" in denied.write.call_args.args[0].lower()
    old.transport.abort.assert_called()
    assert len(env.writes) == 1 and env.gate.applied_version == 1
    env.request(REQUEST.replace(HOST.encode(), A.encode()))
    await until(lambda: len(env.writes) == 2)
    env.lookup.side_effect = env.resolve
    env.addresses = (B,)
    env.request()
    await until(lambda: len(env.writes) == 3)
    assert env.writes[-1][0] == f"{B} {HOST}\n"


@pytest.mark.asyncio
async def test_no_lookup_for_unauthorized_port_or_ip(env):
    assert await env.refresh() == 1
    env.now += 1
    denied = env.request(b"CONNECT data.example:443 HTTP/1.0\r\n\r\n")
    await until(lambda: denied.write.called)
    assert b"403" in denied.write.call_args.args[0]
    env.request(REQUEST.replace(HOST.encode(), A.encode()))
    await until(lambda: env.writes)
    assert env.lookup.await_count == 2


@pytest.mark.asyncio
async def test_static_host_changes_use_managed_source_and_reject_mapped_forbidden(env):
    env.hosts[HOST] = {A}
    assert await env.refresh() == 1
    env.now += 100
    env.request()
    await until(lambda: env.writes)
    env.hosts[HOST] = {B}
    assert await env.refresh() == 1
    assert env.proxy.apply.await_args.args[0].hosts == f"{B} {HOST}\n"
    env.hosts[HOST].add("::ffff:127.0.0.1")
    assert await env.refresh() is None
    env.lookup.assert_not_called()


@pytest.mark.asyncio
async def test_late_lookup_cannot_restore_removed_domain_or_delay_policy(env):
    assert await env.refresh() == 1
    env.now += 1
    release = asyncio.Event()

    async def slow(host, family, **kwargs):
        await release.wait()
        return answer(host, family, 5, (B,) if family == "A" else ())

    env.lookup.side_effect = slow
    pending = asyncio.create_task(env.gate.dns.permit(HOST))
    await until(lambda: env.lookup.await_count == 4)
    assert await env.refresh() == 1
    env.policy = SandboxAllowlist(version=2)
    assert await env.refresh() == 2
    env.lookup.side_effect = env.resolve
    env.policy = policy(3)
    assert await env.refresh() == 3
    release.set()
    assert await pending is None
    assert env.proxy.apply.await_count == 3
    assert env.gate.dns.pins() == {HOST: frozenset([A])}


@pytest.mark.asyncio
async def test_cname_chain_and_slower_sibling_do_not_reset_expiry(env):
    first = asyncio.Event()

    async def chain(host, family, **kwargs):
        if family == "AAAA":
            await first.wait()
            env.now += 0.8
            return answer(host, family, 8, ["2001:db8::1"])
        query = dns.message.make_query(host, family)
        reply = dns.message.make_response(query)
        reply.answer.extend([dns.rrset.from_text(host, 1, "IN", "CNAME", "alias.example."),
                             dns.rrset.from_text("alias.example.", 30, "IN", "A", A)])
        q = query.question[0]
        first.set()
        return dns.resolver.Answer(q.name, q.rdtype, q.rdclass, dns.message.from_wire(reply.to_wire()))

    env.lookup.side_effect = chain
    result = await resolve(dns.asyncresolver.Resolver(configure=False), HOST, 1, env.proxy.validate)
    assert result.expires == 101
    assert result.addresses == frozenset([A, "2001:db8::1"])


@pytest.mark.asyncio
async def test_background_recheck_timeout_preserves_only_unrelated_traffic(env, mocker):
    mocker.patch("runtime.sandbox_proxy_dns.RECHECK_SECONDS", 0.05)
    assert await env.refresh() == 1
    client = env.request()
    control = env.request(REQUEST.replace(HOST.encode(), A.encode()))
    await until(lambda: len(env.writes) == 2)
    env.now += 1
    delay = asyncio.Event()

    async def blocked(*args, **kwargs):
        await delay.wait()

    env.lookup.side_effect = blocked
    pins = env.gate.dns
    pins._due(HOST, pins._domains[HOST])
    await until(lambda: env.lookup.await_count == 4)
    client.transport.abort.assert_not_called()
    await until(lambda: client.transport.abort.called)
    control.transport.abort.assert_not_called()
    assert env.gate.applied_version == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["nxdomain", "timeout", "empty", "mixed"])
async def test_save_isolates_one_bad_domain_and_recovers_same_version(env, mocker, failure):
    ack = mocker.patch("runtime.sandbox_proxy_process.acknowledge_proxy_policy")
    assert await env.refresh() == 1
    control = env.request(REQUEST.replace(HOST.encode(), A.encode()))
    healthy = env.request()
    await until(lambda: len(env.writes) == 2)
    broken = "broken.example"
    env.policy = policy(2)
    env.policy.rules.append(SandboxAllowlistRule(type="domain", address=broken, port=80))

    async def lookup(host, family, **kwargs):
        if host == HOST + ".":
            return await env.resolve(host, family, **kwargs)
        if failure == "nxdomain":
            raise dns.resolver.NXDOMAIN()
        if failure == "timeout":
            raise TimeoutError
        ips = [B, "10.0.0.1"] if failure == "mixed" else [B] if failure == "recovered" else []
        return answer(host, family, 30, ips if family == "A" else [])

    env.lookup.side_effect = lookup
    assert await env.runtime.refresh(env.io, owner_id="owner") == 2
    assert not ack.call_args.kwargs["complete"]
    assert broken not in env.proxy.apply.await_args.args[0].config
    denied = env.request(REQUEST.replace(HOST.encode(), broken.encode()))
    await until(lambda: denied.write.called)
    assert b"403" in denied.write.call_args.args[0] and len(env.writes) == 2
    failure = "recovered"
    assert await env.runtime.refresh(env.io, owner_id="owner") == 2
    assert ack.call_args.kwargs["complete"]
    env.request(REQUEST.replace(HOST.encode(), broken.encode()))
    await until(lambda: len(env.writes) == 3)
    assert f"{B} {broken}" in env.writes[-1][0]
    for client in (control, healthy):
        client.transport.abort.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("excluded", ["10.96.0.10", "::ffff:10.96.0.10", "2002:0a00:0001::1"])
async def test_ineligible_literal_preserves_authorized_streams_and_incomplete_receipt(env, mocker, excluded):
    ack = mocker.patch("runtime.sandbox_proxy_process.acknowledge_proxy_policy")
    assert await env.refresh() == 1
    control = env.request(REQUEST.replace(HOST.encode(), A.encode()))
    healthy = env.request()
    await until(lambda: len(env.writes) == 2)
    env.policy = policy(2)
    blocked = SandboxAllowlistRule(type="ip", address=excluded, port=80)
    env.policy.rules.append(blocked)
    for _ in range(2):
        assert await env.runtime.refresh(env.io, owner_id="owner") == 2
        assert ack.call_args.kwargs["complete"] is False
        files = env.proxy.apply.await_args.args[0]
        assert blocked.address not in files.config
        assert {target.host for target in files.targets} == {A, HOST}
    assert env.policy.rules[-1] == blocked
    if ":" not in blocked.address:
        denied = env.request(REQUEST.replace(HOST.encode(), blocked.address.encode()))
        await until(lambda: denied.write.called)
        assert b"403" in denied.write.call_args.args[0] and len(env.writes) == 2

    # DNS rotation recompiles the same revision outside the periodic refresh.
    env.addresses = (B,)
    env.now += 2
    env.request()
    await until(lambda: len(env.writes) == 3)
    assert f"{B} {HOST}" in env.writes[-1][0]
    healthy.transport.abort.assert_called()
    control.transport.abort.assert_not_called()
    env.policy = policy(3)
    assert await env.runtime.refresh(env.io, owner_id="owner") == 3
    assert ack.call_args.kwargs["complete"] is True
    control.transport.abort.assert_not_called()


@pytest.mark.asyncio
async def test_all_literals_excluded_denies_everything_and_empty_list_recovers(env, mocker):
    ack = mocker.patch("runtime.sandbox_proxy_process.acknowledge_proxy_policy")
    assert await env.refresh() == 1
    client = env.request(REQUEST.replace(HOST.encode(), A.encode()))
    await until(lambda: env.writes)
    env.policy = SandboxAllowlist(version=2, rules=[
        SandboxAllowlistRule(type="ip", address="10.96.0.10", port=443),
    ])
    assert await env.runtime.refresh(env.io, owner_id="owner") == 2
    client.transport.abort.assert_called()
    files = env.proxy.apply.await_args.args[0]
    assert not files.targets and "http_access allow" not in files.config
    assert files.config.endswith("http_access deny all\n")
    assert ack.call_args.kwargs["complete"] is False
    env.policy = SandboxAllowlist(version=3)
    assert await env.runtime.refresh(env.io, owner_id="owner") == 3
    assert ack.call_args.kwargs["complete"] is True


@pytest.mark.asyncio
async def test_unexpected_resolver_bug_closes_gate(env):
    env.lookup.side_effect = RuntimeError("unexpected")
    assert await env.refresh() is None
    assert env.gate.applied_version is None


@pytest.mark.asyncio
async def test_failed_install_recheck_removes_expired_domain_but_keeps_ip(env, mocker):
    def expire(*_):
        env.now += 1
        env.lookup.side_effect = dns.resolver.NXDOMAIN()

    ack = mocker.patch("runtime.sandbox_proxy_process.acknowledge_proxy_policy")
    env.proxy.apply.side_effect = expire
    assert await env.runtime.refresh(env.io, owner_id="runtime") == 1
    assert env.proxy.apply.await_count == 2
    assert not ack.call_args.kwargs["complete"]
    files = env.proxy.apply.await_args.args[0]
    assert not files.hosts.strip() and HOST not in files.config
    denied = env.request()
    await until(lambda: denied.write.called)
    assert b"403" in denied.write.call_args.args[0] and not env.writes
    env.request(REQUEST.replace(HOST.encode(), A.encode()))
    await until(lambda: len(env.writes) == 1)


@pytest.mark.asyncio
async def test_install_expiring_twice_cannot_issue_receipt(env, mocker):
    def slow(*_):
        env.now += 1

    ack = mocker.patch("runtime.sandbox_proxy_process.acknowledge_proxy_policy")
    env.proxy.apply.side_effect = slow
    assert await env.runtime.refresh(env.io, owner_id="runtime") is None
    assert env.gate.applied_version is None
    assert env.proxy.apply.await_count == 2
    ack.assert_not_called()


@pytest.mark.asyncio
async def test_known_removal_precedes_busy_publisher_and_unrelated_lease_change(env):
    assert await env.refresh() == 1
    old = env.request()
    await until(lambda: env.writes)
    env.now += 1
    env.addresses = (B,)
    async with env.runtime._lock:
        pending = asyncio.create_task(env.gate.dns.permit(HOST))
        await until(lambda: old.transport.abort.called)
        assert not pending.done()
    assert (await pending).addresses == frozenset([B])


@pytest.mark.asyncio
async def test_rotation_install_failure_revokes_globally(env):
    assert await env.refresh() == 1
    control = env.request(REQUEST.replace(HOST.encode(), A.encode()))
    await until(lambda: env.writes)
    env.now += 1
    env.addresses = (B,)
    env.proxy.apply.side_effect = OSError
    assert await env.gate.dns.permit(HOST) is None
    assert env.gate.applied_version is None
    control.transport.abort.assert_called()
    assert not env.gate.dns.pins()


@pytest.mark.asyncio
async def test_mixed_ttl_zero_does_not_extend_sibling_chain(env):
    async def mixed(host, family, **kwargs):
        return (answer(host, family, 0, [A]) if family == "A"
                else answer(host, family, 1, ["2001:db8::1"]))

    env.lookup.side_effect = mixed
    result = await resolve(dns.asyncresolver.Resolver(configure=False), HOST, 1, env.proxy.validate)
    assert not result.reusable() and result.usable()
    env.now += 1
    assert not result.usable()


@pytest.mark.asyncio
async def test_timeout_of_one_family_cannot_authorize_the_other(env):
    async def partial(host, family, **kwargs):
        if family == "AAAA":
            raise TimeoutError
        return answer(host, family, 5, [A])

    env.lookup.side_effect = partial
    assert await env.refresh() == 1
    assert not env.gate.dns.complete
    files = env.proxy.apply.await_args.args[0]
    assert HOST not in files.config and not files.hosts.strip()
    denied = env.request()
    await until(lambda: denied.write.called)
    assert b"403" in denied.write.call_args.args[0] and not env.writes
    env.request(REQUEST.replace(HOST.encode(), A.encode()))
    await until(lambda: len(env.writes) == 1)


@pytest.mark.asyncio
async def test_same_domain_shares_resolution_but_not_port_authorization(env):
    env.policy.rules.append(SandboxAllowlistRule(type="domain", address=HOST, port=443))
    assert await env.refresh() == 1
    assert env.lookup.await_count == 2
    assert env.proxy.apply.await_args.args[0].hosts.count(HOST) == 1
    tunnel = env.request(b"CONNECT data.example:443 HTTP/1.0\r\n\r\n")
    await until(lambda: env.writes)
    env.readers[0].feed_data(b"HTTP/1.1 200 OK\r\n\r\n")
    await until(lambda: tunnel.write.called)
    env.policy = policy(2)
    assert await env.refresh() == 2
    tunnel.transport.abort.assert_called()
    assert env.lookup.await_count == 2


@pytest.mark.asyncio
async def test_shutdown_cancels_dns_work_and_stale_timer(env):
    assert await env.refresh() == 1
    env.now += 1
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def slow(*args, **kwargs):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    env.lookup.side_effect = slow
    env.request()
    await asyncio.wait_for(started.wait(), 1)
    await env.runtime.close()
    assert cancelled.is_set()
    assert not env.gate.dns._tasks
    assert not env.gate.dns.pins()
    assert not env.writes


@pytest.mark.asyncio
async def test_forbidden_mapped_answer_does_not_wait_for_slow_family(env):
    assert await env.refresh() == 1
    old = env.request()
    await until(lambda: env.writes)
    env.now += 1

    async def one_forbidden(host, family, **kwargs):
        if family == "A":
            await asyncio.Event().wait()
        return answer(host, family, 10, ["::ffff:127.0.0.1"])

    env.lookup.side_effect = one_forbidden
    assert await asyncio.wait_for(env.gate.dns.permit(HOST), 0.5) is None
    old.transport.abort.assert_called()
    assert env.proxy.apply.await_count == 1
