# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Policy precedence and SDK validation at the backend configuration boundary."""

import pytest
from nexent.core.agents.sandbox.config import SandboxConfig, SandboxLevel, SandboxScope
from nexent.core.agents.sandbox_contracts import SandboxBackendUnavailableError
from runtime.adapters.nexent.sandbox import resolve_sandbox_config


def resolve(db_policy, env_policy):
    return resolve_sandbox_config(
        db_policy, env_policy, workspace_mode='legacy',
        container_workspace_root='', failure_policy='local',
    )


def test_explicit_local_database_policy_remains_available_for_online_deployment():
    config = resolve({'level': 'local'}, {'level': 'docker', 'scope': 'system', 'network_mode': 'enabled'})
    assert config.level == SandboxLevel.LOCAL
    assert config.scope == SandboxScope.SESSION


def test_partial_database_policy_uses_sdk_defaults_without_mixing_environment():
    config = resolve({'level': 'docker'}, {'level': 'docker', 'memory_limit_mb': 8192})
    assert config.memory_limit_mb == 2048


def test_no_policy_preserves_disabled_sandbox():
    assert resolve(None, None) is None


@pytest.mark.parametrize('policy', [{'level': 'invalid'}, {'failure_policy': 'invalid'}, [], 'docker'])
def test_invalid_database_policy_does_not_fall_back(policy):
    with pytest.raises((TypeError, ValueError)):
        resolve(policy, {'level': 'docker'})


def test_missing_workspace_fields_use_deployment_defaults():
    config = resolve_sandbox_config(
        {'level': 'docker'}, None, workspace_mode='bind', container_workspace_root='/mnt/work', failure_policy='error',
    )
    assert config.workspace_mode == 'bind'
    assert config.container_workspace_root == '/mnt/work'
    assert config.failure_policy == 'error'



@pytest.mark.parametrize(
    'requested,expected',
    [
        ({}, True),
        ({'network_mode': ' EnAbLeD '}, False),
        ({'network_mode': 'disabled'}, True),
        ({'network_disabled': False}, False),
        ({'network_mode': 'enabled', 'network_disabled': False}, False),
    ],
)
def test_sdk_accepts_canonical_modes_and_compatible_legacy_values(requested, expected):
    assert SandboxConfig.from_dict(requested).network_disabled is expected


@pytest.mark.parametrize('value', ['', ' ', 'disbaled', None, True, 1, []])
def test_sdk_rejects_invalid_explicit_network_mode(value):
    with pytest.raises(ValueError, match='network_mode'):
        SandboxConfig.from_dict({'network_mode': value})


@pytest.mark.parametrize('value', [None, 'false', 0, 1])
def test_sdk_rejects_non_boolean_legacy_value(value):
    with pytest.raises(ValueError, match='network_disabled'):
        SandboxConfig.from_dict({'network_disabled': value})
    with pytest.raises(ValueError, match='network_disabled'):
        SandboxConfig(network_disabled=value)


@pytest.mark.parametrize('mode', ['disabled', 'restricted'])
def test_sdk_rejects_conflicting_network_fields(mode):
    with pytest.raises(ValueError, match='conflict'):
        SandboxConfig.from_dict({'network_mode': mode, 'network_disabled': False})


def test_sdk_refuses_restricted_without_verified_data_plane():
    with pytest.raises(SandboxBackendUnavailableError, match='verified'):
        SandboxConfig.from_dict({'level': 'docker', 'network_mode': 'restricted'})


@pytest.mark.parametrize('scope', ['session', 'system'])
def test_agent_inherits_deployed_mode_and_scope(scope):
    config = resolve({'timeout_seconds': 8}, {'level': 'docker', 'scope': scope, 'network_mode': 'enabled'})
    assert config.level.value == 'docker'
    assert config.scope.value == scope
    assert config.network_disabled is False
    assert config.timeout_seconds == 8


@pytest.mark.parametrize('policy,field', [
    ({'network_mode': 'enabled'}, 'network_mode'),
    ({'network_mode': 'restricted'}, 'network_mode'),
    ({'level': 'local'}, 'level'),
    ({'level': 'wasm'}, 'level'),
    ({'enabled': False}, 'enabled'),
    ({'failure_policy': 'local'}, 'failure_policy'),
])
def test_offline_deployment_rejects_agent_relaxation(policy, field):
    with pytest.raises(ValueError, match=field):
        resolve(policy, {'level': 'docker', 'scope': 'session'})


@pytest.mark.parametrize('scope', ['system', 'session'])
def test_offline_deployment_uses_strict_failure_policy(scope):
    assert resolve(None, {'level': 'docker', 'scope': scope}).failure_policy == 'error'


def test_explicit_online_system_rejects_mismatching_agent_mode():
    with pytest.raises(ValueError, match='SYSTEM.*network_mode'):
        resolve({'network_disabled': True}, {'level': 'docker', 'scope': 'system', 'network_mode': 'enabled'})


def test_explicit_online_session_can_tighten_network_policy():
    config = resolve({'network_mode': 'disabled'}, {'level': 'docker', 'scope': 'session', 'network_mode': 'enabled'})
    assert config.network_disabled is True
    assert config.failure_policy == 'error'


@pytest.mark.parametrize('agent_policy', [None, {'level': 'docker'}, {'level': 'local'}])
def test_deployment_restricted_never_becomes_online_or_local(agent_policy):
    with pytest.raises((SandboxBackendUnavailableError, ValueError), match='verified|level'):
        resolve(agent_policy, {'level': 'docker', 'scope': 'system', 'network_mode': 'restricted'})


def test_restricted_deployment_policy_reaches_runtime_unchanged(monkeypatch):
    from contracts.constants import environment
    from runtime.adapters.nexent.sandbox import resolve_deployed_sandbox

    from infrastructure.sandbox_deployment import default_sandbox_policy

    monkeypatch.setattr(environment, 'NEXENT_SANDBOX_PROVIDER', 'docker')
    monkeypatch.setattr(environment, 'NEXENT_SANDBOX_DEFAULT_LEVEL', 'docker')
    monkeypatch.setattr(environment, 'NEXENT_SANDBOX_ENABLED', True)
    monkeypatch.setattr(environment, 'NEXENT_SANDBOX_NETWORK_MODE', 'restricted')
    policy = default_sandbox_policy()
    assert policy['network_mode'] == 'restricted'
    assert 'network_disabled' not in policy
    with pytest.raises(SandboxBackendUnavailableError, match='verified'):
        resolve_deployed_sandbox(None)


@pytest.mark.parametrize('scope', ['session', 'system'])
def test_verified_restricted_docker_deployment_keeps_container_and_error_policy(monkeypatch, mocker, scope):
    from contracts.constants import environment
    from runtime.adapters.nexent.sandbox import resolve_deployed_sandbox

    monkeypatch.setattr(environment, 'NEXENT_SANDBOX_PROVIDER', 'docker')
    monkeypatch.setattr(environment, 'NEXENT_SANDBOX_ENABLED', True)
    monkeypatch.setattr(environment, 'NEXENT_SANDBOX_DEFAULT_LEVEL', 'docker')
    monkeypatch.setattr(environment, 'NEXENT_SANDBOX_DEFAULT_SCOPE', scope)
    monkeypatch.setattr(environment, 'NEXENT_SANDBOX_NETWORK_MODE', 'restricted')
    monkeypatch.setattr(environment, 'NEXENT_SANDBOX_FAILURE_POLICY', 'local')
    binding = mocker.patch('runtime.sandbox_proxy_lifecycle.get_sandbox_proxy').return_value
    config = resolve_deployed_sandbox(None)
    assert config.level == SandboxLevel.DOCKER and config.scope.value == scope
    assert config.network_proxy is binding and config.network_disabled
    assert config.failure_policy == 'error'
    for policy in ({'level': 'local'}, {'enabled': False}, {'failure_policy': 'local'}):
        with pytest.raises(ValueError):
            resolve_deployed_sandbox(policy)


@pytest.mark.parametrize('provider,level,enabled', [
    ('docker', 'local', True), ('docker', 'kubernetes', True),
    ('docker', 'docker', False), ('kubernetes', 'kubernetes', False),
])
@pytest.mark.parametrize('policy', [None, {'level': 'local'}])
def test_restricted_deployment_rejects_missing_isolation_before_fallback(monkeypatch, provider, level, enabled, policy):
    from contracts.constants import environment
    from runtime.adapters.nexent.sandbox import resolve_deployed_sandbox
    from runtime.sandbox_proxy_lifecycle import start_sandbox_proxy

    monkeypatch.setattr(environment, 'NEXENT_SANDBOX_PROVIDER', provider)
    monkeypatch.setattr(environment, 'NEXENT_SANDBOX_DEFAULT_LEVEL', level)
    monkeypatch.setattr(environment, 'NEXENT_SANDBOX_ENABLED', enabled)
    monkeypatch.setattr(environment, 'NEXENT_SANDBOX_NETWORK_MODE', 'restricted')
    monkeypatch.setattr(environment, 'NEXENT_SANDBOX_RESTRICTED_VERIFIED', False)
    with pytest.raises(ValueError, match='restricted'):
        resolve_deployed_sandbox(policy)
    with pytest.raises(ValueError, match='restricted'):
        start_sandbox_proxy(None)
