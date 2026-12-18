# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from unittest.mock import AsyncMock, MagicMock

import pytest

from contracts.agentos import EvaluationAgentResult
from management.services.evolution import execution
from management.services.evolution.preflight import TrialInput
from runtime.agentos.evolution import EvaluationProbe, runtime_profile
from test.backend.services.test_evolution_execution import _prepared

pytestmark = [pytest.mark.case_id("AGENT-EVOLUTION-D3-007"), pytest.mark.stage("D3")]


@pytest.mark.asyncio
async def test_trial_protocol(monkeypatch):
    client, reports = MagicMock(), MagicMock()
    seen = []
    attachment = "s3://tenant/first.txt"

    async def run(payload, user_id, tenant_id):
        seen.append(payload)
        probe = EvaluationProbe(payload.evolution_scope, payload.resource)
        probe.model_request([{"role": "system", "content": "Duty: real instructions"}])
        receipt = probe.receipt(str(len(seen)), [])
        receipt["root_answer"] = str(len(seen))
        return EvaluationAgentResult(answer="child", events=[], receipt=receipt)

    client.run_prepared_evaluation = run
    client.evaluation_profile = AsyncMock(return_value=dict(runtime_profile(), replayable=True))
    monkeypatch.setattr(execution, "runs", reports)
    monkeypatch.setattr(execution, "_agentos_client", lambda: client)
    monkeypatch.setattr(execution, "_files_for", AsyncMock(return_value={attachment: "hash"}))
    monkeypatch.setattr("infrastructure.agent_snapshot_input.validate_attachment_references", MagicMock())
    monkeypatch.setattr(execution, "prepare_evaluation_snapshot", AsyncMock(return_value=_prepared()))
    body = TrialInput(content_digest="x", inputs={"query": "again"},
                      history=[dict(query="start", answer="prior", attachment_refs=[attachment])])
    change = dict(component="tool_config", binding_id=8, field_path="params.top_k", before=1, after=4)
    result = await execution.trial_pair(5, 6, 7, 7, 2, [change], body, "u", "t", None)
    before, after = seen
    assert before.input == after.input and after.input.history[-1].content == "prior"
    assert before.input.history[0].attachment_refs[0].url == attachment
    assert before.conversation_id != after.conversation_id and after.conversation_id < 0
    assert before.evolution_scope.changes == [] and after.evolution_scope.changes == [change]
    assert before.evolution_scope.phase == after.evolution_scope.phase == "TRIAL"
    assert result["baseline"]["answer"] == "1" and result["candidate"]["answer"] == "2"
    assert result["candidate"]["model_calls"] == 1 and not reports.mock_calls
