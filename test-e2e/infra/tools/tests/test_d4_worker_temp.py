# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Check Chromium scratch isolation and evidence retention for Linux D4 workers."""

import os
from pathlib import Path
import stat
import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import suite


pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux Chromium uses pathname sockets")


@pytest.mark.parametrize("raises", [False, True])
def test_direct_d4_worker_cleans_browser_temp_and_keeps_evidence(tmp_path, monkeypatch, raises):
    result_dir = tmp_path / ("deep-evidence-" * 12) / "cases" / "d4"
    observed = []

    def run_one(_record, _repo, _home, env, *, result_dir, enforce_timeout):
        temporary = Path(env["TMPDIR"])
        observed.append(temporary)
        assert env["TMPDIR"] == env["TEMP"] == env["TMP"]
        assert env["RESULT_DIR"] == str(result_dir)
        assert temporary.parent == Path("/tmp")
        assert stat.S_IMODE(temporary.stat().st_mode) == 0o700
        (temporary / "chromium-state").touch()
        (result_dir / "screenshot.png").write_bytes(b"evidence")
        if raises:
            raise RuntimeError("browser failed")
        return "", "PASS", result_dir

    monkeypatch.delenv(suite.D4_WORKER_TEMP_ENV, raising=False)
    monkeypatch.setattr(suite, "machine_environment", lambda *_: {"TMPDIR": str(result_dir)})
    monkeypatch.setattr(suite, "run_one", run_one)
    record = {"stage": "D4", "case_id": "d4", "execution": {"preparation": {"families": []}}}
    with patch.dict(os.environ):
        assert suite.worker(tmp_path, tmp_path, record, result_dir, {"case_timeout_seconds": 30}) == int(raises)

    [temporary] = observed
    assert not temporary.exists()
    assert (result_dir / "screenshot.png").read_bytes() == b"evidence"
    assert (result_dir / "receipt.json").is_file()


def test_d4_wave_reclaims_distinct_temporaries_even_after_worker_timeout(tmp_path, monkeypatch):
    records = [{"stage": "D4", "case_id": name} for name in ("pass", "timeout")]
    evidence = tmp_path / ("deep-evidence-" * 12)
    evidence.mkdir()

    def command(record, _home, directory, _settings):
        name = record["case_id"]
        log = directory / name
        script = (
            "import os, pathlib, time\n"
            f"temp = pathlib.Path(os.environ[{suite.D4_WORKER_TEMP_ENV!r}])\n"
            "(temp / 'chromium-state').touch()\n"
        )
        if name == "timeout":
            detached = (
                "import os, pathlib, time\n"
                "root = pathlib.Path(os.environ['TMPDIR'])\n"
                "while True:\n"
                "    root.mkdir(exist_ok=True)\n"
                "    (root / 'late-write').touch()\n"
                "    time.sleep(0.01)\n"
            )
            script += (
                "import subprocess, sys\n"
                f"child = subprocess.Popen([sys.executable, '-c', {detached!r}], start_new_session=True,\n"
                "                         env=dict(os.environ, TMPDIR=str(temp)))\n"
                "pathlib.Path('detached.pid').write_text(str(child.pid))\n"
                "while not (temp / 'late-write').exists():\n"
                "    time.sleep(0.01)\n"
            )
        script += (
            "print(temp, flush=True)\n"
            "peers = [pathlib.Path(name) for name in ('pass', 'timeout')]\n"
            "while not all(path.is_file() and path.stat().st_size for path in peers):\n"
            "    time.sleep(0.01)\n"
        )
        if name == "timeout":
            script += "time.sleep(30)\n"
        return [sys.executable, "-c", script], log, 1 if name == "timeout" else 8

    monkeypatch.setattr(suite, "case_worker_command", command)
    env = dict(os.environ, TMPDIR=str(evidence))
    results, interrupted = suite.run_case_wave(records, evidence, tmp_path, evidence, {}, env)

    assert not interrupted
    assert {name: result[0] for name, result in results.items()} == {"pass": 0, "timeout": 124}
    temporary_paths = [Path((evidence / record["case_id"]).read_text().strip()) for record in records]
    assert len(set(temporary_paths)) == len(records)
    for temporary in temporary_paths:
        assert temporary.parent == Path("/tmp")
        assert len(os.fsencode(temporary / "org.chromium.Chromium.gGMJ9k/SingletonSocket")) < 108
        assert not temporary.exists()
    pid = (evidence / "detached.pid").read_text()
    process_stat = Path(f"/proc/{pid}/stat")
    try:
        assert process_stat.read_text().split(") ", 1)[1][0] == "Z"
    except FileNotFoundError:
        pass
    assert env["TMPDIR"] == str(evidence)
