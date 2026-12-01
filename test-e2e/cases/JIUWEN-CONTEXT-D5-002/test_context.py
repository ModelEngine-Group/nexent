# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / directory) for directory in ("sdk", "backend", "test-e2e/infra/automation")]
from jiuwen_bridge_runtime import stop_infrastructure
from jiuwen_context_runtime import context_database, run_context_scenario


pytestmark = [pytest.mark.case_id("JIUWEN-CONTEXT-D5-002"), pytest.mark.stage("D5")]


@pytest.fixture(scope="module", autouse=True)
def cleanup():
    yield
    stop_infrastructure()


@pytest.mark.parametrize("fault", ["invalid_summary", "cancel_summary"])
def test_native_context_fault_preserves_prior_checkpoint(monkeypatch, fault):
    with context_database(monkeypatch) as engine:
        result = asyncio.run(run_context_scenario(
            monkeypatch, engine, original="jiuwen", cm=True, fault=fault, native_pilot=True,
        ))

    assert result["effects"] == ["once"]
    assert len(result["checkpoints_before_recovery"]) == 1
    assert result["checkpoints"] == result["checkpoints_before_recovery"]
    assert "OLD_FACT_ALPHA" in result["checkpoints"][0]
    assert len(result["summaries"]) == 1
    assert result["infos"][-1].attempt_outcome == "completed"
    followup = [body for phase, body in result["calls"] if phase == "followup"]
    if fault == "cancel_summary":
        assert result["infos"][1].attempt_outcome == "stopped"
        assert result["phase"]["closed"]
        assert result["phase"]["cancel_elapsed"] < 10
        assert not followup
    else:
        assert result["infos"][1].attempt_outcome == "completed"
        assert len(followup) == 1
        assert "Completed earlier request" in str(followup[0]["messages"])
        assert "compressed history" not in str(followup[0]["messages"])
