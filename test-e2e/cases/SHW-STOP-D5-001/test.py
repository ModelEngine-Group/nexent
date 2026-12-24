# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from dataclasses import replace
from unittest.mock import patch

import pytest
from nexent.core.agents.sandbox import command_execution as transport
from nexent.core.agents.sandbox.command_execution import (
    MutationChannel,
    execute_command,
)
from nexent.core.agents.sandbox.config import SandboxScope
from nexent.core.concurrency import RunCancellationScope
from shared.shell_workspace import shell_fixture


@pytest.mark.case_id("SHW-STOP-D5-001")
@pytest.mark.stage("D5")
@pytest.mark.p1
@pytest.mark.parametrize("variant", ["sandbox", "sandbox-full"])
def test_SHW_STOP_D5_001(tmp_path, variant):
    with shell_fixture(tmp_path, SandboxScope.SYSTEM, variant) as target:
        original = target.container.id
        state = target.a.config.task_state
        path = "outputs/state"
        assert execute_command(target.a, "write_file", [path], mode="create", content="initial")["mutation"] == "committed"

        def neighbour():
            assert execute_command(target.b, "cat", ["inputs/foreign"])["stdout"] == "other-only"
            assert target.container.id == original and target.container.status == "running"

        def stop(stream):
            scope.cancel()
            return frames(stream)

        frames = transport._docker_frames
        scope = RunCancellationScope()
        with patch.object(transport, "_docker_frames", stop):
            result = execute_command(replace(target.a, cancellation_scope=scope), "cat", ["outputs/large"])
        assert result["status"] == "cancelled" and result["exit_code"] == 130
        assert state.pending is None
        neighbour()

        with patch.object(MutationChannel, "_approve", side_effect=PermissionError):
            denied = execute_command(target.a, "write_file", [path], mode="overwrite", content="denied")
        assert denied["mutation"] == "unchanged" and denied["exit_code"] == 130

        with patch.object(MutationChannel, "receive", return_value=b""):
            timed = execute_command(target.a, "write_file", [path], mode="overwrite", content="late", timeout_seconds=1)
        assert timed["status"] == "timeout" and timed["mutation"] == "unchanged"
        assert execute_command(target.a, "cat", [path])["stdout"] == "initial"

        receive = MutationChannel.receive

        def drop(channel, data, send):
            output = receive(channel, data, send)
            if channel.committed and output:
                raise ConnectionError("Lost final acknowledgement")
            return output

        with patch.object(MutationChannel, "receive", drop):
            lost = execute_command(target.a, "write_file", [path], mode="append", content="!")
        assert lost["mutation"] == "unknown" and state.pending is not None
        before = target.launches.call_count
        assert execute_command(target.a, "touch", ["outputs/blocked"])["status"] != "success"
        assert target.launches.call_count == before
        neighbour()

        def verify(pending):
            status = target.container.client.api.exec_inspect(pending.execution_id)
            assert status["ContainerID"] == original and status["ID"] == pending.execution_id
            assert status["Running"] is False and status["ExitCode"] == 0
            check = target.container.exec_run(["cat", "/mnt/nexent/workdir/user/" + "a" * 32 + "/" + path])
            assert check.exit_code == 0 and check.output == b"initial!"
            return "committed"

        assert state.reconcile_pending(state.pending.execution_id, verify)
        assert execute_command(target.a, "write_file", [path], mode="append", content="!")["status"] == "denied"
        assert execute_command(target.a, "cat", [path])["stdout"] == "initial!"
        neighbour()
