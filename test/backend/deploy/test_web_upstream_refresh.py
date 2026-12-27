# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Check when the Web upstream refresh reloads Nginx after an upstream address change."""

import os
from pathlib import Path
import subprocess
import sys

import pytest


REFRESH = Path(__file__).resolve().parents[3] / "deploy/images/dockerfiles/web/refresh-upstreams.sh"
GATEWAY_ADDRESS = "172.18.0.5"
MINIO_ADDRESS = "172.18.0.2"
RESOLVED = f"nexent-gateway={GATEWAY_ADDRESS},\nnexent-minio={MINIO_ADDRESS},\n"


@pytest.fixture
def fake_bin(tmp_path, monkeypatch):
    """Answer name resolution locally and record whether a reload was requested."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    reload_marker = tmp_path / "reloaded"

    getent = bin_dir / "getent"
    getent.write_text(f"""#!{sys.executable}
import sys

addresses = {{"nexent-gateway": "{GATEWAY_ADDRESS}", "nexent-minio": "{MINIO_ADDRESS}"}}
host = sys.argv[-1]
if host in addresses:
    print(f"{{addresses[host]}}        {{host}}  {{host}}")
else:
    sys.exit(2)
""")
    nginx = bin_dir / "nginx"
    nginx.write_text(f"""#!{sys.executable}
from pathlib import Path
import os
import sys

if sys.argv[1:] == ["-s", "reload"]:
    Path(os.environ["RELOAD_MARKER"]).write_text("reloaded")
""")
    for script in (getent, nginx):
        script.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ.get("PATH", os.defpath))
    monkeypatch.setenv("RELOAD_MARKER", str(reload_marker))
    return reload_marker


def _sh_path(path):
    """Give the shell a POSIX path: a Windows drive prefix is not a shell path."""
    text = str(path).replace("\\", "/")
    if len(text) > 1 and text[1] == ":":
        return f"/{text[0].lower()}{text[2:]}"
    return text


def _run(runtime):
    """Run the refresh script against a runtime directory holding its state file."""
    return subprocess.run(
        ["sh", _sh_path(REFRESH)], text=True, capture_output=True, check=True,
        env={**os.environ, "NEXENT_WEB_UPSTREAM_STATE_DIR": _sh_path(runtime)},
    )


def test_first_run_reloads_and_records_the_resolved_addresses(tmp_path, fake_bin):
    """With no recorded addresses the first run reloads so a stale startup address is replaced."""
    runtime = tmp_path / "run"
    runtime.mkdir()

    result = _run(runtime)

    assert fake_bin.exists()
    assert "nginx reloaded" in result.stdout
    assert (runtime / "upstream-addresses").read_bytes() == RESOLVED.encode()


def test_unchanged_addresses_do_not_reload(tmp_path, fake_bin):
    """A steady deployment must not reload Nginx on every scheduled run."""
    runtime = tmp_path / "run"
    runtime.mkdir()
    (runtime / "upstream-addresses").write_bytes(RESOLVED.encode())

    result = _run(runtime)

    assert not fake_bin.exists()
    assert result.stdout == ""


def test_a_changed_address_reloads_and_updates_the_record(tmp_path, fake_bin):
    """A recreated upstream container is picked up and becomes the new recorded state."""
    runtime = tmp_path / "run"
    runtime.mkdir()
    (runtime / "upstream-addresses").write_text(
        "nexent-gateway=172.18.0.99,\nnexent-minio=172.18.0.98,\n"
    )

    result = _run(runtime)

    assert fake_bin.exists()
    assert "nginx reloaded" in result.stdout
    assert (runtime / "upstream-addresses").read_bytes() == RESOLVED.encode()


def test_a_failed_reload_keeps_the_previous_record_for_the_next_run(tmp_path, fake_bin, monkeypatch):
    """A refused reload must not be recorded as applied, so the next run retries."""
    runtime = tmp_path / "run"
    runtime.mkdir()
    (runtime / "upstream-addresses").write_text("nexent-gateway=172.18.0.99,\n")
    nginx = Path(os.environ["PATH"].split(os.pathsep)[0]) / "nginx"
    nginx.write_text(f"""#!{sys.executable}
import sys

if sys.argv[1:] == ["-t"]:
    sys.exit(1)
""")
    nginx.chmod(0o755)

    result = _run(runtime)

    assert not fake_bin.exists()
    assert result.stdout == ""
    assert (runtime / "upstream-addresses").read_text() == "nexent-gateway=172.18.0.99,\n"
    assert not (runtime / "upstream-addresses.tmp").exists()


def test_no_temporary_file_is_left_behind(tmp_path, fake_bin):
    """The candidate file is consumed or removed on every path."""
    runtime = tmp_path / "run"
    runtime.mkdir()

    _run(runtime)
    assert not (runtime / "upstream-addresses.tmp").exists()

    fake_bin.unlink()
    _run(runtime)
    assert not (runtime / "upstream-addresses.tmp").exists()