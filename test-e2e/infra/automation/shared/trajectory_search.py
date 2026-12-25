# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Private PostgreSQL, archive and authenticated HTTP boundaries for history search."""

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from contracts.constants import environment as config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from nexent.core.concurrency import LanePolicy, ThreadManager
from nexent.monitor.trajectory.store import CaptureIdentity, TrajectoryFileStore
from ops.api.trajectory import routes
from ops.db.trajectory.catalog import TrajectoryCatalog
from ops.services.trajectory.inspection import TrajectoryService
from ops.services.trajectory.primitives import ReferenceStore
from ops.services.trajectory.projection import Projector
from ops.services.trajectory.step_index import StepBatch, StepIndexWorker
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from infrastructure.rdb.account_record import UserAccount, UserTenant
from infrastructure.rdb.agent_record import AgentInfo
from infrastructure.rdb.client import db_client
from infrastructure.rdb.conversation_record import (
    ConversationMessage,
    ConversationRecord,
)
from infrastructure.rdb.trajectory.models import (
    TrajectoryExecution,
    TrajectoryStatistics,
    TrajectoryStep,
    TrajectoryStepReplica,
)
from infrastructure.rdb.trajectory.repository import ExecutionRepository
from shared.postgres import postgres_url

OWNER = CaptureIdentity("alpha", "owner", "101", "42")
CONTROL = CaptureIdentity("alpha", "other", "102", "42")
FOREIGN = CaptureIdentity("beta", "foreign", "201", "42")
SENTINEL = "private-input-and-result"
REPLY = "e" * 32


def _audit(owner):
    return {"created_by": owner, "updated_by": owner, "delete_flag": "N"}


def _populate(sessions):
    with sessions.begin() as session:
        for identity in (OWNER, CONTROL, FOREIGN):
            session.add(
                ConversationRecord(
                    conversation_id=int(identity.conversation_id),
                    agent_id=42,
                    **_audit(identity.owner_user_id),
                )
            )
        for user, tenant, role in (
            ("ops", "alpha", "OPS"),
            ("viewer", "alpha", "OPS"),
            ("ops2", "beta", "OPS"),
            ("owner", "alpha", "USER"),
            ("other", "alpha", "USER"),
            ("foreign", "beta", "USER"),
        ):
            session.add(UserAccount(user_id=user, user_roles=[role], **_audit(user)))
            session.add(UserTenant(user_id=user, tenant_id=tenant, **_audit(user)))
        for message_id, role in ((1, "user"), (2, "assistant")):
            session.add(
                ConversationMessage(
                    message_id=message_id,
                    message_role=role,
                    conversation_id=101,
                    status="completed",
                    message_content=SENTINEL,
                    opinion_flag="N" if role == "assistant" else None,
                    source_run_id=REPLY if message_id == 2 else None,
                    source_user_message_id=1 if message_id == 2 else None,
                    **_audit("owner"),
                )
            )


@pytest.fixture
def sandbox(monkeypatch):
    engine = db_client.engine if config.POSTGRES_HOST else create_engine(postgres_url(), hide_parameters=True)
    schema = "trajectory_search_" + uuid4().hex
    isolated = engine.execution_options(schema_translate_map={"nexent": schema})
    sessions = sessionmaker(bind=isolated, expire_on_commit=False)
    with isolated.begin() as connection:
        connection.execute(CreateSchema(schema))
    try:
        with isolated.begin() as connection:
            for model in (
                UserAccount,
                UserTenant,
                AgentInfo,
                ConversationRecord,
                ConversationMessage,
                TrajectoryExecution,
                TrajectoryStatistics,
                TrajectoryStep,
                TrajectoryStepReplica,
            ):
                model.__table__.create(connection)
        monkeypatch.setattr(db_client, "session_maker", sessions)
        monkeypatch.setattr(config, "TRAJECTORY_STEP_SEARCH_ENABLED", True)
        # Global compaction is outside this private schema's lifetime.
        monkeypatch.setattr(ExecutionRepository, "compact", lambda self: 0)
        _populate(sessions)
        repo = ExecutionRepository()
        catalog = TrajectoryCatalog()

        def authorize(identity):
            catalog.resolve([identity.tenant_id], identity.conversation_id, target_user_id=identity.owner_user_id)

        with TemporaryDirectory(prefix="trajectory-search-") as root:
            writer = TrajectoryFileStore(root, authorize=authorize)
            reader = TrajectoryFileStore(
                root, authorize=authorize, before_expire=repo.revoke_steps, expire_callback=repo.expire
            )
            service = TrajectoryService(reader, catalog, ReferenceStore())
            yield SimpleNamespace(
                sessions=sessions,
                writer=writer,
                reader=reader,
                repo=repo,
                service=service,
                now=datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=1),
            )
        assert not Path(root).exists()
    finally:
        with engine.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True, if_exists=True))
            assert not inspect(connection).has_schema(schema)
        if engine is not db_client.engine:
            engine.dispose()


def write_run(env, identity=OWNER, *, version=7, tool="lookup", linked=False, detailed=False, age=0):
    key = str(uuid4())
    turn = env.repo.begin(identity, key, agent_version_no=version, source_run_id=REPLY if linked else None)
    start = env.now - timedelta(days=age)
    nano = int(start.timestamp()) * 10**9
    ownership = {
        "tenant.id": identity.tenant_id,
        "nexent.owner_user_id": identity.owner_user_id,
        "conversation.id": identity.conversation_id,
        "session.id": identity.conversation_id,
        "nexent.trace_id": identity.conversation_id,
        "nexent.trajectory_id": key,
    }

    def span(order, name, kind, **fields):
        attrs = {**ownership, "nexent.record_id": f"node-{order}", "openinference.span.kind": kind, **fields}
        if order > 1:
            attrs["nexent.parent_record_id"] = "node-1"
        return {
            "traceId": UUID(key).hex,
            "spanId": f"{order:016x}",
            "name": name,
            "startTimeUnixNano": str(nano + order * 10**6),
            "endTimeUnixNano": str(nano + (1000 if order == 1 else order + 1) * 10**6),
            "attributes": [
                {
                    "key": k,
                    "value": {"boolValue": v}
                    if type(v) is bool
                    else {"intValue": str(v)}
                    if type(v) is int
                    else {"stringValue": v},
                }
                for k, v in attrs.items()
            ],
        }

    def call(order, **fields):
        return span(
            order,
            tool,
            "TOOL",
            **{
                "tool.name": tool,
                "nexent.tool.local_call_id": f"c-{order}",
                "nexent.model.request_id": "m",
                "input.value": '{"query":"private-input-and-result"}',
                "output.value": SENTINEL,
                **fields,
            },
        )

    spans = [
        span(
            1,
            "Agent",
            "AGENT",
            **{
                "agent.id": "42",
                "agent.version_no": version,
                "nexent.trajectory.root": True,
            },
        )
    ]
    if detailed:
        failed = call(4, **{"output.value": "failed", "nexent.tool.result.is_error": True})
        spans.extend(
            [
                span(2, "model.attempt", "LLM", **{"nexent.logical_request_id": "m", "llm.model_name": "test-model"}),
                span(
                    3,
                    "agent.tool_arguments.rejected",
                    "CHAIN",
                    **{
                        "nexent.node.kind": "phase",
                        "nexent.business_status": "failed",
                        "tool.name": tool,
                        "nexent.logical_request_id": "m",
                        "nexent.diagnostic_code": "arguments_required",
                    },
                ),
                failed,
                failed,
                call(5),
                call(6),
                call(7, **{"input.truncated": True}),
            ]
        )
    else:
        spans.append(call(2))
    with env.writer.start(identity, key, str(uuid4()), core_type="jiuwen", turn_no=turn, started_at=start) as writer:
        writer.append(
            [{"resourceSpans": [{"scopeSpans": [{"spans": spans}]}]}], batch_id=str(uuid4()), expected_offset=0
        )
        writer.finish("completed", finished_at=start + timedelta(seconds=1))
    return key


def project(env, identity=OWNER, **kwargs):
    key = write_run(env, identity, **kwargs)
    batches = []

    def collect(owner, run, rows):
        batches.append(StepBatch(owner, key, run["publication_no"], run["confirmed_sha256"], rows))

    Projector(env.reader, env.repo, step_worker=SimpleNamespace(submit=collect)).sync(identity, trajectory_id=key)
    (batch,) = batches
    assert batch.rows
    StepIndexWorker(env.reader, env.repo).publish(batch)
    assert summary(env, key).step_index_state == "ready"
    return batch


def summary(env, key):
    with env.sessions() as session:
        return session.get(TrajectoryExecution, key)


def steps(env, key):
    with env.sessions() as session:
        return session.scalars(
            select(TrajectoryStep).where(TrajectoryStep.trajectory_id == key).order_by(TrajectoryStep.step_order)
        ).all()


@pytest.fixture
def search(sandbox, monkeypatch):
    def identity(header):
        return header, "beta" if header == "ops2" else "alpha", ("USER" if header == "owner" else "OPS",)

    monkeypatch.setattr(routes, "get_current_user_context", identity)
    monkeypatch.setattr(routes, "get_service", lambda: sandbox.service)
    app = FastAPI()
    app.include_router(routes.router)
    manager = ThreadManager("step-http", {"trajectory-read": LanePolicy("trajectory-read", 1, 1)})
    manager.start()
    app.state.thread_manager = manager
    try:
        with TestClient(app) as client:
            sandbox.client = client

            def request(*, actor="ops", expected=200, **overrides):
                body = {
                    "agent_id": "42",
                    "tool_name": "lookup",
                    "started_from": (sandbox.now - timedelta(days=5)).isoformat(),
                    "started_to": (sandbox.now + timedelta(days=1)).isoformat(),
                }
                response = client.post(
                    "/trajectory/steps/search",
                    json={**body, **overrides},
                    headers={"Authorization": actor} if actor else {},
                )
                assert response.status_code == expected, response.text[:160]
                assert "no-store" in response.headers["cache-control"]
                assert SENTINEL not in response.text
                if expected != 200:
                    assert set(response.json()) == {"detail"} and set(response.json()["detail"]) == {"code"}
                    return response.json()["detail"]["code"]
                return response.json()["data"]

            yield request
    finally:
        asyncio.run(manager.shutdown(timeout=5))
        assert manager.snapshot().active_count == 0
