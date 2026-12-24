# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from dataclasses import replace

import pytest
from nexent.core.agents.sandbox.command_execution import execute_command
from nexent.core.agents.sandbox.config import SandboxScope
from shared.shell_workspace import shell_fixture


@pytest.mark.case_id("SHW-READ-D3-001")
@pytest.mark.stage("D3")
@pytest.mark.p1
@pytest.mark.parametrize("scope", list(SandboxScope))
@pytest.mark.parametrize("variant", ["sandbox", "sandbox-full"])
def test_SHW_READ_D3_001(tmp_path, scope, variant):
    with shell_fixture(tmp_path, scope, variant) as target:
        ctx = replace(target.a, authorize=lambda _, op: not op.mutating)
        for cmd, args, expected, code in [
            ("ls", ["inputs"], "sample\n", 0),
            ("head", ["-n", "1", "inputs/sample"], "hello\n", 0),
            ("tail", ["-n", "1", "inputs/sample"], "world\n", 0),
            ("cat", ["inputs/sample"], "hello\nworld\n", 0),
            ("grep", ["missing", "inputs/sample"], "", 1),
            ("wc", ["-c", "inputs/sample"], "12 inputs/sample\n", 0),
        ]:
            receipts = []
            result = execute_command(ctx, cmd, args, on_receipt=receipts.append)
            assert result["status"] == "success" and result["exit_code"] == code and result["stdout"] == expected
            assert receipts[0].method == ("controlled" if cmd == "ls" else "native")
            assert receipts[0].phase == "exited" and receipts[0].scope == scope.value
        assert execute_command(ctx, "cat", ["outputs/large"])["stdout_truncated"]
        assert execute_command(ctx, "cat", ["inputs/missing"])["exit_code"] == 2
        count = target.launches.call_count
        for cmd, operand in [("touch", "tmp/x"), ("cat", "inputs/../secret")]:
            assert execute_command(ctx, cmd, [operand])["status"] == "denied"
        revoked = replace(ctx, authorize=lambda *_: False)
        assert execute_command(revoked, "cat", ["inputs/sample"])["status"] == "denied"
        assert target.launches.call_count == count
