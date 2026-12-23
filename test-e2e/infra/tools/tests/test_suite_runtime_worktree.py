# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Deployment leases resolve real Git worktree metadata and preserve ownership."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from suite_runtime import _deployment_lock_path, deployment_lock, deployment_lock_owned


def test_worktree_uses_common_git_lock_without_creating_a_directory_over_git_file(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    common = tmp_path / "common"
    metadata = common / "worktrees" / "repo"
    metadata.mkdir(parents=True)
    (metadata / "commondir").write_text("../..")
    (repo / ".git").write_text("gitdir: " + str(metadata))
    assert _deployment_lock_path(repo) == common / "nexent-e2e-deployment.lock"
    with deployment_lock(repo):
        assert deployment_lock_owned(repo)
        with deployment_lock(repo):
            assert deployment_lock_owned(repo)
    assert not deployment_lock_owned(repo)
    assert (repo / ".git").is_file()


def test_normal_checkout_keeps_existing_lock_location(tmp_path):
    assert _deployment_lock_path(tmp_path) == tmp_path / ".git/nexent-e2e-deployment.lock"


def test_invalid_git_pointer_fails_without_creating_lease(tmp_path):
    (tmp_path / ".git").write_text("invalid")
    with pytest.raises(RuntimeError, match="Invalid worktree"):
        with deployment_lock(tmp_path):
            pytest.fail("Invalid metadata acquired a lock")
