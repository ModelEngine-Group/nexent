# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit coverage for server-owned, versioned prepared harness selection."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from contracts.agentos import (
    PreparedAgentRun,
    PreparedConversationHistory,
    PreparedHarnessProfile,
    select_prepared_harness,
)
from contracts.configuration import parse_jiuwen_context_pilots
from fastapi import HTTPException
from pydantic import ValidationError
from runtime.agentos import prepared_evaluation, prepared_run

from infrastructure.agentos_identity import ServicePrincipal
from test.backend.app.test_agentos_prepared_evaluation import evaluation_payload

PILOTS = frozenset({("tenant-a", 7, 2)})
NATIVE = PreparedHarnessProfile(profile_id="jiuwen_native_context", revision=1)


def _request(**changes):
    raw = evaluation_payload()
    raw["input"]["history"] = []
    return PreparedAgentRun.model_validate(raw | {"conversation_id": 42, "run_id": "a" * 32} | changes)


def test_empty_profile_keeps_agentos_wire_compatible():
    payload = _request()
    assert "harness_profile" not in payload.model_dump()
    assert PreparedAgentRun.model_validate_json(payload.model_dump_json()) == payload
    assert PreparedAgentRun.model_validate_json(_request(harness_profile=NATIVE).model_dump_json()).harness_profile == NATIVE
    with pytest.raises(ValidationError, match="revision"):
        _request(harness_profile={"profile_id": "jiuwen_native_context", "revision": 2})


@pytest.mark.parametrize("entry", ["tenant", "a:1:0", "a:-1:2", "a:1:2:3", "a b:1:2", "a:1:2,"])
def test_pilot_config_rejects_malformed_or_draft_identity(entry):
    with pytest.raises(ValueError, match="NEXENT_JIUWEN_CONTEXT_PILOTS"):
        parse_jiuwen_context_pilots(entry)


def test_pilot_config_accepts_exact_published_identities():
    assert parse_jiuwen_context_pilots("") == frozenset()
    assert parse_jiuwen_context_pilots("tenant-a:7:2, tenant-b:8:3") == PILOTS | {("tenant-b", 8, 3)}


def test_profile_requires_matching_tenant_version_core_and_entrypoint():
    payload = _request()
    assert select_prepared_harness(payload, "tenant-a", core="jiuwen", pilots=PILOTS) == NATIVE
    assert select_prepared_harness(payload, "tenant-b", core="jiuwen", pilots=PILOTS) is None
    assert select_prepared_harness(payload, "tenant-a", core="smolagents", pilots=PILOTS) is None
    for changes in [{"workbench_config_version": 1}, {"automation_proposal_only": True}, {"resource":
                    payload.resource.model_copy(update={"version_no": 1})}]:
        assert select_prepared_harness(payload.model_copy(update=changes), "tenant-a", core="jiuwen",
                                       pilots=PILOTS) is None


def test_profile_does_not_use_client_history_as_authoritative_facts():
    payload = _request(input={"query": "hello", "history": [{"role": "user", "content": "client"}]})
    assert select_prepared_harness(payload, "tenant-a", core="jiuwen", pilots=PILOTS) is None
    authorized = payload.model_copy(update={"historical_context": PreparedConversationHistory()})
    assert select_prepared_harness(authorized, "tenant-a", core="jiuwen", pilots=PILOTS) == NATIVE


@pytest.mark.asyncio
async def test_runtime_rejects_profile_before_reserving_resources(monkeypatch):
    monkeypatch.setattr(prepared_run, "runtime_state_service", SimpleNamespace(enabled=True))
    monkeypatch.setattr(prepared_evaluation, "NEXENT_AGENT_CORE", "jiuwen")
    monkeypatch.setattr(prepared_evaluation.environment, "NEXENT_JIUWEN_CONTEXT_PILOTS", PILOTS)
    admission = AsyncMock()
    monkeypatch.setattr(prepared_run, "_admit", admission)

    with pytest.raises(HTTPException) as rejected:
        await prepared_run.start_prepared_run(_request(harness_profile=NATIVE), ServicePrincipal("user", "tenant-b"))
    assert rejected.value.status_code == 422
    assert rejected.value.detail == {"code": "AGENTOS_HARNESS_PROFILE_UNSUPPORTED"}
    admission.assert_not_called()
    assert prepared_evaluation.prepared_harness_profile(_request(), ServicePrincipal("user", "tenant-a")) is None
    assert prepared_evaluation.prepared_harness_profile(
        _request(harness_profile=NATIVE), ServicePrincipal("user", "tenant-a"),
    ) == NATIVE


@pytest.mark.parametrize("configured", [False, True])
def test_compiler_and_runtime_agree_on_selected_profile(mocker, configured):
    from contracts.agentos import PreparedConversationScope
    from management.services.agent.preparation import evaluation_snapshot
    from nexent.core.agents.contracts.config import AgentConfig

    from infrastructure.agent_model_config import create_model_config_from_record
    from test.backend.app.test_agentos_prepared_evaluation import model_record
    from test.backend.services.model_profile_helpers import stub_resolved_model_catalog

    record = model_record(model_id=11)
    model = create_model_config_from_record(record)
    agent = AgentConfig(agent_id=7, version_no=2, name="pilot", description="Pilot",
                        model_name=model.cite_name, tools=[])
    scope = PreparedConversationScope(conversation_id=42, run_id="a" * 32)
    mocker.patch.object(evaluation_snapshot, "get_model_records", return_value=[record])
    mocker.patch.object(prepared_evaluation, "get_model_by_model_id", return_value=record)
    mocker.patch.object(prepared_evaluation, "NEXENT_AGENT_CORE", "jiuwen")
    mocker.patch.object(evaluation_snapshot.environment, "NEXENT_AGENT_CORE", "jiuwen")
    mocker.patch.object(evaluation_snapshot.environment, "NEXENT_SANDBOX_DEFAULT_LEVEL", "local")
    mocker.patch.object(evaluation_snapshot.environment, "NEXENT_JIUWEN_CONTEXT_PILOTS",
                        PILOTS if configured else frozenset())
    stub_resolved_model_catalog(mocker, record)

    prepared = evaluation_snapshot.compile_snapshot(
        agent, [model], "hello", [], tenant_id="tenant-a", conversation_id=42,
        language="en", prepared_conversation=scope,
    )
    parsed = PreparedAgentRun.model_validate_json(prepared.model_dump_json())
    info = prepared_evaluation.prepare_run_snapshot(parsed, ServicePrincipal("user", "tenant-a"))

    assert info.agent_config.agent_core == "jiuwen"
    assert parsed.harness_profile == (NATIVE if configured else None)
    assert info.context_backend == ("jiuwen_native" if configured else "nexent")
    assert info.context_input is not None
