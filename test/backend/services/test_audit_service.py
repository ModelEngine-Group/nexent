# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Tests for the security audit logging service."""

import logging
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../backend"))

from web.server.security_audit import AUDIT_LOG_PREFIX, USER_AGENT_MAX_LENGTH, format_audit_entry, record_security_event
from web.server.request_context import get_client_ip


def _fake_request(host="1.2.3.4", headers=None):
    return SimpleNamespace(headers=headers or {}, client=SimpleNamespace(host=host))


def _audit_messages(caplog):
    return [record.getMessage() for record in caplog.records if record.name == "audit.security"]


class TestGetClientIp:
    @pytest.mark.parametrize(
        "headers,expected",
        [
            ({"x-forwarded-for": " 9.9.9.9 , 10.0.0.1"}, "9.9.9.9"),
            ({"x-real-ip": "8.8.8.8"}, "8.8.8.8"),
            ({"x-forwarded-for": " , "}, "1.2.3.4"),
            ({}, "1.2.3.4"),
        ],
    )
    def test_resolves_source_address_in_priority_order(self, headers, expected):
        """Forwarded-for wins, then real-ip, then the peer address."""
        assert get_client_ip(_fake_request(headers=headers)) == expected

class TestFormatAuditEntry:
    def test_unserializable_details_degrade_gracefully(self):
        circular = {"name": "loop"}
        circular["self"] = circular

        entry = format_audit_entry(event_type="user_signup", details=circular)

        assert entry.endswith("details=unserializable")


class TestRecordSecurityEvent:
    def test_emits_single_prefixed_line(self, caplog):
        request = _fake_request(headers={"user-agent": "curl/8.0", "x-forwarded-for": "9.9.9.9"})

        with caplog.at_level(logging.INFO, logger="audit.security"):
            record_security_event(
                "user_signin",
                request=request,
                user_id="u-1",
                tenant_id="t-1",
                user_email="a@b.com",
            )

        messages = _audit_messages(caplog)
        assert len(messages) == 1
        assert messages[0].startswith(f"{AUDIT_LOG_PREFIX} ")
        assert "event=user_signin" in messages[0]
        assert "result=success" in messages[0]
        assert "user_id=u-1" in messages[0]
        assert "tenant_id=t-1" in messages[0]
        assert "ip=9.9.9.9" in messages[0]
        assert 'ua="curl/8.0"' in messages[0]

    def test_records_without_request(self, caplog):
        with caplog.at_level(logging.INFO, logger="audit.security"):
            record_security_event("cas_logout")

        messages = _audit_messages(caplog)
        assert len(messages) == 1
        assert "ip=-" in messages[0]
        assert "ua=-" in messages[0]

    def test_never_raises_on_broken_request(self, caplog):
        class _BrokenRequest:
            @property
            def headers(self):
                raise RuntimeError("broken headers")

        with caplog.at_level(logging.INFO, logger="audit.security"):
            record_security_event("user_signin", request=_BrokenRequest())

        audit_records = [r for r in caplog.records if r.name == "audit.security"]
        assert [r.levelno for r in audit_records] == [logging.ERROR]
        assert "Failed to record security audit entry" in audit_records[0].getMessage()

    def test_secret_fields_are_not_invented(self, caplog):
        with caplog.at_level(logging.INFO, logger="audit.security"):
            record_security_event("token_create", user_id="u-1", details={"token_id": 7})

        message = _audit_messages(caplog)[0]
        assert 'details={"token_id":7}' in message
        assert message.count("=") == 9
