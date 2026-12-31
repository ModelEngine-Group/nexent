# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Deployment network configuration starts in a fresh application process."""

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize('raw,expected', [
    (None, 'disabled'), (' DISABLED ', 'disabled'), ('enabled', 'enabled'), ('Restricted', 'restricted'),
    ('', None), (' ', None), ('disbaled', None),
])
def test_sandbox_network_environment(raw, expected, tmp_path):
    backend = Path(__file__).resolve().parents[3] / 'backend'
    env = {**os.environ, 'PYTHONPATH': str(backend), 'PYTHON_DOTENV_DISABLED': '1'}
    if raw is None:
        env.pop('NEXENT_SANDBOX_NETWORK', None)
    else:
        env['NEXENT_SANDBOX_NETWORK'] = raw
    read_mode = (
        'from contracts.constants.environment import NEXENT_SANDBOX_NETWORK_MODE; '
        'print(NEXENT_SANDBOX_NETWORK_MODE)'
    )
    result = subprocess.run(
        [sys.executable, '-c', read_mode],
        env=env, cwd=tmp_path, check=False, capture_output=True, text=True, timeout=20,
    )
    if expected is None:
        assert result.returncode != 0
        assert 'NEXENT_SANDBOX_NETWORK must be' in result.stderr
    else:
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == expected
