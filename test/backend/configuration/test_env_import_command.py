# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""The environment import command must never block service startup."""

from unittest.mock import MagicMock, Mock


def _module():
    from deploy.common.bootstrap import import_env_system_config

    return import_env_system_config


def _database(session=None):
    database = Mock()
    context = MagicMock()
    context.__enter__.return_value = session if session is not None else Mock()
    context.__exit__.return_value = False
    database.session.return_value = context
    return database


def test_successful_import_reports_the_written_count(mocker, caplog):
    module = _module()
    mocker.patch.object(module, "configuration_database", _database())
    mocker.patch.object(
        module, "import_environment_values", return_value={"MAX_TENANT_COUNT": 500}
    )

    with caplog.at_level("INFO"):
        assert module.main() == 0
    assert "1 values written" in caplog.text


def test_database_failure_does_not_block_startup(mocker, caplog):
    module = _module()
    database = Mock()
    database.session.side_effect = RuntimeError(
        "postgres://user:secret@example.invalid"
    )
    mocker.patch.object(module, "configuration_database", database)
    mocker.patch.object(module, "DATABASE_WAIT_TIMEOUT_SECONDS", 0)
    importer = mocker.patch.object(module, "import_environment_values")

    with caplog.at_level("ERROR"):
        assert module.main() == 0
    assert "will retry on the next start" in caplog.text
    assert "secret" not in caplog.text
    assert "example.invalid" not in caplog.text
    importer.assert_not_called()


def test_validation_failure_does_not_block_startup(mocker, caplog):
    from infrastructure.system_configuration.catalog import ConfigurationValidationError

    module = _module()
    mocker.patch.object(module, "configuration_database", _database())
    mocker.patch.object(
        module,
        "import_environment_values",
        side_effect=ConfigurationValidationError(
            "MAX_TENANT_COUNT must be a positive integer"
        ),
    )

    with caplog.at_level("ERROR"):
        assert module.main() == 0
    assert "will retry on the next start" in caplog.text


def test_the_command_waits_for_a_database_that_is_not_ready_yet(mocker):
    """The import runs before the SQL runner, so it owns the readiness probe."""
    module = _module()
    database = Mock()
    context = MagicMock()
    context.__enter__.return_value = Mock()
    context.__exit__.return_value = False
    attempts = []

    def session_factory():
        attempts.append("connect")
        if len(attempts) < 3:
            raise RuntimeError("the database system is starting up")
        return context

    database.session.side_effect = session_factory
    mocker.patch.object(module, "configuration_database", database)
    mocker.patch.object(module, "DATABASE_RETRY_INTERVAL_SECONDS", 0)
    importer = mocker.patch.object(module, "import_environment_values", return_value={})

    assert module.main() == 0
    assert len(attempts) == 4
    importer.assert_called_once()


def test_the_readiness_probe_gives_up_at_its_own_timeout(mocker):
    module = _module()
    database = Mock()
    database.session.side_effect = RuntimeError("connection refused")
    mocker.patch.object(module, "configuration_database", database)
    mocker.patch.object(module, "DATABASE_WAIT_TIMEOUT_SECONDS", 0)
    sleep = mocker.patch.object(module.time, "sleep")

    assert module.main() == 0
    assert database.session.call_count == 1
    sleep.assert_not_called()


def test_the_import_runs_under_a_wall_clock_deadline(mocker):
    module = _module()
    timer = mocker.patch.object(module.threading, "Timer")
    mocker.patch.object(module, "configuration_database", _database())
    mocker.patch.object(module, "import_environment_values", return_value={})

    assert module.main() == 0
    assert timer.call_args.args[0] == (
        module.DATABASE_WAIT_TIMEOUT_SECONDS + module.IMPORT_DEADLINE_SECONDS
    )
    assert timer.call_args.args[1] is module._leave_on_deadline
    assert timer.return_value.daemon is True
    timer.return_value.start.assert_called_once_with()
    timer.return_value.cancel.assert_called_once_with()


def test_the_deadline_covers_the_readiness_wait_as_well():
    module = _module()

    assert module.DATABASE_WAIT_TIMEOUT_SECONDS > 0
    assert module.IMPORT_DEADLINE_SECONDS > 0


def test_the_deadline_leaves_immediately_instead_of_unwinding(mocker, caplog):
    """A frozen database must not keep the launcher waiting on a rollback."""
    module = _module()
    leave = mocker.patch.object(module.os, "_exit")

    with caplog.at_level("ERROR"):
        module._leave_on_deadline()

    leave.assert_called_once_with(0)
    assert "exceeded its deadline" in caplog.text
