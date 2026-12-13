# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Gateway console and rotating file logging through the standalone launcher."""

import logging
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from logging.handlers import BufferingHandler, TimedRotatingFileHandler
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.http import gateway_service
from gateway import access_log
from gateway.configuration import GatewaySettings


ROOT = Path(__file__).resolve().parents[3]
APP_MESSAGE = "gateway application record"
ERROR_MESSAGE = "gateway server error record"
ACCESS_PATH = "/api/user/cas/callback"


@pytest.mark.parametrize("request_id,expected", [
    (b"relay-42", "relay-42"),
    (b"", "e" * 32),
    (b"x" * 65, "e" * 32),
    (b"contains whitespace", "e" * 32),
])
def test_access_context_accepts_only_safe_request_ids(mocker, request_id, expected):
    mocker.patch.object(access_log, "monotonic", return_value=10.0)
    random_id = mocker.patch.object(access_log, "uuid4", return_value=SimpleNamespace(hex="e" * 32))

    assert access_log.request_context(ACCESS_PATH, {b"x-request-id": request_id}) == (ACCESS_PATH, expected, 10.0)
    assert random_id.called is (expected != "relay-42")


@pytest.mark.parametrize("logger,template,args", [
    ("uvicorn.access", '%s - "%s %s HTTP/%s" %d', ("client", "GET", "/raw?token=sample", "1.1", 200)),
    ("uvicorn.error", '%s - "WebSocket %s" [accepted]', ("client", "/raw?token=sample")),
])
@pytest.mark.parametrize("matched", [False, True])
def test_access_filter_replaces_raw_targets_in_http_and_websocket_logs(mocker, logger, template, args, matched):
    record = logging.LogRecord(logger, logging.INFO, __file__, 1, template, args, None)
    mocker.patch.object(access_log, "monotonic", return_value=10.125)
    context = (ACCESS_PATH, "relay-42", 10.0) if matched else None
    token = access_log.request_log_context.set(context)
    try:
        assert access_log.GatewayAccessFilter().filter(record)
    finally:
        access_log.request_log_context.reset(token)

    message = record.getMessage()
    assert "/raw" not in message and "token=sample" not in message
    if matched:
        assert ACCESS_PATH in message
        assert message.endswith(" request_id=relay-42 elapsed_ms=125")
        assert (record.gateway_request_id, record.gateway_elapsed_ms) == ("relay-42", "125")
    else:
        assert "/[unregistered]" in message and "request_id=" not in message
        assert (record.gateway_request_id, record.gateway_elapsed_ms) == ("-", "-")


def test_access_filter_leaves_non_access_messages_unchanged():
    record = logging.LogRecord("uvicorn.error", logging.INFO, __file__, 1, "Worker %s started", ("one",), None)

    assert access_log.GatewayAccessFilter().filter(record)
    assert record.getMessage() == "Worker one started"
    assert not hasattr(record, "gateway_request_id")


def test_gateway_persists_app_access_and_error_logs_once(tmp_path):
    # The launcher configures process-wide logging. Run it in an isolated
    # process and exercise Uvicorn's configuration without opening a listener.
    log_dir = tmp_path / "gateway"
    script = f"""
import logging
import sys

sys.path[:0] = sys.argv[1:3]
from backend.http import gateway_service
from gateway.access_log import request_context, request_log_context

gateway_service.create_gateway_app = lambda **kwargs: object()

def run(app, **kwargs):
    gateway_service.uvicorn.Config(app, **kwargs)
    logging.getLogger("gateway").info({APP_MESSAGE!r})
    logging.getLogger("uvicorn.error").error({ERROR_MESSAGE!r})
    request_log_context.set(request_context({ACCESS_PATH!r}, {{b"x-request-id": b"test-request-id"}}))
    logging.getLogger("uvicorn.access").info(
        '%s - "%s %s HTTP/%s" %d', "127.0.0.1:10000", "GET", {ACCESS_PATH!r} + "?ticket=secret-ticket", "1.1", 200,
    )
    logging.getLogger("uvicorn.error").info('%s - "WebSocket %s" [accepted]', "client", "/voice?token=voice-secret")
    logging.getLogger("httpx").info("HTTP GET https://upstream/api?ticket=httpx-secret")

gateway_service.uvicorn.run = run
gateway_service.main()
"""
    env = {**os.environ, "GATEWAY_AUTH_ENABLED": "false", "GATEWAY_LOG_DIR": str(log_dir)}
    result = subprocess.run(
        [sys.executable, "-I", "-c", script, str(ROOT), str(ROOT / "backend")],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr

    assert result.stdout.count(ACCESS_PATH) == 1 and "request_id=test-request-id" in result.stdout
    assert result.stderr.count(APP_MESSAGE) == 1
    assert result.stderr.count(ERROR_MESSAGE) == 1
    persisted = (log_dir / "nexent_gateway.log").read_text(encoding="utf-8")
    for message in (APP_MESSAGE, ERROR_MESSAGE, "Starting Gateway"):
        assert persisted.count(message) == 1
    for secret in ("secret-ticket", "voice-secret", "httpx-secret"):
        assert secret not in result.stdout + result.stderr + persisted
    assert persisted.count(ACCESS_PATH) == 2
    assert "request_id=test-request-id" in persisted


@pytest.fixture
def gateway_loggers(monkeypatch):
    @contextmanager
    def configure(log_dir, **options):
        # Use real handlers on private loggers without reconfiguring pytest's root logger.
        root = logging.Logger("root", logging.INFO)
        app = logging.Logger("gateway", logging.INFO)
        app.parent = root
        console = BufferingHandler(100)
        root.addHandler(console)
        loggers = {
            None: root,
            "gateway": app,
            "uvicorn": logging.Logger("uvicorn", logging.INFO),
            "uvicorn.access": logging.Logger("uvicorn.access", logging.INFO),
        }
        with monkeypatch.context() as patch:
            patch.setattr(gateway_service, "logging", SimpleNamespace(
                config=SimpleNamespace(dictConfig=lambda config: None),
                getLogger=loggers.__getitem__,
                Formatter=logging.Formatter,
            ))
            try:
                gateway_service.configure_logging(GatewaySettings(log_dir=str(log_dir), **options))
                handler = next((h for h in root.handlers if isinstance(h, TimedRotatingFileHandler)), None)
                yield app, handler, console
            finally:
                for handler in {h for logger in loggers.values() for h in logger.handlers}:
                    handler.close()

    return configure


def write_size_rotations(logger):
    for index in range(10):
        logger.info("rotation record %s %s", index, "x" * 100)


def test_gateway_rotates_multiple_times_on_the_same_day_and_keeps_recent_logs(tmp_path, gateway_loggers):
    log_dir = tmp_path / "gateway"
    with gateway_loggers(log_dir, log_rotation_interval=3, log_max_bytes=256, log_backup_count=2) as (app, handler, _):
        assert handler.when == "MIDNIGHT"
        assert handler.interval == 3 * 86400
        write_size_rotations(app)

    backups = sorted(log_dir.glob("nexent_gateway.log.*"))
    assert len(backups) == 2
    assert backups[0].name.rsplit(".", 1)[0] == backups[1].name.rsplit(".", 1)[0]
    assert backups[0].read_text(encoding="utf-8") != backups[1].read_text(encoding="utf-8")
    assert not any("rotation record 0 " in p.read_text(encoding="utf-8") for p in backups)
    assert "rotation record 9" in (log_dir / "nexent_gateway.log").read_text(encoding="utf-8")


def test_gateway_rotates_at_midnight_with_size_disabled_and_prunes_legacy_backups(tmp_path, gateway_loggers):
    log_dir = tmp_path / "gateway"
    log_dir.mkdir()
    newest = log_dir / "nexent_gateway.log.1"
    oldest = log_dir / "nexent_gateway.log.2"
    newest.write_text("newer legacy backup", encoding="utf-8")
    oldest.write_text("older legacy backup", encoding="utf-8")
    unrelated = log_dir / "nexent_gateway.log.notes"
    unrelated.touch()
    archive_directory = log_dir / "nexent_gateway.log.3"
    archive_directory.mkdir()

    with gateway_loggers(log_dir, log_max_bytes=0, log_backup_count=2) as (app, handler, _):
        app.info(APP_MESSAGE)
        handler.rolloverAt = int(time.time()) - 1
        app.info("record after midnight")

    assert newest.read_text(encoding="utf-8") == "newer legacy backup"
    assert not oldest.exists()
    assert unrelated.exists()
    assert archive_directory.is_dir()
    archived, = log_dir.glob("nexent_gateway.log.????-??-??.*")
    assert APP_MESSAGE in archived.read_text(encoding="utf-8")
    assert "record after midnight" in (log_dir / "nexent_gateway.log").read_text(encoding="utf-8")


def test_gateway_keeps_all_backups_across_restarts_with_zero_retention_limit(tmp_path, gateway_loggers):
    log_dir = tmp_path / "gateway"
    settings = {"log_max_bytes": 256, "log_backup_count": 0}
    with gateway_loggers(log_dir, **settings) as (app, handler, _):
        write_size_rotations(app)
        assert handler.getFilesToDelete() == []
    first_backups = {path: path.read_bytes() for path in log_dir.glob("nexent_gateway.log.*")}
    assert len(first_backups) > 2

    with gateway_loggers(log_dir, **settings) as (app, _, _):
        write_size_rotations(app)

    assert len(list(log_dir.glob("nexent_gateway.log.*"))) > len(first_backups)
    assert all(path.read_bytes() == content for path, content in first_backups.items())


@pytest.mark.parametrize("unusable", [False, True])
def test_gateway_keeps_console_logs_when_file_logging_is_unavailable(tmp_path, gateway_loggers, unusable):
    log_dir = ""
    if unusable:
        log_dir = tmp_path / "gateway"
        log_dir.touch()

    with gateway_loggers(log_dir) as (app, handler, console):
        assert handler is None
        app.info(APP_MESSAGE)
        messages = [record.getMessage() for record in console.buffer]
        assert messages.count(APP_MESSAGE) == 1
        assert any("Unable to initialize Gateway file logging" in message for message in messages) is unusable
