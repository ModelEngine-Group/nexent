# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Deployment DNS input and answer validity at the end of a dual-stack lookup."""

import asyncio

import dns.message
import dns.resolver
import dns.rrset
import pytest

from runtime import sandbox_proxy_dns as pins


def test_hosts_aliases_combine_addresses_without_using_comments(mocker):
    path = mocker.patch.object(pins, "Path").return_value
    path.__truediv__.return_value = path
    path.read_bytes.return_value = (
        b"192.0.2.1 API.Example. Alias.Example # ignored.example\n"
        b"2001:db8::1 api.example\n# 192.0.2.3 other.example\n"
    )
    resolver = mocker.patch.object(pins.dns.asyncresolver, "Resolver")
    hosts, configured = pins.read_sources()
    assert hosts == {"api.example": {"192.0.2.1", "2001:db8::1"}, "alias.example": {"192.0.2.1"}}
    resolver.assert_called_once_with()
    assert configured is resolver.return_value


@pytest.mark.parametrize("sibling", ["empty", "referral", "at_expiry"])
async def test_positive_a_record_requires_a_complete_answer_with_remaining_lifetime(mocker, sibling):
    resolver = dns.asyncresolver.Resolver(configure=False)
    ready = asyncio.Event()
    clock = mocker.patch.object(pins, "monotonic", return_value=10.0)

    async def query(host, family, **options):
        question = dns.message.make_query(host, family)
        reply = dns.message.make_response(question)
        if family == "A":
            reply.answer.append(dns.rrset.from_text(host, 2, "IN", "A", "192.0.2.1"))
            ready.set()
        else:
            await ready.wait()
            if sibling == "referral":
                reply.authority.append(dns.rrset.from_text("example.", 30, "IN", "NS", "ns.example."))
            elif sibling == "at_expiry":
                clock.return_value = 12.0
        record = question.question[0]
        return dns.resolver.Answer(record.name, record.rdtype, record.rdclass, dns.message.from_wire(reply.to_wire()))

    mocker.patch.object(resolver, "resolve", side_effect=query)
    lookup = pins.resolve(resolver, "api.example", 1, mocker.Mock())
    if sibling == "empty":
        result = await lookup
        assert result.addresses == frozenset({"192.0.2.1"}) and result.expires == 12.0
    elif sibling == "referral":
        with pytest.raises(ExceptionGroup) as raised:
            await lookup
        assert len(raised.value.exceptions) == 1
        assert isinstance(raised.value.exceptions[0], pins.InvalidAnswer)
        assert "referral" in str(raised.value.exceptions[0])
    else:
        with pytest.raises(pins.InvalidAnswer, match="expired during resolution"):
            await lookup
