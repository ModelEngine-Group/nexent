# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""An isolated deployment project for wrapper and CI upgrade tests."""

import os
from pathlib import Path
import shutil

REPO = Path(__file__).resolve().parents[3]


def create_upgrade_project(tmp_path):
    root = tmp_path / "target"
    (root / "deploy/common").mkdir(parents=True)
    for name in ("deploy.sh", "VERSION", "deploy/common/common.sh", "deploy/common/upgrade.sh",
                 "deploy/common/upgrade_lock.py"):
        if (REPO / name).is_file():
            shutil.copy2(REPO / name, root / name)
    # The recovery adapter has its own daemon and storage fixtures.
    (root / "deploy/common/rollback.py").write_text(
        "import sys\nassert sys.argv[1] in ('capture', 'complete')\n"
    )
    (root / "deploy/env").mkdir()
    (root / "deploy/env/.env").write_text("ROOT_DIR=../data\n")
    (root / "deploy/env/.env.example").write_text("NEW_SETTING=enabled\n")
    (root / "deploy/docker/compose").mkdir(parents=True)
    (root / "deploy/docker/data").mkdir()
    (tmp_path / "nexent").mkdir()
    (root / "deploy/docker/deploy.options").write_text("original\n")
    (root / "deploy/docker/backup.sh").write_text(
        'echo backup >> "$TRACE"\n'
        'test -r "$NEXENT_BACKUP_ENV_FILE" || exit 2\n'
        'exit "${FAIL_BACKUP:-0}"\n'
    )
    (root / "deploy/deploy.sh").write_text(
        'if [ -z "${NEXENT_UPGRADE_DIR:-}" ]; then echo install >> "$TRACE"; exit 0; fi\n'
        'echo deploy >> "$TRACE"\n'
        'source "$PWD/deploy/common/common.sh"\n'
        'DEPLOY_ROOT="$PWD/deploy"; source "$PWD/deploy/common/upgrade.sh"\n'
        'upgrade_backup docker || exit 1\n'
        'echo application >> "$TRACE"\n'
    )
    fake = tmp_path / "docker"
    fake.write_text(r'''#!/bin/bash
case "$*" in
  "ps -a --format "*) [ "${PS_ERROR:-}" != yes ] || exit 2; echo "${CONTAINERS-nexent-config nexent}" ;;
  "volume ls "*) echo "${VOLUMES:-}" ;;
  *State.Status*)
    [ "${INSPECT_ERROR:-}" != yes ] || exit 2
    state="${CONFIG_STATE-running:healthy}"
    case "$*" in
      *State.Health*) echo "$state" ;;
      *) echo "${state%%:*}" ;;
    esac ;;
  *Running*) echo true ;;
  *Config.Image*) [ "${IMAGE_ERROR:-}" != yes ] || exit 2; echo "${MANAGER_IMAGE-old-image}" ;;
  create*|rm*) echo "unexpected container operation" >> "$TRACE"; exit 1 ;;
  *) echo old-image ;;
esac
''')
    fake.chmod(0o755)
    trace = tmp_path / "trace"
    trace.touch()
    env = dict(os.environ, HOME=str(tmp_path), PATH=f"{tmp_path}:{root}:{os.environ['PATH']}", TRACE=str(trace))
    return root, env, trace
