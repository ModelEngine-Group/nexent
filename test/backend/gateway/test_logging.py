# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Gateway console and rotating file logging through the standalone launcher."""

import os
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[3]
APP_MESSAGE = "gateway application record"
ERROR_MESSAGE = "gateway server error record"
ACCESS_PATH = "/gateway-access-record"


def run_gateway_logging(log_dir, *, rotation=None, environment=None):
    # The launcher configures process-wide logging. Run it in an isolated
    # process and exercise Uvicorn's configuration without opening a listener.
    script = f"""
import logging
import sys
import time
from logging.handlers import TimedRotatingFileHandler

sys.path[:0] = sys.argv[1:3]
from backend.http import gateway_service

gateway_service.create_gateway_app = lambda **kwargs: object()

def run(app, **kwargs):
    gateway_service.uvicorn.Config(app, **kwargs)
    logging.getLogger("gateway").info({APP_MESSAGE!r})
    logging.getLogger("uvicorn.error").error({ERROR_MESSAGE!r})
    logging.getLogger("uvicorn.access").info(
        '%s - "%s %s HTTP/%s" %d', "127.0.0.1:10000", "GET", {ACCESS_PATH!r}, "1.1", 200,
    )
    if {rotation!r} == "size":
        handler = next(h for h in logging.getLogger().handlers if isinstance(h, TimedRotatingFileHandler))
        assert handler.when == "MIDNIGHT"
        assert handler.interval == 3 * 86400
        for index in range(10):
            logging.getLogger("gateway").info("rotation record %s %s", index, "x" * 100)
    elif {rotation!r} == "time":
        handler = next(h for h in logging.getLogger().handlers if isinstance(h, TimedRotatingFileHandler))
        handler.rolloverAt = int(time.time()) - 1
        logging.getLogger("gateway").info("record after midnight")

gateway_service.uvicorn.run = run
gateway_service.main()
"""
    env = {**os.environ, "GATEWAY_AUTH_ENABLED": "false", "GATEWAY_LOG_DIR": str(log_dir)}
    env.update(environment or {})
    result = subprocess.run(
        [sys.executable, "-I", "-c", script, str(ROOT), str(ROOT / "backend")],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    return result


def test_gateway_persists_app_access_and_error_logs_once(tmp_path):
    log_dir = tmp_path / "gateway"
    result = run_gateway_logging(log_dir)

    assert result.stdout.count(ACCESS_PATH) == 1
    assert result.stderr.count(APP_MESSAGE) == 1
    assert result.stderr.count(ERROR_MESSAGE) == 1
    persisted = (log_dir / "nexent_gateway.log").read_text(encoding="utf-8")
    for message in (APP_MESSAGE, ERROR_MESSAGE, ACCESS_PATH, "Starting Gateway"):
        assert persisted.count(message) == 1


def test_gateway_rotates_multiple_times_on_the_same_day_and_keeps_recent_logs(tmp_path):
    log_dir = tmp_path / "gateway"
    run_gateway_logging(log_dir, rotation="size", environment={
        "LOG_ROTATION_INTERVAL": "3", "LOG_MAX_BYTES": "256", "LOG_BACKUP_COUNT": "2",
    })

    backups = sorted(log_dir.glob("nexent_gateway.log.*"))
    assert len(backups) == 2
    assert backups[0].name.rsplit(".", 1)[0] == backups[1].name.rsplit(".", 1)[0]
    assert backups[0].read_text(encoding="utf-8") != backups[1].read_text(encoding="utf-8")
    assert not any("rotation record 0 " in p.read_text(encoding="utf-8") for p in backups)
    assert "rotation record 9" in (log_dir / "nexent_gateway.log").read_text(encoding="utf-8")


def test_gateway_rotates_at_midnight_with_size_disabled_and_prunes_legacy_backups(tmp_path):
    log_dir = tmp_path / "gateway"
    log_dir.mkdir()
    newest = log_dir / "nexent_gateway.log.1"
    oldest = log_dir / "nexent_gateway.log.2"
    newest.write_text("newer legacy backup", encoding="utf-8")
    oldest.write_text("older legacy backup", encoding="utf-8")
    unrelated = log_dir / "nexent_gateway.log.notes"
    unrelated.touch()

    run_gateway_logging(log_dir, rotation="time", environment={
        "LOG_ROTATION_INTERVAL": "1", "LOG_MAX_BYTES": "0", "LOG_BACKUP_COUNT": "2",
    })

    assert newest.read_text(encoding="utf-8") == "newer legacy backup"
    assert not oldest.exists()
    assert unrelated.exists()
    archived, = log_dir.glob("nexent_gateway.log.????-??-??.*")
    assert APP_MESSAGE in archived.read_text(encoding="utf-8")
    assert "record after midnight" in (log_dir / "nexent_gateway.log").read_text(encoding="utf-8")


def test_gateway_keeps_all_backups_across_restarts_with_zero_retention_limit(tmp_path):
    log_dir = tmp_path / "gateway"
    settings = {"LOG_ROTATION_INTERVAL": "3", "LOG_MAX_BYTES": "256", "LOG_BACKUP_COUNT": "0"}
    run_gateway_logging(log_dir, rotation="size", environment=settings)
    first_backups = {path: path.read_bytes() for path in log_dir.glob("nexent_gateway.log.*")}
    assert len(first_backups) > 2

    run_gateway_logging(log_dir, rotation="size", environment=settings)

    assert len(list(log_dir.glob("nexent_gateway.log.*"))) > len(first_backups)
    assert all(path.read_bytes() == content for path, content in first_backups.items())


@pytest.mark.parametrize("unusable", [False, True])
def test_gateway_keeps_console_logs_when_file_logging_is_unavailable(tmp_path, unusable):
    log_dir = ""
    if unusable:
        log_dir = tmp_path / "gateway"
        log_dir.touch()

    result = run_gateway_logging(log_dir)

    assert result.stdout.count(ACCESS_PATH) == 1
    assert result.stderr.count(APP_MESSAGE) == 1
    assert result.stderr.count(ERROR_MESSAGE) == 1
    assert ("Unable to initialize Gateway file logging" in result.stderr) is unusable
