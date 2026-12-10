# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""The environment import command must never block service startup."""

from unittest.mock import Mock


def _main():
    from backend.management.cli.import_env_system_config import main

    return main


def test_successful_import_reports_the_written_count(mocker, caplog):
    session = Mock()
    database = Mock()
    database.session.return_value.__enter__ = Mock(return_value=session)
    database.session.return_value.__exit__ = Mock(return_value=False)
    mocker.patch(
        "backend.management.cli.import_env_system_config.configuration_database",
        database,
    )
    mocker.patch(
        "backend.management.cli.import_env_system_config.import_environment_values",
        return_value={"MAX_TENANT_COUNT": 500},
    )

    with caplog.at_level("INFO"):
        assert _main()() == 0
    assert "1 values written" in caplog.text


def test_database_failure_does_not_block_startup(mocker, caplog):
    database = Mock()
    database.session.side_effect = RuntimeError("postgres://user:secret@example.invalid")
    mocker.patch(
        "backend.management.cli.import_env_system_config.configuration_database",
        database,
    )

    with caplog.at_level("ERROR"):
        assert _main()() == 0
    assert "will retry on the next start" in caplog.text
    assert "secret" not in caplog.text
    assert "example.invalid" not in caplog.text


def test_validation_failure_does_not_block_startup(mocker, caplog):
    from infrastructure.system_configuration.catalog import ConfigurationValidationError

    database = Mock()
    database.session.return_value.__enter__ = Mock(return_value=Mock())
    database.session.return_value.__exit__ = Mock(return_value=False)
    mocker.patch(
        "backend.management.cli.import_env_system_config.configuration_database",
        database,
    )
    mocker.patch(
        "backend.management.cli.import_env_system_config.import_environment_values",
        side_effect=ConfigurationValidationError("MAX_TENANT_COUNT must be a positive integer"),
    )

    with caplog.at_level("ERROR"):
        assert _main()() == 0
    assert "will retry on the next start" in caplog.text


def test_the_import_runs_under_a_wall_clock_deadline(mocker):
    from backend.management.cli import import_env_system_config

    timer = mocker.patch.object(import_env_system_config.threading, "Timer")
    database = Mock()
    database.session.return_value.__enter__ = Mock(return_value=Mock())
    database.session.return_value.__exit__ = Mock(return_value=False)
    mocker.patch.object(import_env_system_config, "configuration_database", database)
    mocker.patch.object(
        import_env_system_config, "import_environment_values", return_value={}
    )

    assert import_env_system_config.main() == 0
    assert timer.call_args.args[0] == import_env_system_config.IMPORT_DEADLINE_SECONDS
    assert timer.call_args.args[1] is import_env_system_config._leave_on_deadline
    assert timer.return_value.daemon is True
    timer.return_value.start.assert_called_once_with()
    timer.return_value.cancel.assert_called_once_with()


def test_the_deadline_leaves_immediately_instead_of_unwinding(mocker, caplog):
    """A frozen database must not keep the launcher waiting on a rollback."""
    from backend.management.cli import import_env_system_config

    leave = mocker.patch.object(import_env_system_config.os, "_exit")

    with caplog.at_level("ERROR"):
        import_env_system_config._leave_on_deadline()

    leave.assert_called_once_with(0)
    assert "exceeded its deadline" in caplog.text
