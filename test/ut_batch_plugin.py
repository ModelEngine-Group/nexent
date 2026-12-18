# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Check that no input file disappears when pytest collects a batch."""

from pathlib import Path

import pytest


@pytest.hookimpl(tryfirst=True)
def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    if exitstatus != pytest.ExitCode.OK:
        return

    collected = {item.path.resolve() for item in session.items}
    empty = [name for name in session.config.args if Path(name).resolve() not in collected]
    if empty:
        terminal = session.config.pluginmanager.get_plugin("terminalreporter")
        if terminal:
            terminal.write_line(f"No tests collected from: {', '.join(empty)}")
        session.exitstatus = pytest.ExitCode.NO_TESTS_COLLECTED
