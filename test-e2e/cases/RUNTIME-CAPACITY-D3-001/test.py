# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise ordinary persistent runs behind the signed AgentOS application."""

import asyncio
import json
import os
import threading
from collections import deque
from contextlib import asynccontextmanager
from types import SimpleNamespace
from uuid import uuid4

import fakeredis
import httpx
import pytest
from fastapi import FastAPI

from agentos.protocol import AgentOperation
from contracts.constants import environment
from agentos.identity import ServicePrincipal
from permission.identity.agentos import sign_call
from tools.local.registry import LocalExecutionRegistry
from infrastructure.redis import agent_events
from nexent.core.agents.orchestration import entry
from nexent.core.concurrency import ManagedTaskSpec, ThreadManager
from runtime.agentos.prepared import run as prepared_run
from runtime.agentos.lifecycle import commands as resume
from runtime.agentos.middleware import AgentOSMiddleware
from runtime.agentos.stop_monitor import PreparedRunStops
from runtime.execution.threads import runtime_thread_manager

pytestmark = [pytest.mark.stage("D3"), pytest.mark.case_id("RUNTIME-CAPACITY-D3-001"), pytest.mark.asyncio]
ACTOR = ServicePrincipal("capacity-user", "capacity-tenant")


def request_data(number, agent):
    return {
        "mode": "nexent", "conversation_id": number, "run_id": uuid4().hex,
        "resource": {"agent_id": agent, "version_no": 1, "name": "controlled", "description": "", "prompt_templates": {}},
        "models": {"llm": {"model_id": 1, "alias": "llm", "revision": "fixture"}},
        "input": {"query": "answer"},
    }


async def post(client, operation, payload):
    body = json.dumps(payload).encode()
    headers = {"Authorization": "Bearer " + sign_call(operation, body, ACTOR)}
    return await client.post(operation.value, content=body, headers=headers)


async def until(predicate):
    async with asyncio.timeout(40):
        while not predicate():
            await asyncio.sleep(0.02)


@asynccontextmanager
async def capacity_runtime(patch, mode):
    # Keep the production worker and queue limits, including the existing admission policy.
    manager = ThreadManager("capacity-case", runtime_thread_manager._policies)
    manager.start()
    registry = LocalExecutionRegistry()
    gate = threading.Event()
    rows = {}
    conversations = set()
    tasks = set()
    watchers = set()

    def begin(identity, **_quota):
        assert identity.tenant_id == ACTOR.tenant_id and identity.user_id == ACTOR.user_id
        conversations.add(identity.conversation_id)
        rows[identity.run_id] = dict(conversation_id=identity.conversation_id, status="starting", cancellation_requested=False)

    def read(run, user, tenant, conversation, *, request_stop=False, **_):
        assert (user, tenant, conversation) == (ACTOR.user_id, ACTOR.tenant_id, rows[run]["conversation_id"])
        if request_stop:
            rows[run]["cancellation_requested"] = True
        return rows[run].copy()

    async def leases(identities):
        return {identity: 45.0 for identity in identities if not rows[identity.run_id]["cancellation_requested"]}

    def materialize(payload, _actor):
        events = deque()
        def drain():
            result = []
            while events:
                result.append(events.popleft())
            return result
        return SimpleNamespace(
            workspace_run_id=payload.run_id, conversation_id=payload.conversation_id, attempt_outcome="completed",
            cancellation_scope=None, stop_event=threading.Event(), thread_future=None, workspace_path=None,
            observer=SimpleNamespace(messages=events, get_cached_message=drain),
            agent_config=SimpleNamespace(pre_run_tool_events=[]),
        )

    def model_worker(info):
        # The real SDK owns this worker and signals its cancellation scope.
        while not gate.wait(0.02):
            if info.stop_event.is_set():
                return
        info.observer.messages.append(json.dumps({"type": "final_answer", "content": info.workspace_run_id}))

    async def io(task, callback, *args, lane, owner, **kwargs):
        return await manager.run(lane, ManagedTaskSpec(task, owner), callback, *args, **kwargs)

    async def no_sandbox(*args, **kwargs):
        return None

    from runtime.agentos.prepared import evaluation as prepared_evaluation
    monitor = PreparedRunStops(leases, 1)
    patch.setattr(prepared_run, "NEXENT_RECOVERY_MODE", mode)
    patch.setattr(environment, "JWT_SECRET", "synthetic-capacity-case")
    patch.setattr(prepared_run, "runtime_thread_manager", manager)
    patch.setattr(prepared_run, "agent_stream_producer_tasks", tasks)
    patch.setattr(prepared_run, "agent_run_manager", registry)
    patch.setattr(prepared_run, "RUNTIME_AGENT_ID_MAX_CONCURRENT_RUNS", 50)
    patch.setattr(prepared_run, "prepare_run_snapshot", materialize)
    patch.setattr(prepared_evaluation, "agent_run_manager", registry)
    patch.setattr(prepared_run, "reserve_agentos_sandbox", no_sandbox)
    patch.setattr(entry, "agent_run_thread", model_worker)
    for module in (prepared_run, resume, prepared_evaluation):
        patch.setattr(module, "run_blocking", io)
    for module in (prepared_run, resume):
        patch.setattr(module, "runtime_state_service", SimpleNamespace(enabled=True))
        patch.setattr(module, "prepared_run_stops", monitor)
    patch.setattr(prepared_run, "begin_execution", begin)
    patch.setattr(prepared_run, "track_execution", lambda identity: None)
    def mark(identity, _versions):
        rows[identity.run_id]["status"] = "running"
        return True
    def finish(identity, status):
        rows[identity.run_id]["status"] = status
        return True
    patch.setattr(prepared_run, "mark_running", mark)
    patch.setattr(prepared_run, "finish_execution", finish)
    patch.setattr(resume, "read_execution", read)
    patch.setattr(resume, "conversation_belongs_to", lambda cid, *, user_id, tenant_id:
                  (user_id, tenant_id) == (ACTOR.user_id, ACTOR.tenant_id) and cid in conversations)

    redis_url = os.environ.get("NEXENT_TEST_CAPACITY_REDIS_URL")
    patch.setattr(agent_events, "RUNTIME_STATE_REDIS_URL", redis_url or "redis://fixture.invalid")
    clients = agent_events.JournalFollower()
    patch.setattr(agent_events, "journal_follower", clients)
    if not redis_url:
        server = fakeredis.FakeServer()
        clients._client = fakeredis.FakeAsyncRedis(server=server, decode_responses=True)
        clients._commands = fakeredis.FakeAsyncRedis(server=server, decode_responses=True)
    app = FastAPI()
    app.add_middleware(AgentOSMiddleware)
    app.include_router(prepared_run.create_prepared_run_router())
    app.include_router(resume.create_run_lifecycle_router())
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://runtime.test",
        ) as client:
            try:
                yield SimpleNamespace(client=client, manager=manager, gate=gate, rows=rows, watchers=watchers)
            finally:
                gate.set()
                async with asyncio.timeout(35):
                    await asyncio.gather(*list(tasks))
                    for watcher in watchers:
                        watcher.cancel()
                    await asyncio.gather(*watchers, return_exceptions=True)
                if redis_url and rows:
                    keys = []
                    for run_id, row in rows.items():
                        journal = agent_events.AsyncRunJournal(ACTOR.tenant_id, ACTOR.user_id, row["conversation_id"], run_id)
                        keys.extend((journal.key, journal.cancel_key))
                    redis = clients.commands
                    await redis.delete(*keys)
                    assert await redis.exists(*keys) == 0
    finally:
        await monitor.close()
        await clients.close()
        assert not (await manager.shutdown(timeout=5)).stuck_execution_ids
    assert not tasks and not registry.agent_runs


def running(manager, lane):
    return next(item.running_count for item in manager.snapshot().lanes if item.name == lane)


async def submit_waves(case, requests):
    # Overlap execution without imposing a new burst admission policy on control-io.
    results = []
    for offset in range(0, len(requests), 10):
        results.extend(await asyncio.gather(*(
            post(case.client, AgentOperation.RUN, data) for data in requests[offset:offset + 10]
        )))
    return results


async def test_persistent_capacity_single_agent(monkeypatch):
    async with capacity_runtime(monkeypatch, "startup") as case:
        requests = [request_data(i, 7) for i in range(1, 61)]
        results = await submit_waves(case, requests)
        accepted = [data for data, result in zip(requests, results) if result.status_code == 202]
        denied = [data for data, result in zip(requests, results) if result.status_code == 429]
        assert (len(accepted), len(denied)) == (50, 10)
        for result in results:
            if result.status_code == 429:
                assert result.json()["code"] == "THREAD_POOL_CAPACITY_FULL" and result.headers["Retry-After"] == "1"
        assert set(case.rows) == {p["run_id"] for p in accepted}
        for item in denied:
            journal = agent_events.AsyncRunJournal(ACTOR.tenant_id, ACTOR.user_id, item["conversation_id"], item["run_id"])
            assert await journal.run_state() is None
        await until(lambda: running(case.manager, "agent-run") == 50)
        case.gate.set()
        await until(lambda: all(row["status"] == "completed" for row in case.rows.values()))


async def test_persistent_capacity_platform(monkeypatch):
    async with capacity_runtime(monkeypatch, "fixed_replicas") as case:
        requests = [request_data(i + 1, 1 + i % 4) for i in range(200)]
        results = await submit_waves(case, requests)
        assert all(result.status_code == 202 for result in results)
        await until(lambda: running(case.manager, "agent-run") == 200)

        refs = [result.json() for result in results]
        # Record entry into the real blocking-read coroutine, then keep waiting in it.
        live_reads = set()
        real_wait = agent_events.AsyncRunJournal.wait
        async def wait(journal, cursor):
            live_reads.add(journal.run_id)
            return await real_wait(journal, cursor)
        monkeypatch.setattr(agent_events.AsyncRunJournal, "wait", wait)
        watchers = []
        for offset in range(0, len(refs), 10):
            batch = [asyncio.create_task(post(case.client, AgentOperation.RESUME, ref)) for ref in refs[offset:offset + 10]]
            watchers.extend(batch)
            case.watchers.update(batch)
            await until(lambda: len(live_reads) == len(watchers))
        assert running(case.manager, "control-io") == 0
        # Disconnect one browser while its producer is still held inside the model.
        watchers[-1].cancel()
        with pytest.raises(asyncio.CancelledError):
            await watchers[-1]
        assert case.rows[refs[-1]["run_id"]]["status"] == "running"
        assert running(case.manager, "agent-run") == 200
        live_reads.remove(refs[-1]["run_id"])
        watchers[-1] = asyncio.create_task(post(case.client, AgentOperation.RESUME, refs[-1]))
        case.watchers.add(watchers[-1])
        await until(lambda: len(live_reads) == 200)
        queued = asyncio.create_task(post(case.client, AgentOperation.RUN, request_data(201, 5)))
        case.watchers.add(queued)
        await until(lambda: any(lane.name == "agent-run" and lane.queued_count == 1
                                for lane in case.manager.snapshot().lanes))
        assert not queued.done() and len(case.rows) == 200
        stopped = await post(case.client, AgentOperation.STOP, refs[0])
        assert stopped.status_code == 200 and stopped.json()["cancellation_requested"]
        outcome = await asyncio.wait_for(watchers[0], 10)
        assert outcome.status_code == 200 and '"status": "stopped"' in outcome.text
        replacement = await asyncio.wait_for(queued, 10)
        assert replacement.status_code == 202
        case.gate.set()
        for ref, outcome in zip(refs[1:], await asyncio.gather(*watchers[1:])):
            assert outcome.status_code == 200 and '"status": "completed"' in outcome.text
            data = [json.loads(line[6:]) for line in outcome.text.splitlines() if line.startswith("data: ")]
            assert [event["content"] for event in data if event.get("type") == "final_answer"] == [ref["run_id"]]
        replay = await post(case.client, AgentOperation.RESUME, {**refs[-1], "after_event_id": refs[-1]["run_id"] + ":1"})
        assert replay.status_code == 200 and 'event: agentos_terminal' in replay.text
        assert 'final_answer' not in replay.text
