# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from management.services.a2a import registry


def test_tenant_registry_checks_card_before_writing_and_returns_only_metadata():
    service = registry.TenantAgentRegistry("tenant")
    request = SimpleNamespace(security_credentials={"other": "secret"}, selected_security_requirement_index=0)
    card = {"security_schemes": {"key": {}}, "security_requirements": [{"schemes": {"key": []}}]}
    with patch.object(registry, "repository") as store:
        store.get_external_agent_by_id.return_value = card
        with pytest.raises(registry.InvalidSecuritySelection):
            service.configure_security("agent", "actor", request)
        store.update_external_agent_security_credentials.assert_not_called()
        store.get_external_agent_by_id.assert_called_once_with("agent", "tenant", include_security_credentials=True)
        request.security_credentials = {"key": "secret"}
        public = {"configured_security_scheme_ids": ["key"], "selected_security_requirement_index": 0}
        store.get_external_agent_by_id.side_effect = [card, {**public, "security_credentials": {"key": "secret"}}]
        assert service.configure_security("agent", "actor", request) == public
        store.update_external_agent_security_credentials.assert_called_once_with(
            external_agent_id="agent", tenant_id="tenant", user_id="actor",
            security_credentials={"key": "secret"}, selected_security_requirement_index=0,
        )
