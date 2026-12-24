# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Tenant-bound A2A registry operations and credential validation."""

from dataclasses import dataclass

from management.db.a2a import repository
from management.services.agent.authorization import require_external_relation_edit


class InvalidSecuritySelection(ValueError):
    """The supplied credentials do not satisfy the selected Agent Card."""


@dataclass(frozen=True)
class TenantAgentRegistry:
    tenant_id: str

    def configure_security(self, external_agent_id, user_id, request):
        if not request.security_credentials and request.selected_security_requirement_index is None:
            raise InvalidSecuritySelection("At least one security credential or a security requirement selection is required")
        if any(not scheme_id or not value for scheme_id, value in request.security_credentials.items()):
            raise InvalidSecuritySelection("Security credential names and values must be non-empty")
        agent = repository.get_external_agent_by_id(
            external_agent_id,
            self.tenant_id,
            include_security_credentials=True,
        )
        if not agent:
            return None
        supported_scheme_ids = set((agent.get("security_schemes") or {}).keys())
        if not set(request.security_credentials).issubset(supported_scheme_ids):
            raise InvalidSecuritySelection("Security credentials must use scheme names declared by the Agent Card")
        requirements = agent.get("security_requirements") or []
        if request.selected_security_requirement_index is not None:
            selected_index = request.selected_security_requirement_index
            if selected_index >= len(requirements):
                raise InvalidSecuritySelection("Selected security requirement does not exist")
            selected_schemes = (requirements[selected_index] or {}).get("schemes", {})
            configured_credentials = dict(agent.get("security_credentials") or {})
            configured_credentials.update(request.security_credentials)
            if not selected_schemes or not set(selected_schemes).issubset(set(configured_credentials)):
                raise InvalidSecuritySelection("Credentials must satisfy the selected security requirement")
        result = repository.update_external_agent_security_credentials(
            external_agent_id=external_agent_id,
            tenant_id=self.tenant_id,
            user_id=user_id,
            security_credentials=request.security_credentials,
            selected_security_requirement_index=request.selected_security_requirement_index,
        )
        if not result:
            return None
        agent = repository.get_external_agent_by_id(external_agent_id, self.tenant_id)
        return {
            "configured_security_scheme_ids": agent["configured_security_scheme_ids"],
            "selected_security_requirement_index": agent.get("selected_security_requirement_index"),
        }

    def add_relation(self, local_agent_id, external_agent_id, user_id):
        require_external_relation_edit(local_agent_id, self.tenant_id, user_id)
        return repository.add_external_agent_relation(
            local_agent_id=local_agent_id, external_agent_id=external_agent_id,
            tenant_id=self.tenant_id, user_id=user_id,
        )

    def remove_relation(self, local_agent_id, external_agent_id, user_id):
        require_external_relation_edit(local_agent_id, self.tenant_id, user_id)
        return repository.remove_external_agent_relation(
            local_agent_id=local_agent_id, external_agent_id=external_agent_id, tenant_id=self.tenant_id,
        )

    def relations(self, local_agent_id):
        return repository.list_external_relations_by_local_agent(
            local_agent_id=local_agent_id, tenant_id=self.tenant_id,
        )

    def sub_agents(self, local_agent_id):
        return repository.query_external_sub_agents(local_agent_id=local_agent_id, tenant_id=self.tenant_id)

    def save_nacos(self, request, user_id, *, config_id=None):
        values = dict(
            name=request.name, nacos_addr=request.nacos_addr, tenant_id=self.tenant_id,
            user_id=user_id, nacos_username=request.nacos_username, nacos_password=request.nacos_password,
            namespace_id=request.namespace_id, description=request.description,
        )
        if config_id is None:
            return repository.create_nacos_config(**values)
        return repository.update_nacos_config(config_id=config_id, is_active=request.is_active, **values)

    def list_nacos(self, is_active):
        return repository.list_nacos_configs(tenant_id=self.tenant_id, is_active=is_active)

    def get_nacos(self, config_id):
        return repository.get_nacos_config_by_id(config_id, self.tenant_id)

    def delete_nacos(self, config_id):
        return repository.delete_nacos_config(config_id, self.tenant_id)
