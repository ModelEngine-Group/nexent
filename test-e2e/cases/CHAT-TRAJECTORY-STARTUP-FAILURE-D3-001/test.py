# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read startup failures from the archive produced by the normal Runtime entrypoints."""

import asyncio
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from opentelemetry.sdk.trace import TracerProvider

from agentos.protocol import (
    AgentRunReference,
    CompatibilityConversationRun,
    PreparedAgentRun,
)
from agentos.identity import ServicePrincipal
from infrastructure.rdb.agent_execution import RunIdentity
from infrastructure.rdb.conversation_admission_state import SavedUserTurn
from infrastructure.rdb.first_conversation_submission import FirstTurnJob
from runtime.execution.trajectory_observer import execution_observer
from nexent.monitor.trajectory.processor import LocalTrajectoryProcessor
from nexent.monitor.trajectory.store import CaptureIdentity, TrajectoryFileStore
from nexent.consts.mcp_errors import MCPConnectionTimeoutError
from nexent.core.agents.contracts.config import AgentConfig
from nexent.core.agents.contracts.run import AgentRunInfo
from nexent.core.agents.cores.smolagents import runner
from nexent.core.agents.orchestration.entry import agent_run
from nexent.core.concurrency import LanePolicy, ManagedThreadSpec, ThreadManager
from nexent.core.concurrency.context import (
    clear_default_thread_manager,
    set_default_thread_manager,
)
from nexent.core.models.capacity_budget import (
    CapacityReservePolicy,
    ContextBudgetCalculator,
)
from nexent.core.models.capacity_resolver import (
    ProviderCapabilityUnknown,
    resolve_capacity,
)
from nexent.core.utils.observer import MessageObserver
from nexent.monitor import (
    AgentRunMetadata,
    MonitoringConfig,
    agent_monitoring_context,
    get_agent_monitoring_context,
    get_monitoring_manager,
)
from ops.services.trajectory.access import Actor
from ops.services.trajectory.exchange import export_conversation, import_archive
from ops.services.trajectory.primitives import ReferenceStore
from ops.services.trajectory.inspection import TrajectoryService
from runtime.agentos.conversation import first_turn as first_conversation
from runtime.agentos.prepared import run as prepared_run
from shared.trajectory_exchange import Catalog

pytestmark = [pytest.mark.case_id("CHAT-TRAJECTORY-STARTUP-FAILURE-D3-001"), pytest.mark.stage("D3")]
OWNER = ServicePrincipal("owner", "source")
IDENTITY = CaptureIdentity("source", "owner", "123", "7")
PRIVATE_DETAIL = "controlled-private-startup-detail"


@pytest.fixture
def archive(tmp_path, monkeypatch):
    with TemporaryDirectory(dir=tmp_path) as directory:
        root = Path(directory)
        TrajectoryFileStore.provision(root)
        store = TrajectoryFileStore(root, authorize=lambda identity: Catalog().resolve(
            [identity.tenant_id], identity.conversation_id, identity.owner_user_id,
        ))
        processor = LocalTrajectoryProcessor(store, get_agent_monitoring_context)
        tracer = TracerProvider(shutdown_on_exit=False)
        tracer.add_span_processor(processor)
        registration = Mock()
        registration.begin.side_effect = lambda identity, identifier, **options: options["prior_turn"] + 1
        observer = execution_observer(capturing=True, store=store, repository=registration)
        manager = get_monitoring_manager()
        monkeypatch.setattr(manager, "_config", MonitoringConfig(
            enable_telemetry=True, provider="local_file", local_span_processor=processor,
            local_execution_observer=observer, export_metrics=False,
        ))
        monkeypatch.setattr(manager, "_tracer", tracer.get_tracer("startup-failure-case"))
        threads = ThreadManager("startup-failure-case", {
            lane: LanePolicy(lane, 2, 8) for lane in ("control-io", "background-service", "agent-run")
        })
        threads.start()
        set_default_thread_manager(threads)
        try:
            processor.start(threads, ManagedThreadSpec("trajectory-writer", "case", close_hook=processor.request_stop))
            yield root, processor, registration
        finally:
            clear_default_thread_manager(threads)
            tracer.shutdown()
            drained = asyncio.run(threads.shutdown(timeout=5))
            assert not drained.stuck_execution_ids and threads.snapshot().active_count == 0
    assert not root.exists()


def _failed_preparation(snapshot, expected_run_id):
    root, step = snapshot["nodes"]
    assert root["id"] == snapshot["root_node_id"] and root["parent_id"] is None
    assert step["kind"] == "phase" and step["name"] == "agent.before_first_call"
    assert step["parent_id"] == root["id"] and step["status"] == root["status"] == "failed"
    assert root["attributes"]["nexent.agent_run_id"] == expected_run_id
    assert step["attributes"]["nexent.agent_run_id"] == expected_run_id
    for field in ("started_at", "finished_at", "duration_ms", "failure_reason"):
        assert step[field] == root[field]
    assert root["direct_child_count"] == 1 and step["direct_child_count"] == 0
    assert step["usage"] is None and step["input"]["text"] is None and step["output"]["text"] is None
    return root


def test_preparation_failures_publish_separate_readable_turns(archive, monkeypatch):
    directory, processor, registration = archive
    conversation_id, agent_id = int(IDENTITY.conversation_id), int(IDENTITY.root_agent_id)
    submission = CompatibilityConversationRun(
        request={"query": "First request", "agent_id": agent_id}, idempotency_key="first-" + uuid4().hex,
    )
    job = FirstTurnJob(submission, OWNER, AgentRunReference(conversation_id=conversation_id, run_id=uuid4().hex),
                       SavedUserTurn(1, 0, "CHAT"), uuid4().hex)
    first_failure = ProviderCapabilityUnknown(PRIVATE_DETAIL)
    monkeypatch.setattr(first_conversation, "_stage_claimed", AsyncMock(side_effect=first_failure))
    saved = Mock(return_value=True)
    monkeypatch.setattr(first_conversation, "fail_queued_turn", saved)
    asyncio.run(first_conversation._prepare_job(job))
    saved.assert_called_once_with(job, "model_capacity_not_configured")
    assert processor.force_flush(5000)

    run = RunIdentity(OWNER.tenant_id, OWNER.user_id, conversation_id, uuid4().hex)
    payload = PreparedAgentRun.model_validate({
        "conversation_id": conversation_id, "run_id": run.run_id, "language": "en", "mode": "nexent",
        "input": {"query": "Next request"},
        "resource": {"agent_id": agent_id, "version_no": 2, "name": "Controlled Agent", "description": "test",
                     "prompt_templates": {"system_prompt": "Respond"}},
        "models": {"llm": {"model_id": 1, "alias": "local", "revision": "fixture"}},
    })
    failure = HTTPException(422, detail={"code": "AGENTOS_RESOURCE_UNSUPPORTED", "internal": PRIVATE_DETAIL})
    monkeypatch.setattr(prepared_run, "prepare_run_snapshot", Mock(side_effect=failure))
    with pytest.raises(HTTPException) as received:
        asyncio.run(prepared_run._run_snapshot(payload, OWNER, run, None))
    assert received.value is failure
    assert processor.force_flush(5000)

    reader = TrajectoryFileStore(directory, authorize=lambda identity: Catalog().resolve(
        [identity.tenant_id], identity.conversation_id, identity.owner_user_id,
    ))
    runs = reader.manifest(IDENTITY)["runs"]
    assert [item["turn_no"] for item in runs] == [1, 2]
    assert len({item["trajectory_id"] for item in runs}) == 2
    assert [call.args for call in registration.begin.call_args_list] == [
        (IDENTITY, item["trajectory_id"]) for item in runs
    ]
    service = TrajectoryService(reader, Catalog(), ReferenceStore())
    admin = Actor("admin", OWNER.tenant_id, "OPS")
    reasons = ("First turn preparation failed (model_capacity_not_configured)",
               "Agent runtime preparation failed (AGENTOS_RESOURCE_UNSUPPORTED)")
    for item, reason, expected_id in zip(runs, reasons, (job.reference.run_id, run.run_id), strict=True):
        assert item["business_status"] == "failed" and item["capture_state"] == "ready"
        assert item["publication_no"] is not None and item["confirmed_bytes"] > 0
        assert str(item["root_agent_id"]) == IDENTITY.root_agent_id
        detail = service.snapshot(admin, IDENTITY.conversation_id, item["trajectory_id"])
        node = _failed_preparation(detail, expected_id)
        assert node["id"] == detail["root_node_id"] and node["parent_id"] is None
        assert node["kind"] == "agent" and node["status"] == "failed"
        assert node["failure_reason"] == reason
        assert node["model_call_count"] == node["tool_call_count"] == 0
    files = list(directory.rglob("*.otlp.jsonl"))
    assert len(files) == len(runs)
    assert all(PRIVATE_DETAIL.encode() not in path.read_bytes() for path in files)


def test_worker_failure_before_first_model_call(archive, monkeypatch):
    directory, processor, registration = archive
    run_id = uuid4().hex
    collection = Mock(side_effect=MCPConnectionTimeoutError(PRIVATE_DETAIL))
    monkeypatch.setattr(runner, "ManagedMCPToolCollection", collection)
    info = AgentRunInfo(
        query="test", observer=MessageObserver(lang="zh"), stop_event=Event(), workspace_run_id=run_id,
        agent_config=AgentConfig(name="worker", model_name="model", description="test", tools=[], agent_id=7),
        model_config_list=[], mcp_host=["https://example.invalid/mcp"], conversation_id=123, user_id="owner",
    )

    async def consume():
        with agent_monitoring_context(AgentRunMetadata(
            agent_id=7, tenant_id=OWNER.tenant_id, user_id=OWNER.user_id, conversation_id=123, language="zh",
        )):
            async for _ in agent_run(info):
                pass

    asyncio.run(consume())
    assert info.attempt_outcome == "failed" and processor.force_flush(5000)
    collection.assert_called_once()
    registration.begin.assert_called_once()
    reader = TrajectoryFileStore(directory, authorize=lambda _: None)
    run, = reader.manifest(IDENTITY)["runs"]
    assert run["business_status"] == "failed" and run["capture_state"] == "ready"
    service = TrajectoryService(reader, Catalog(), ReferenceStore())
    admin = Actor("admin", OWNER.tenant_id, "OPS")
    online = service.snapshot(admin, IDENTITY.conversation_id, run["trajectory_id"])
    exported = export_conversation(service, admin, IDENTITY.conversation_id)
    imported, = import_archive(io.BytesIO(exported))["pages"]
    for snapshot in (online, imported["snapshot"]):
        node = _failed_preparation(snapshot, run_id)
        assert node["kind"] == "agent" and node["status"] == "failed"
        assert "MCP" in node["failure_reason"] and "连接超时" in node["failure_reason"]
        assert node["model_call_count"] == node["tool_call_count"] == 0
        assert node["output"]["text"] is None
    assert all(PRIVATE_DETAIL.encode() not in path.read_bytes() for path in directory.rglob("*.otlp.jsonl"))


def test_first_turn_context_window_diagnostic(archive, monkeypatch):
    directory, processor, registration = archive
    submission = CompatibilityConversationRun(
        request={"query": "你好", "agent_id": int(IDENTITY.root_agent_id)}, language="zh",
        idempotency_key="first-" + uuid4().hex,
    )
    reference = AgentRunReference(conversation_id=int(IDENTITY.conversation_id), run_id=uuid4().hex)
    job = FirstTurnJob(submission, OWNER, reference, SavedUserTurn(1, 0, "CHAT"), uuid4().hex)

    async def prepare(*args, **kwargs):
        capacity = resolve_capacity(
            model_id=PRIVATE_DETAIL, provider="fixture", operator_overrides={"context_window_tokens": 1},
            capability_profiles={},
        )
        ContextBudgetCalculator().calculate_context_budget(
            capacity_snapshot=capacity, reserve_policy=CapacityReservePolicy(),
        )

    monkeypatch.setattr(first_conversation, "_stage_claimed", prepare)
    saved = Mock(return_value=True)
    monkeypatch.setattr(first_conversation, "fail_queued_turn", saved)
    asyncio.run(first_conversation._prepare_job(job))
    saved.assert_called_once_with(job, None)
    assert processor.force_flush(5000)
    registration.begin.assert_called_once()
    reader = TrajectoryFileStore(directory, authorize=lambda _: None)
    run, = reader.manifest(IDENTITY)["runs"]
    assert run["business_status"] == "failed" and run["capture_state"] == "ready"
    service = TrajectoryService(reader, Catalog(), ReferenceStore())
    admin = Actor("admin", OWNER.tenant_id, "OPS")
    online = service.snapshot(admin, IDENTITY.conversation_id, run["trajectory_id"])
    exported = export_conversation(service, admin, IDENTITY.conversation_id)
    imported, = import_archive(io.BytesIO(exported))["pages"]
    for snapshot in (online, imported["snapshot"]):
        node = _failed_preparation(snapshot, reference.run_id)
        assert node["kind"] == "agent" and node["status"] == "failed"
        assert node["model_call_count"] == node["tool_call_count"] == 0
        assert "上下文窗口过小" in node["failure_reason"] and "至少需要 2" in node["failure_reason"]
        assert "NoSafeInputCapacity" in node["failure_reason"]
    assert all(PRIVATE_DETAIL.encode() not in path.read_bytes() for path in directory.rglob("*.otlp.jsonl"))
