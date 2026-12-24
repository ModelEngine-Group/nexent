# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from test.common.contract_stubs import install_business_constant_stubs
import os
import sys
import unittest
from datetime import datetime
from unittest.mock import MagicMock

test_dir = os.path.dirname(__file__)
backend_dir = os.path.abspath(os.path.join(test_dir, "../../../backend"))
sys.path.insert(0, backend_dir)

_MODULES_TO_RESTORE = [
    "consts",
    "contracts.constants.environment",
    "management.db.identity.cas_session",
    "management.db.identity.oauth_account",
    "management.db.identity.user_tenant",
    "management.services.identity.oauth",
    "management.services.skill.transfer",
    "management.services.tool.configuration",
    "permission.authentication.session",
]
_ORIGINAL_MODULES = {name: sys.modules.get(name) for name in _MODULES_TO_RESTORE}

consts_mock = MagicMock()
consts_mock.const = MagicMock()
consts_mock.const.CAS_CA_BUNDLE = ""
consts_mock.const.CAS_CALLBACK_BASE_URL = "http://localhost:3000"
consts_mock.const.CAS_DEFAULT_ROLE = "USER"
consts_mock.const.CAS_DEFAULT_TENANT_ID = "cas-default-tenant"
consts_mock.const.CAS_EMAIL_ATTRIBUTE = "mail"
consts_mock.const.CAS_ENABLED = True
consts_mock.const.CAS_HEARTBEAT_COOKIE_NAME = "AUTH_TOKEN"
consts_mock.const.CAS_HEARTBEAT_INTERVAL_SECONDS = 300
consts_mock.const.CAS_HEARTBEAT_URL = ""
consts_mock.const.CAS_INTERNAL_SERVER_URL = ""
consts_mock.const.CAS_LOGIN_MODE = "button"
consts_mock.const.CAS_LOGOUT_URL = ""
consts_mock.const.CAS_RENEW_BEFORE_SECONDS = 300
consts_mock.const.CAS_RENEW_TIMEOUT_SECONDS = 10
consts_mock.const.CAS_ROLE_ATTRIBUTE = "memberOf"
consts_mock.const.CAS_ROLE_MAP_JSON = '{"cn=admins":"ADMIN"}'
consts_mock.const.CAS_SERVER_URL = "https://cas.example.com/cas"
consts_mock.const.CAS_SESSION_MAX_AGE_SECONDS = 3600
consts_mock.const.CAS_SSL_VERIFY = True
consts_mock.const.CAS_SYNTHETIC_EMAIL_DOMAIN = "cas.local"
consts_mock.const.CAS_TENANT_ATTRIBUTE = "tenant"
consts_mock.const.CAS_USER_ATTRIBUTE = "uid"
consts_mock.const.CAS_VALIDATE_PATH = "/p3/serviceValidate"
consts_mock.const.DEFAULT_TENANT_ID = "tenant_id"
consts_mock.const.LOCAL_SESSION_MAX_AGE_SECONDS = 3600
sys.modules["consts"] = consts_mock
sys.modules["contracts.constants.environment"] = consts_mock.const
install_business_constant_stubs(consts_mock.const)

sys.modules["management.db.identity.cas_session"] = MagicMock()
sys.modules["management.db.identity.oauth_account"] = MagicMock()
sys.modules["management.db.identity.user_tenant"] = MagicMock()
sys.modules["management.services.identity.oauth"] = MagicMock()
sys.modules["management.services.skill.transfer"] = MagicMock()
sys.modules["management.services.tool.configuration"] = MagicMock()
sys.modules["permission.authentication.session"] = MagicMock()

from management.services.identity.cas import (  # noqa: E402
    CasAuthenticationError,
    build_login_url,
    build_logout_url,
    get_cas_config,
    parse_logout_request,
    parse_service_validate_response,
    revoke_from_logout_request,
    validate_service_ticket,
)

for _name, _module in _ORIGINAL_MODULES.items():
    if _module is None:
        sys.modules.pop(_name, None)
    else:
        sys.modules[_name] = _module
sys.modules.pop("management.services.identity.cas", None)


class TestCasServiceParsing(unittest.TestCase):
    def test_validate_service_ticket_uses_internal_server_url(self):
        """Use the internal CAS URL when validating a ticket from the backend."""
        validate_globals = validate_service_ticket.__globals__
        original_internal_url = validate_globals["CAS_INTERNAL_SERVER_URL"]
        original_http_get_text = validate_globals["_http_get_text"]
        http_get_text = MagicMock(
            return_value="""
            <cas:serviceResponse xmlns:cas="http://www.yale.edu/tp/cas">
              <cas:authenticationSuccess>
                <cas:user>cas-user-1</cas:user>
              </cas:authenticationSuccess>
            </cas:serviceResponse>
            """
        )
        validate_globals["CAS_INTERNAL_SERVER_URL"] = "http://cas-mock:3001/cas"
        validate_globals["_http_get_text"] = http_get_text
        try:
            principal = validate_service_ticket("ST-123", "http://app/callback")
        finally:
            validate_globals["CAS_INTERNAL_SERVER_URL"] = original_internal_url
            validate_globals["_http_get_text"] = original_http_get_text

        self.assertEqual(principal.cas_user_id, "cas-user-1")
        http_get_text.assert_called_once_with(
            "http://cas-mock:3001/cas/p3/serviceValidate?service=http://app/callback&ticket=ST-123"
        )

    def test_get_cas_config_returns_heartbeat_settings(self):
        config = get_cas_config()

        self.assertEqual(config["heartbeat_url"], "")
        self.assertEqual(config["heartbeat_interval_seconds"], 300)
        self.assertEqual(config["heartbeat_cookie_name"], "AUTH_TOKEN")

        heartbeat_globals = get_cas_config.__globals__
        original_values = (
            heartbeat_globals["CAS_HEARTBEAT_URL"],
            heartbeat_globals["CAS_HEARTBEAT_INTERVAL_SECONDS"],
            heartbeat_globals["CAS_HEARTBEAT_COOKIE_NAME"],
        )
        heartbeat_globals["CAS_HEARTBEAT_URL"] = "https://cas.example.com/heartbeat"
        heartbeat_globals["CAS_HEARTBEAT_INTERVAL_SECONDS"] = 60
        heartbeat_globals["CAS_HEARTBEAT_COOKIE_NAME"] = "SESSION"
        try:
            custom_config = get_cas_config()
        finally:
            (
                heartbeat_globals["CAS_HEARTBEAT_URL"],
                heartbeat_globals["CAS_HEARTBEAT_INTERVAL_SECONDS"],
                heartbeat_globals["CAS_HEARTBEAT_COOKIE_NAME"],
            ) = original_values

        self.assertEqual(
            custom_config["heartbeat_url"], "https://cas.example.com/heartbeat"
        )
        self.assertEqual(custom_config["heartbeat_interval_seconds"], 60)
        self.assertEqual(custom_config["heartbeat_cookie_name"], "SESSION")

    def test_parse_success_response_with_attributes(self):
        xml = """
        <cas:serviceResponse xmlns:cas="http://www.yale.edu/tp/cas">
          <cas:authenticationSuccess>
            <cas:user>fallback-user</cas:user>
            <cas:attributes>
              <cas:uid>cas-user-1</cas:uid>
              <cas:mail>User@Example.com</cas:mail>
              <cas:memberOf>cn=admins</cas:memberOf>
              <cas:tenant>tenant-a</cas:tenant>
              <cas:SessionIndex>ST-123</cas:SessionIndex>
              <cas:expiresAt>2026-05-26T10:00:00Z</cas:expiresAt>
            </cas:attributes>
          </cas:authenticationSuccess>
        </cas:serviceResponse>
        """

        principal = parse_service_validate_response(xml, fallback_session_index="ST-fallback")

        self.assertEqual(principal.cas_user_id, "cas-user-1")
        self.assertEqual(principal.email, "user@example.com")
        self.assertEqual(principal.role, "ADMIN")
        self.assertEqual(principal.tenant_id, "tenant-a")
        self.assertEqual(principal.session_index, "ST-123")
        self.assertIsInstance(principal.expires_at, datetime)

    def test_parse_response_uses_global_default_tenant_when_cas_default_is_empty(self):
        xml = """
        <cas:serviceResponse xmlns:cas="http://www.yale.edu/tp/cas">
          <cas:authenticationSuccess>
            <cas:user>cas-user-1</cas:user>
            <cas:attributes><cas:tenant></cas:tenant></cas:attributes>
          </cas:authenticationSuccess>
        </cas:serviceResponse>
        """
        original_default = parse_service_validate_response.__globals__["CAS_DEFAULT_TENANT_ID"]
        parse_service_validate_response.__globals__["CAS_DEFAULT_TENANT_ID"] = ""
        try:
            principal = parse_service_validate_response(xml)
        finally:
            parse_service_validate_response.__globals__["CAS_DEFAULT_TENANT_ID"] = original_default

        self.assertEqual(principal.tenant_id, "tenant_id")

    def test_parse_failure_response_raises(self):
        xml = """
        <cas:serviceResponse xmlns:cas="http://www.yale.edu/tp/cas">
          <cas:authenticationFailure code="INVALID_TICKET">bad ticket</cas:authenticationFailure>
        </cas:serviceResponse>
        """

        with self.assertRaises(CasAuthenticationError):
            parse_service_validate_response(xml)

    def test_parse_service_validate_response_rejects_xml_entities(self):
        xml = """<?xml version="1.0"?>
        <!DOCTYPE foo [<!ENTITY xxe "expanded-user">]>
        <cas:serviceResponse xmlns:cas="http://www.yale.edu/tp/cas">
          <cas:authenticationSuccess>
            <cas:user>&xxe;</cas:user>
          </cas:authenticationSuccess>
        </cas:serviceResponse>
        """

        with self.assertRaises(CasAuthenticationError):
            parse_service_validate_response(xml)

    def test_parse_logout_request_rejects_xml_entities(self):
        xml = """<?xml version="1.0"?>
        <!DOCTYPE foo [<!ENTITY xxe "cas-user-1">]>
        <samlp:LogoutRequest xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol"
          xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion">
          <saml:NameID>&xxe;</saml:NameID>
          <samlp:SessionIndex>ST-123</samlp:SessionIndex>
        </samlp:LogoutRequest>
        """

        result = parse_logout_request(xml)

        self.assertEqual(result, {"cas_user_id": "", "session_index": ""})

    def test_revoke_logout_request_falls_back_to_session_index_when_name_id_misses(self):
        xml = """
        <samlp:LogoutRequest xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol"
          xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion">
          <saml:NameID>different-cas-user</saml:NameID>
          <samlp:SessionIndex>ST-123</samlp:SessionIndex>
        </samlp:LogoutRequest>
        """
        original_revoke_by_user = revoke_from_logout_request.__globals__["revoke_cas_sessions_by_user_id"]
        original_revoke_by_index = revoke_from_logout_request.__globals__["revoke_cas_session_by_index"]
        revoke_by_user = MagicMock(return_value=0)
        revoke_by_index = MagicMock(return_value=1)
        revoke_from_logout_request.__globals__["revoke_cas_sessions_by_user_id"] = revoke_by_user
        revoke_from_logout_request.__globals__["revoke_cas_session_by_index"] = revoke_by_index
        try:
            result = revoke_from_logout_request(xml)
        finally:
            revoke_from_logout_request.__globals__["revoke_cas_sessions_by_user_id"] = original_revoke_by_user
            revoke_from_logout_request.__globals__["revoke_cas_session_by_index"] = original_revoke_by_index

        self.assertEqual(result["revoked"], 1)
        self.assertEqual(result["cas_user_id"], "different-cas-user")
        self.assertEqual(result["session_index"], "ST-123")
        revoke_by_user.assert_called_once_with("different-cas-user")
        revoke_by_index.assert_called_once_with("ST-123")

    def test_build_login_url_includes_service_redirect(self):
        url = build_login_url("/space")

        self.assertIn("https://cas.example.com/cas/login?", url)
        self.assertIn("service=http://localhost:3000/api/user/cas/callback?redirect=/space", url)

    def test_build_logout_url_returns_empty_when_logout_url_is_not_configured(self):
        url = build_logout_url()

        self.assertEqual(url, "")

    def test_build_logout_url_resolves_relative_path_against_cas_server_url(self):
        original = build_logout_url.__globals__["CAS_LOGOUT_URL"]
        build_logout_url.__globals__["CAS_LOGOUT_URL"] = "logout"
        try:
            url = build_logout_url()
        finally:
            build_logout_url.__globals__["CAS_LOGOUT_URL"] = original

        self.assertEqual(
            url,
            "https://cas.example.com/cas/logout?service=http://localhost:3000",
        )

    def test_build_logout_url_preserves_configured_logout_url_with_query(self):
        original = build_logout_url.__globals__["CAS_LOGOUT_URL"]
        configured = "https://sso.example.com/cas/logout?redirect=https%3A%2F%2Fidp.example.com%2Flogin"
        build_logout_url.__globals__["CAS_LOGOUT_URL"] = configured
        try:
            url = build_logout_url()
        finally:
            build_logout_url.__globals__["CAS_LOGOUT_URL"] = original

        self.assertEqual(url, configured)

    def test_map_role_accepts_tenant_custom_role_after_tenant_resolution(self):
        """A custom R<number> mapping is validated against the resolved tenant."""
        map_role = parse_service_validate_response.__globals__["_map_role"]
        lookup = parse_service_validate_response.__globals__["_tenant_custom_role_exists"]
        original_lookup = parse_service_validate_response.__globals__["_tenant_custom_role_exists"]
        parse_service_validate_response.__globals__["_tenant_custom_role_exists"] = (
            lambda tenant_id, role_id: (tenant_id, role_id) == ("tenant-a", "R10001")
        )
        try:
            self.assertEqual(map_role("R10001", "tenant-a"), "R10001")
            with self.assertRaises(CasAuthenticationError):
                map_role("R10001", "tenant-b")
        finally:
            parse_service_validate_response.__globals__["_tenant_custom_role_exists"] = original_lookup

    def test_map_role_rejects_invalid_and_special_mappings_loudly(self):
        """Invalid mappings must fail, not silently downgrade to the default."""
        map_role = parse_service_validate_response.__globals__["_map_role"]
        for bad in ("SU", "ASSET_OWNER", "NOT_A_ROLE"):
            with self.assertRaises(CasAuthenticationError):
                map_role(bad, "tenant-a")
        # Empty attribute still falls back to the configured default.
        self.assertEqual(map_role("", "tenant-a"), "USER")

    def test_parse_response_maps_custom_role_via_role_map_json(self):
        xml = """
        <cas:serviceResponse xmlns:cas="http://www.yale.edu/tp/cas">
          <cas:authenticationSuccess>
            <cas:user>cas-user-1</cas:user>
            <cas:attributes>
              <cas:memberOf>cn=editors</cas:memberOf>
              <cas:tenant>tenant-a</cas:tenant>
            </cas:attributes>
          </cas:authenticationSuccess>
        </cas:serviceResponse>
        """
        globals_ = parse_service_validate_response.__globals__
        original_map = globals_["CAS_ROLE_MAP_JSON"]
        original_lookup = globals_["_tenant_custom_role_exists"]
        globals_["CAS_ROLE_MAP_JSON"] = '{"cn=editors":"R10001"}'
        globals_["_tenant_custom_role_exists"] = lambda tenant_id, role_id: True
        try:
            principal = parse_service_validate_response(xml)
        finally:
            globals_["CAS_ROLE_MAP_JSON"] = original_map
            globals_["_tenant_custom_role_exists"] = original_lookup
        self.assertEqual(principal.role, "R10001")
        self.assertEqual(principal.tenant_id, "tenant-a")


if __name__ == "__main__":
    unittest.main()
