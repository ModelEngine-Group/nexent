# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import pytest
from nexent.core.agents.sandbox.command_execution import execute_command
from nexent.core.agents.sandbox.config import SandboxScope
from shared.shell_workspace import shell_fixture


@pytest.mark.case_id("SHW-WRITE-D3-001")
@pytest.mark.stage("D3")
@pytest.mark.p1
@pytest.mark.parametrize("scope", list(SandboxScope))
@pytest.mark.parametrize("variant", ["sandbox", "sandbox-full"])
def test_SHW_WRITE_D3_001(tmp_path, scope, variant):
    with shell_fixture(tmp_path, scope, variant) as target:
        def change(op, *args, **kwargs):
            return execute_command(target.a, op, list(args), **kwargs)

        path = "outputs/result"
        for op, args in [
            ("mkdir", ["-p", "tmp/d"]), ("touch", ["tmp/d/a"]), ("cp", ["inputs/sample", "tmp/d/b"]),
            ("mv", ["tmp/d/b", path]), ("rm", ["tmp/d/a"]), ("rmdir", ["tmp/d"]),
        ]:
            assert change(op, *args)["mutation"] == "committed"
        for op, args in [("touch", [path]), ("cp", ["inputs/sample", path])]:
            assert change(op, *args)["mutation"] == "unchanged"
        assert change("write_file", path, mode="create", content="collision")["mutation"] == "unchanged"
        assert change("write_file", path, mode="overwrite", content="text")["mutation"] == "committed"
        assert change("write_file", path, mode="append", content="尾")["mutation"] == "committed"
        assert change("write_file", path, mode="append", content="尾")["status"] == "denied"
        assert change("cat", path)["stdout"] == "text尾"
        for item in ("tmp/alias", "tmp/hard", "tmp/fifo", "inputs/sample"):
            assert change("rm", item)["status"] == "denied"
        with target.a.config.task_state.reserve():
            assert change("touch", "outputs/x")["status"] != "success"
        assert change("cat", "inputs/sample")["stdout"] == "hello\nworld\n"
