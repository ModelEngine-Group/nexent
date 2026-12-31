# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Resolve per-agent sandbox policy without reading deployment environment."""

from __future__ import annotations

import logging
from copy import deepcopy
from typing import Any

from contracts.constants import environment
from runtime.sandbox.deployment import default_sandbox_policy
from nexent.core.agents.sandbox.config import SandboxConfig, SandboxLevel, SandboxNetworkMode, SandboxScope, resolve_network_mode
from nexent.core.agents.sandbox_contracts import SandboxOwner, SandboxProxyBinding, SystemSandboxProfile

logger = logging.getLogger(__name__)

_NETWORK_PERMISSIONS = (
    SandboxNetworkMode.DISABLED,
    SandboxNetworkMode.RESTRICTED,
    SandboxNetworkMode.ENABLED,
)


def resolve_deployed_sandbox(database_policy: dict[str, Any] | None) -> SandboxConfig | None:
    from runtime.sandbox_proxy_lifecycle import get_sandbox_proxy

    return resolve_sandbox_config(
        database_policy,
        default_sandbox_policy(),
        workspace_mode=environment.NEXENT_SANDBOX_WORKSPACE_MODE,
        container_workspace_root=environment.NEXENT_SANDBOX_CONTAINER_WORKSPACE_ROOT,
        failure_policy=environment.NEXENT_SANDBOX_FAILURE_POLICY,
        network_proxy=get_sandbox_proxy(),
        **get_runtime_sandbox_options(),
    )


def _apply_deployment_network_policy(
    policy: dict[str, Any] | None,
    deployment_policy: dict[str, Any] | None,
    provider: str,
    system_profile: SystemSandboxProfile | None,
    *,
    has_agent_policy: bool,
) -> dict[str, Any] | None:
    """Keep unconfigured SDK callers compatible and apply trusted deployment limits."""
    deployment = deployment_policy if isinstance(deployment_policy, dict) else {}
    kubernetes_system = provider == "kubernetes" and isinstance(system_profile, SystemSandboxProfile)
    if not kubernetes_system and deployment.get("level") not in ("docker", "kubernetes"):
        return policy

    profile_mode = (
        SandboxNetworkMode.RESTRICTED if kubernetes_system and system_profile.restricted_network
        else SandboxNetworkMode.ENABLED if kubernetes_system and not system_profile.network_disabled
        else SandboxNetworkMode.DISABLED
    )
    deployed_mode = resolve_network_mode(deployment, default=profile_mode)
    policy = policy or {}
    mode = resolve_network_mode(policy, default=deployed_mode)
    protected = deployed_mode != SandboxNetworkMode.ENABLED or mode != SandboxNetworkMode.ENABLED

    level = policy.get("level", deployment.get("level", "kubernetes"))
    if level not in ("docker", "kubernetes"):
        if protected:
            raise ValueError("Sandbox level conflicts with the protected deployment network mode")
        return policy

    scope = policy.get("scope", "system" if kubernetes_system else deployment.get("scope", "session"))
    if (kubernetes_system or scope == "system") and mode != deployed_mode:
        raise ValueError(f"Sandbox SYSTEM profile conflict: network_mode must match deployment ({deployed_mode.value})")
    if _NETWORK_PERMISSIONS.index(mode) > _NETWORK_PERMISSIONS.index(deployed_mode):
        raise ValueError(f"Sandbox network_mode exceeds deployment authorization ({deployed_mode.value})")

    if protected:
        if policy.get("enabled", True) is not True:
            raise ValueError("Sandbox enabled conflicts with the protected deployment network mode")
        if has_agent_policy and policy.get("failure_policy", "error") != "error":
            raise ValueError("Sandbox failure_policy must be error for a protected deployment network mode")
        policy["failure_policy"] = "error"

    policy.pop("network_disabled", None)
    policy.update(level=level, scope=scope, network_mode=mode.value)
    return policy


def resolve_sandbox_config(
    database_policy: dict[str, Any] | None,
    environment_policy: dict[str, Any] | None,
    *,
    workspace_mode: str,
    container_workspace_root: str,
    failure_policy: str,
    provider: str = "docker",
    owner: SandboxOwner | None = None,
    system_profile: SystemSandboxProfile | None = None,
    enabled: bool = True,
    network_proxy: SandboxProxyBinding | None = None,
) -> SandboxConfig | None:
    """Resolve deployment network limits alongside the existing Agent policy.

    Non-network Agent settings retain their established precedence. Empty DB
    objects represent an unconfigured policy.
    """
    if provider not in {"docker", "kubernetes"}:
        raise ValueError("Unknown sandbox deployment provider")
    if not enabled:
        return None
    if database_policy is not None and not isinstance(database_policy, dict):
        raise TypeError("Agent sandbox policy must be a dictionary")
    if not database_policy and environment_policy is not None and not isinstance(environment_policy, dict):
        raise TypeError("Deployment sandbox policy must be a dictionary")
    policy = deepcopy(database_policy or environment_policy)
    policy = _apply_deployment_network_policy(
        policy, environment_policy, provider, system_profile, has_agent_policy=bool(database_policy),
    )
    if provider != 'kubernetes' and policy and policy.get('level') == 'kubernetes':
        raise ValueError("Kubernetes sandbox requires the kubernetes deployment provider")
    if provider == "kubernetes" and (not policy or policy.get("level", "docker") in {"docker", "kubernetes"}):
        if not isinstance(owner, SandboxOwner) or not isinstance(system_profile, SystemSandboxProfile):
            raise ValueError("Kubernetes sandbox requires a trusted owner and SYSTEM profile")
        policy = policy or {}
        original_level = policy.get('level', 'unset')
        for name in ('execution_uid', 'execution_gid', 'tls_enabled', 'workspace_volume'):
            if name in policy and policy[name] != getattr(system_profile, name):
                raise ValueError(f"Sandbox SYSTEM profile conflict: {name}")
        if 'execution_image' in policy:
            if 'docker_image' in policy and policy['docker_image'] != policy['execution_image']:
                raise ValueError("Conflicting sandbox image aliases")
            policy['docker_image'] = policy.pop('execution_image')
        profile_defaults = system_profile.policy_defaults()
        if "network_mode" in policy:
            profile_defaults.pop("network_disabled")
        policy = {
            **profile_defaults,
            'scope': 'system',
            'failure_policy': failure_policy,
            **policy,
            'level': 'kubernetes',
        }
        config = SandboxConfig.from_dict(policy, network_proxy=network_proxy)
        system_profile.validate_config(config)
        config.owner = owner
        config.system_profile = system_profile
        logger.info(
            'Sandbox policy original_level=%s provider=%s effective_level=%s profile=%s',
            original_level, provider, config.level.value, system_profile.fingerprint,
        )
        return config
    config = (
        SandboxConfig.from_dict(
            {
                "workspace_mode": workspace_mode,
                "container_workspace_root": container_workspace_root,
                "failure_policy": failure_policy,
                **policy,
            },
            network_proxy=network_proxy,
        )
        if policy
        else None
    )
    if (
        config is not None and config.level == SandboxLevel.DOCKER
        and isinstance(environment_policy, dict) and environment_policy.get("level") == "docker"
    ):
        config.require_internal_docker_network = config.network_disabled
        config.isolate_docker_session_network = config.scope == SandboxScope.SESSION
    return config


def get_runtime_sandbox_options() -> dict[str, Any]:
    """Inject deployment constants; the SDK never reads process environment."""
    from contracts.constants import environment as settings

    provider = getattr(settings, 'NEXENT_SANDBOX_PROVIDER', 'docker')
    if provider == 'docker':
        return {} if getattr(settings, 'NEXENT_SANDBOX_ENABLED', True) else {'enabled': False}
    if provider != 'kubernetes':
        raise ValueError("Unknown sandbox deployment provider")
    if not settings.NEXENT_SANDBOX_ENABLED:
        return {'provider': provider, 'enabled': False}
    if not settings.IS_DEPLOYED_BY_KUBERNETES:
        raise ValueError("Kubernetes sandbox requires Kubernetes deployment identity")

    from runtime.execution.identity import PROCESS_EPOCH

    owner = SandboxOwner(
        settings.NEXENT_RUNTIME_DEPLOYMENT_ID, settings.NEXENT_RUNTIME_POD_NAMESPACE,
        settings.NEXENT_RUNTIME_POD_NAME, settings.NEXENT_RUNTIME_POD_UID,
        settings.NEXENT_RUNTIME_POD_IP, PROCESS_EPOCH,
    )
    profile = SystemSandboxProfile(
        settings.NEXENT_SANDBOX_DOCKER_IMAGE,
        workspace_volume=settings.NEXENT_SANDBOX_WORKSPACE_CLAIM,
        memory_limit_mb=settings.NEXENT_SANDBOX_MEMORY_LIMIT_MB,
        cpu_quota=settings.NEXENT_SANDBOX_CPU_QUOTA,
        network_disabled=settings.NEXENT_SANDBOX_NETWORK_DISABLED,
        restricted_network=settings.NEXENT_SANDBOX_NETWORK_MODE == 'restricted',
        container_workspace_root=settings.NEXENT_SANDBOX_CONTAINER_WORKSPACE_ROOT or '/mnt/nexent/workdir',
        execution_uid=settings.NEXENT_SANDBOX_EXECUTION_UID,
        execution_gid=settings.NEXENT_SANDBOX_EXECUTION_GID,
    )
    return {'provider': provider, 'owner': owner, 'system_profile': profile}
