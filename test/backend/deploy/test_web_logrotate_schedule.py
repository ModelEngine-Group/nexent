# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Check when the Web log rotation schedule forces a calendar-based rotation."""

import os
from pathlib import Path
import subprocess
import sys

import pytest


SCHEDULE = Path(__file__).resolve().parents[3] / "deploy/images/dockerfiles/web/rotate-logs.sh"


@pytest.mark.parametrize(("last_rotation", "force"), [
    (None, False),
    ("2026-3-9-0:0:0", False),
    ("2026-3-7-1:0:0", False),
    ("2026-3-6-23:59:59", True),
    ("2026-3-5-23:59:59", True),
])
@pytest.mark.parametrize("suffix", ["", "_error", "_crond"], ids=["access", "error", "crond"])
def test_rotation_becomes_due_on_the_configured_local_midnight(tmp_path, monkeypatch, last_rotation, force, suffix):
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_date = fake_bin / "date"
    fake_date.write_text(f"""#!{sys.executable}
from datetime import datetime, timezone
import os
import sys

if sys.argv[1:] == ["+%Y-%m-%d"]:
    print("2026-03-09")
else:
    assert os.environ["TZ"] == "UTC"
    date = datetime.strptime(sys.argv[4], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    print(int(date.timestamp()))
""")
    fake_logrotate = fake_bin / "logrotate"
    fake_logrotate.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    fake_date.chmod(0o755)
    fake_logrotate.chmod(0o755)
    monkeypatch.setenv("PATH", str(fake_bin) + os.pathsep + os.environ.get("PATH", os.defpath))
    monkeypatch.setenv("TZ", "America/New_York")

    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    state = log_dir / f".logrotate{suffix}.status"
    other_suffix = "" if suffix else "_error"
    (log_dir / f".logrotate{other_suffix}.status").write_text(
        f'logrotate state -- version 2\n"{log_dir}/nexent_web{other_suffix}.log" 2026-2-28-0:0:0\n',
    )
    if last_rotation:
        state.write_text('logrotate state -- version 2\n'
                         f'"{log_dir}/another.log" 2026-2-28-0:0:0\n'
                         f'"{log_dir}/nexent_web{suffix}.log" {last_rotation}\n')
    args = ["sh", str(SCHEDULE), "3", str(log_dir)]
    if suffix:
        args.append(suffix)
    result = subprocess.run(args, text=True, capture_output=True, check=True)
    expected = ["--state", str(state), f"/run/nexent-web/logrotate{suffix}.conf"]
    assert result.stdout.splitlines() == (["--force"] + expected if force else expected)
