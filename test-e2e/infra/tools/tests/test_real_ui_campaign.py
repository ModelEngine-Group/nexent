# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Campaign-owned real UI setup, resume and teardown."""

import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import deployment_exceptions as modes
import real_ui_campaign as ui


def test_setup_is_scoped_to_local_phase(tmp_path):
    env = {"NEXENT_TEST_HOME": str(tmp_path), "NEXENT_CORE_CAMPAIGN": str(tmp_path)}
    paths = []
    for phase in ("local", "jiuwen", "restore-local"):
        child = dict(env, NEXENT_CORE_PHASE=phase)
        commands = ui.ui_commands(tmp_path, child)
        assert [command[2] for command in commands] == (["setup"] if phase == "local" else [])
        paths.append(child[ui.CONFIG])
    assert len(set(paths)) == 1
    assert ui.CONFIG not in env
    assert ui.ui_commands(tmp_path, {}) == []


def test_override_is_never_created_or_deleted(tmp_path):
    original = tmp_path / "manual.json"
    original.write_text("{}")
    env = {"NEXENT_CORE_CAMPAIGN": str(tmp_path), "NEXENT_CORE_PHASE": "local", ui.CONFIG: str(original)}
    assert ui.ui_commands(tmp_path, env) == []
    assert env[ui.CONFIG] == str(original)
    with patch.object(modes, "logged", return_value=0) as logged:
        assert not modes.cleanup_core_resources(tmp_path, {ui.CASE}, tmp_path, env, 30)
    assert logged.call_count == 1
    assert original.is_file()


@pytest.mark.parametrize("codes,failed", [([0, 0], False), ([0, 1], True), ([1], True)])
def test_cleanup_runs_after_clone_and_preserves_failed_state(tmp_path, codes, failed):
    state = tmp_path / "core-state/real-ui-source/files.json"
    state.parent.mkdir(parents=True)
    state.write_text('{"child": 42}')
    env = {"NEXENT_TEST_HOME": str(tmp_path)}
    with patch.object(modes, "logged", side_effect=codes) as logged:
        result = modes.cleanup_core_resources(tmp_path, {ui.CASE}, tmp_path, env, 30)
    assert result == ({ui.CASE} if failed else set())
    assert logged.call_args_list[0].args[0][:2] == ["docker", "exec"]
    assert logged.call_count == len(codes)
    if len(codes) == 2:
        assert logged.call_args_list[-1].args[0][2] == "cleanup"


def test_restore_on_recreated_management(tmp_path):
    state = tmp_path / "core-state/real-ui-clone.json"
    state.parent.mkdir()
    state.write_text("{}")
    with patch.object(ui.subprocess, "run") as run:
        ui.restore_clone(tmp_path, tmp_path)
    assert run.call_args.args[0] == ["docker", "cp", str(state), "nexent-management:" + ui.clone_path(tmp_path) + ".json"]
