# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Policy precedence and SDK validation at the backend configuration boundary."""

import pytest
from runtime.adapters.nexent.sandbox import resolve_sandbox_config
from nexent.core.agents.sandbox.config import SandboxLevel, SandboxScope


def resolve(db_policy, env_policy):
    return resolve_sandbox_config(
        db_policy, env_policy, workspace_mode='legacy',
        container_workspace_root='', failure_policy='local',
    )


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
