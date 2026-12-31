# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""CAS renewal respects local expiry, tenant ownership and callback policy."""

from datetime import datetime, timedelta

import pytest

from management.services.identity import cas


@pytest.fixture
def enabled(mocker):
    mocker.patch.object(cas, "CAS_ENABLED", True)
    mocker.patch.object(cas, "CAS_SERVER_URL", "https://sso.invalid")
    mocker.patch.object(cas, "CAS_CALLBACK_BASE_URL", "https://app.invalid")


@pytest.mark.asyncio
@pytest.mark.parametrize("renew", [True, False])
async def test_ticket_exchange_caps_local_session_and_initializes_only_new_members(enabled, mocker, renew):
    principal = cas.CasPrincipal("external", "user@example.com", "name", "USER", "tenant", "index",
                                 datetime.now() + timedelta(days=2))
    validate = mocker.patch.object(cas, "validate_service_ticket", return_value=principal)
    mocker.patch.object(cas, "_resolve_project_user", return_value="actor")
    mocker.patch.object(cas, "get_user_tenant_by_user_id", return_value={"id": 1} if renew else None)
    mocker.patch.object(cas, "upsert_user_tenant", return_value={"user_role": "USER"})
    tools = mocker.patch.object(cas, "init_tool_list_for_tenant")
    skills = mocker.patch.object(cas, "init_skill_list_for_tenant")
    mocker.patch.object(cas, "LOCAL_SESSION_MAX_AGE_SECONDS", 600)
    session = mocker.patch.object(cas, "create_cas_session")
    token = mocker.patch.object(cas, "generate_session_jwt", return_value="local")
    mocker.patch.object(cas, "calculate_expires_at", return_value=600)
    if renew:
        response = await cas.renew_with_ticket("ticket")
        assert "renew_callback" in validate.call_args.args[1]
        tools.assert_not_called()
        skills.assert_not_called()
    else:
        response = await cas.login_with_ticket("ticket", "//external.invalid")
        assert "external.invalid" not in validate.call_args.args[1]
        tools.assert_awaited_once_with("tenant", "actor")
        skills.assert_awaited_once_with("tenant", "actor")
    assert response["redirect_url"] == "/"
    assert response["session"]["expires_in_seconds"] == 600
    assert session.call_args.kwargs["session_id"] == token.call_args.kwargs["session_id"]
    assert session.call_args.kwargs["cas_session_index"] == "index"


def test_disabled_and_missing_callback_cannot_start_authentication(enabled):
    assert "gateway=true" in cas.build_renew_url()
    with pytest.raises(cas.CasAuthenticationError, match="ticket"):
        cas.validate_service_ticket("", "https://app.invalid")
    cas.CAS_CALLBACK_BASE_URL = ""
    with pytest.raises(cas.CasAuthenticationError, match="callback"):
        cas.build_login_url()
    cas.CAS_ENABLED = False
    assert cas.get_cas_config()["login_mode"] == "disabled"
    with pytest.raises(cas.CasAuthenticationError):
        cas.build_renew_url()


def test_expiration_formats_and_fallback_order():
    expected = datetime.fromtimestamp(1700000000)
    assert cas._parse_datetime("1700000000000") == expected
    assert cas._parse_datetime("1700000000") == expected
    assert cas._parse_datetime("2023-11-14T22:13:20Z") == expected
    assert cas._resolve_expires_at({"expiresAt": "invalid", "validUntil": "1700000000"}) == expected


def test_validation_uses_configured_ca_bundle_and_timeout(mocker, tmp_path):
    cert = tmp_path / "ca.pem"
    cert.touch()
    mocker.patch.object(cas, "CAS_CA_BUNDLE", str(cert))
    context = mocker.patch.object(cas.ssl, "create_default_context")
    read = mocker.patch.object(cas.urllib.request, "urlopen")
    read.return_value.__enter__.return_value.read.return_value = b"<ticket/>"
    assert cas._http_get_text("https://sso.invalid/validate") == "<ticket/>"
    context.assert_called_once_with(cafile=str(cert))
    assert read.call_args.kwargs == {"timeout": 15, "context": context.return_value}
