# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Exercise the online native optimizer against a controlled Nexent model transport."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException


def _reply(**fields):
    trace = {
        "tenant_id": "team", "user_id": "owner", "agent_id": 42, "agent_version_no": 7,
        "source": {"conversation_id": 61, "assistant_message_id": 833, "reply_revision": 1, "feedback_revision": 1},
        "question": "Sum payments", "answer": "320", "comment": "Subtotal per currency", "opinion_flag": "N",
        "nodes": [
            {"name": "read_skill_md", "kind": "tool", "dispatched": True, "status": "success", "skill_id": 9, "skill_name": "refund",
             "span_id": "s1", "trajectory_id": "first", "output": "Total the payments."},
            {"name": "ledger", "kind": "tool", "dispatched": True, "status": "success", "span_id": "s2", "trajectory_id": "second",
             "input": {"month": "May"}, "output": "USD 120 and CNY 200"},
        ], "business_status": "completed", "workbench_version": 3,
    }
    return {**trace, **fields}


def test_requires_an_actual_guide_and_live_binding():
    from management.services.evolution.online_skills import attribution

    trace = _reply()
    wrong = [{"name": "refund", "skill_id": 8, "instance_id": 100}]
    actual = [{"name": "refund", "skill_id": 9, "instance_id": 101}]
    assert attribution(trace, wrong) is None
    assert attribution(trace, actual) == actual[0]
    assert attribution(_reply(comment=None), actual) is None
    assert attribution(_reply(nodes=trace["nodes"][1:]), actual) is None
    ambiguous = [*trace["nodes"], {**trace["nodes"][0], "skill_id": 8}]
    assert attribution(_reply(nodes=ambiguous), [*actual, *wrong]) is None


@pytest.mark.parametrize("action,target,merge", [
    ("append", "body", "existing"), ("replace", "body", None), ("merge", "body", None),
    ("skip", "body", None), ("append", "description", None), ("append", "script", None),
])
def test_native_excludes_non_append_patches(monkeypatch, action, target, merge):
    from management.services.evolution import online_skills as skills

    rows = [{"action": action, "target": target, "merge_target": merge, "content": "Never append."},
            {"action": "append", "target": "body", "content": "Group payments by currency first."}]

    async def model(**options):
        text = str(options["messages"])
        assert "Subtotal per currency" in text and "ledger" in text and "Total the payments." in text
        return json.dumps(rows)

    monkeypatch.setattr(skills, "invoke_chat_messages", model)
    binding = SimpleNamespace(model_id=5, alias="local")
    target_skill = {"name": "refund", "binding_id": 9, "skill_id": 9, "value": "Total the payments.",
                    "component": "skill_content", "field_path": "content"}
    delta = asyncio.run(skills.generate_body(_reply(), target_skill, binding))
    assert delta["before"] == target_skill["value"] and delta["binding_id"] == 9
    assert delta["after"].startswith(delta["before"]) and "Never append." not in delta["after"]
    assert delta["after"].count("Group payments by currency first.") == 1
    assert "score" not in delta


def test_closed_epoch_does_not_reopen(monkeypatch):
    from management.services.evolution import online

    def denied(*args, **kwargs):
        assert kwargs["automatic"] is True
        raise AppException(ErrorCode.AGENT_EVOLUTION_CONFLICT, details={"reason": "epoch_changed"})

    monkeypatch.setattr(online, "load_reply_trace", denied)
    monkeypatch.setattr(online, "_reserve", lambda *a: pytest.fail("Old admission created a task"))
    assert asyncio.run(online.analyze_automatic(_reply()["source"], "owner", "team")) is None


def test_new_skill_draft_does_not_save_or_mount(monkeypatch):
    from management.services.evolution import online_skills as skills

    def prepare(req, user_id, tenant_id, language):
        assert not req.persist_history and "ledger" in req.query and "320" not in req.query
        return req

    async def events(*args):
        for item in [{"type": "skill_metadata", "name": "ledger-check", "description": "Check balances"},
                     {"type": "skill_body", "content": "Compare balances."}, {"type": "done"}]:
            yield "data: " + json.dumps(item) + "\n\n"

    monkeypatch.setattr(skills, "prepare_nl2skill_snapshot", prepare)
    monkeypatch.setattr(skills, "create_nl2skill_stream", events)
    delta = asyncio.run(skills.new_draft({"summary": "Reconcile ledger", "steps": ["Read ledger"]}, "owner", "team"))
    assert delta == {"component": "new_skill", "field_path": "SKILL.md", "before": None,
                     "after": {"name": "ledger-check", "description": "Check balances", "content": "Compare balances."}}


def test_only_current_automatic_admission_can_reserve_one_task(monkeypatch):
    from contextlib import nullcontext
    from unittest.mock import MagicMock

    from management.services.evolution import online

    existing = []
    session = MagicMock()
    session.scalars.side_effect = lambda *_: iter(existing)
    monkeypatch.setattr(online, "get_db_session", lambda: nullcontext(session))
    monkeypatch.setattr(online, "actor_roles", lambda *a: ["OPS", "DEV"])
    monkeypatch.setattr(online, "resolve_source", lambda *a, **k: None)
    reply = _reply(agent_name="Agent", run_id="r1", epoch=1, core="jiuwen", executions=["first"])

    def load(source, user, tenant, *, automatic):
        assert automatic and (source, user, tenant) == (reply["source"], "owner", "team")
        return reply

    monkeypatch.setattr(online, "load_reply_trace", load)
    monkeypatch.setattr(online, "admitted_epoch", lambda *a: 2)
    queue = []
    monkeypatch.setattr(online.runner, "dispatch", lambda *args: queue.append(args))

    def create(session, cls, user, tenant, **fields):
        task = cls(task_id=11, created_by=user, tenant_id=tenant, **fields)
        existing.append(task)
        return task

    monkeypatch.setattr(online.db, "create", create)
    assert asyncio.run(online.analyze_automatic(reply["source"], "owner", "team")) is None
    assert not existing and not queue
    monkeypatch.setattr(online, "admitted_epoch", lambda *a: 1)
    for _ in range(2):
        assert asyncio.run(online.analyze_automatic(reply["source"], "owner", "team")) == (11, "auto")
    assert len(queue) == 1 and queue[0][2] == "owner"
    task, = existing
    assert task.created_by == task.snapshot["owner_user_id"] == task.snapshot["requested_by"] == "owner"
    assert task.trigger == "auto" and task.source_epoch == 1


def test_legacy_manual_retry_uses_original_private_task_and_source(monkeypatch):
    from contextlib import nullcontext

    from management.services.evolution import online

    reply = _reply()
    task = SimpleNamespace(task_id=11, status="FAILED", kind="online", trigger="manual", created_by="ops",
                           snapshot={"source": reply["source"], "owner_user_id": "owner", "requested_by": "ops"},
                           suggestion=None)
    monkeypatch.setattr(online.db, "locked", lambda *args: nullcontext((None, task)))
    monkeypatch.setattr(online.db, "history", lambda *args: [])
    monkeypatch.setattr(online.db, "create", lambda *a, **kw: pytest.fail("Retry created another task"))
    queue = []
    monkeypatch.setattr(online.runner, "dispatch", lambda *args: queue.append(args))

    def load(source, user, tenant, *, automatic):
        assert not automatic and (source, user, tenant) == (reply["source"], "ops", "team")
        return reply

    monkeypatch.setattr(online, "load_reply_trace", load)
    with pytest.raises(AppException) as denied:
        asyncio.run(online.handle(11, "retry", "owner", "team"))
    assert denied.value.http_status == 404 and not queue
    asyncio.run(online.handle(11, "retry", "ops", "team"))
    assert task.status == "QUEUED" and task.trigger == "manual"
    assert queue == [(online._run, 11, "ops", "team", reply)]


def test_explicit_request_takes_only_matching_queued_automatic_analysis(monkeypatch):
    from contextlib import nullcontext
    from unittest.mock import MagicMock

    from management.services.evolution import online

    reply = _reply(agent_name="Agent", run_id="r1", epoch=None, core="jiuwen", executions=["first"])
    source = reply["source"]
    queued = SimpleNamespace(task_id=1, snapshot={"source": source}, status="QUEUED", trigger="auto",
                             source_epoch=3, created_by="owner")
    rows = [queued]
    session = MagicMock()
    session.scalars.side_effect = lambda *_: iter(rows)
    session.scalar.return_value = queued
    monkeypatch.setattr(online, "get_db_session", lambda: nullcontext(session))
    monkeypatch.setattr(online, "actor_roles", lambda *a: ["OPS"])
    monkeypatch.setattr(online, "resolve_source", lambda *a, **kw: reply)
    monkeypatch.setattr(online, "admitted_epoch", lambda *a: 3)
    monkeypatch.setattr(online.db, "touch", lambda row, user, **fields: vars(row).update(fields))

    def create(session, cls, owner, tenant, **fields):
        rows.append(cls(task_id=len(rows) + 1, created_by=owner, tenant_id=tenant, **fields))
        return rows[-1]

    monkeypatch.setattr(online.db, "create", create)
    request = dict(request_id="r1", action="draft_skill", objective="Summarize totals")
    assert online._reserve(reply, request) == (1, "manual", False)
    assert queued.snapshot["action"] == "draft_skill" and queued.trigger == "manual"
    queued.status = "COMPLETED"
    assert online._reserve(reply, request) == (1, "manual", False)
    with pytest.raises(AppException):
        online._reserve(reply, dict(request, action="suggest"))
    assert online._reserve(reply, dict(request, request_id="r2", objective="Group dates")) == (2, "manual", True)
    assert queued.snapshot["objective"] == request["objective"]


def test_reflection_includes_rejections_and_feedback_without_tools():
    from management.services.evolution.online import should_investigate

    text = _reply(nodes=[], comment=None, opinion_flag=None)
    assert not should_investigate(text)
    assert should_investigate(dict(text, comment="missing details"))
    assert should_investigate(dict(text, nodes=[{"rejection": {"reason": "arguments_required"}}]))
    assert should_investigate(_reply(comment=None, opinion_flag=None))


def test_wakeups_require_business_source_and_consent(monkeypatch):
    from management.services.conversation import reply_wakeup
    from management.services.evolution import online

    triggered = []

    async def analyze(source, user, tenant):
        triggered.append((source, user, tenant))

    def resolve(user, tenant, **ref):
        return _reply()["source"] if ref.get("run_id") == "r1" or ref.get("trajectory_id") == "first" else None

    monkeypatch.setattr(reply_wakeup, "eligible_source", resolve)
    monkeypatch.setattr(online, "analyze_automatic", analyze)
    monkeypatch.setattr(reply_wakeup.environment, "TRAJECTORY_READ_ENABLED", False)
    reply_wakeup.notify_run("r1", "owner", "team")
    assert not reply_wakeup._pending
    monkeypatch.setattr(reply_wakeup.environment, "TRAJECTORY_READ_ENABLED", True)

    async def events():
        reply_wakeup.notify_run("r1", "owner", "team")
        reply_wakeup.notify_run("debug", "owner", "team")
        reply_wakeup.notify_reply(_reply()["source"], "owner", "team")
        await reply_wakeup._analyze("owner", "team", trajectory_id="first")
        await asyncio.gather(*reply_wakeup._pending)

    asyncio.run(events())
    assert triggered == [(_reply()["source"], "owner", "team")] * 3 and not reply_wakeup._pending


@pytest.mark.parametrize("first", ["run_id", "trajectory_id"])
def test_wakeup_joins_either_order_and_rechecks_the_current_revision(monkeypatch, first):
    from management.services.conversation import reply_wakeup
    from management.services.evolution import online

    source = _reply()["source"]
    seen, deliveries = set(), []

    def resolve(user, tenant, **ref):
        assert (user, tenant) == ("owner", "team")
        seen.update(ref)
        return dict(source) if "run_id" in seen else None

    async def analyze(item, user, tenant):
        if "trajectory_id" in seen:
            deliveries.append((item, user, tenant))

    monkeypatch.setattr(reply_wakeup, "eligible_source", resolve)
    monkeypatch.setattr(online, "analyze_automatic", analyze)

    async def events():
        second = "trajectory_id" if first == "run_id" else "run_id"
        await reply_wakeup._analyze("owner", "team", **{first: "first"})
        assert not deliveries
        source["feedback_revision"] = 2
        await reply_wakeup._analyze("owner", "team", **{second: "second"})
        source["feedback_revision"] = 3
        await reply_wakeup._analyze("owner", "team", source=dict(source))
        await reply_wakeup._analyze("owner", "team", trajectory_id="second")

    asyncio.run(events())
    assert deliveries == [({**source, "feedback_revision": rev}, "owner", "team") for rev in (2, 3, 3)]


def test_retired_manual_route_requires_offline_evolution_without_reading_trace(monkeypatch):
    from pydantic import ValidationError

    from management.api.evolution import tasks
    from management.services.evolution import online

    source = _reply()["source"]
    newer = dict(source, feedback_revision=2)
    with pytest.raises(ValidationError):
        tasks.SingleReply(sources=[])
    monkeypatch.setattr(online, "load_reply_trace", lambda *a, **kw: pytest.fail("Unexpected trace read"))
    monkeypatch.setattr(online.runner, "dispatch", lambda *a: pytest.fail("Unexpected dispatch"))
    for sources in ([source], [newer, source], [source, dict(source, assistant_message_id=68)]):
        with pytest.raises(AppException) as error:
            asyncio.run(tasks.analyze(tasks.SingleReply(sources=sources), ("ops", "team")))
        assert error.value.http_status == 422 and error.value.error_code == ErrorCode.AGENT_EVOLUTION_INVALID
        assert error.value.details == {"reason": "manual_online_retired"}
        assert "offline" in error.value.message


@pytest.mark.parametrize("decision,visible,reason", [
    (dict(reusable=True, equivalent=True, steps=["Total the payments"]), True, "equivalent_skill"),
    (dict(reusable=False, equivalent=True), True, "equivalent_skill"),
    (dict(reusable=True, equivalent=False, steps=["Total"], proposed_name="Ledger"), True, "equivalent_skill"),
    (dict(reusable=False), True, "no_new_skill"),
    (dict(reusable=False, equivalent=True), False, "no_new_skill"),
])
def test_no_duplicate_new_skill_for_equivalent_workflow(monkeypatch, decision, visible, reason):
    from management.services.evolution import online_skills as skills

    catalog = [dict(name="ledger", description="Subtotal payments")] if visible else []

    async def judge(reply, model, instruction, facts):
        assert facts["existing_skills"] == catalog
        return decision

    monkeypatch.setattr(skills, "_visible", lambda *args: catalog)
    monkeypatch.setattr(skills, "_model", lambda tenant: SimpleNamespace(model_id=7))
    monkeypatch.setattr(skills, "_judge", judge)
    signal = _reply(comment=None, opinion_flag="Y")
    assert asyncio.run(skills._new_plan(signal, {})) == (None, None, reason)


@pytest.mark.parametrize("reopened", [False, True])
def test_feedback_during_generation_replaces_only_the_same_admitted_reply(monkeypatch, reopened):
    from contextlib import nullcontext

    from management.services.evolution import online

    reply = _reply(comment=None, opinion_flag=None)
    task = SimpleNamespace(status="QUEUED", task_id=1, created_by="owner", tenant_id="team", trigger="auto",
                           snapshot={"source": reply["source"]}, source_epoch=1, suggestion=None)
    attempt = SimpleNamespace()
    events = []
    current = {"source": reply["source"], "comment": None, "opinion_flag": None, "epoch": 1}
    monkeypatch.setattr(online.db, "locked", lambda *a: nullcontext((None, task)))
    monkeypatch.setattr(online.db, "history", lambda *a: [(attempt, None)])
    monkeypatch.setattr(online.runner, "add_attempt", lambda *a, **k: attempt)
    monkeypatch.setattr(online.runner, "save_candidate", lambda *a: pytest.fail("Discard stale candidate"))
    monkeypatch.setattr(online.db, "touch", lambda row, user, **fields: vars(row).update(fields))
    monkeypatch.setattr(online, "admitted_feedback", lambda *a: dict(current))

    async def analyze(evidence):
        events.append(evidence["comment"])
        if len(events) == 1:
            current.update(source={**reply["source"], "feedback_revision": 2}, opinion_flag="N",
                           comment="Use currency groups", epoch=3 if reopened else 1)
            return dict(kind="new_skill", title="Old", summary="stale"), {"after": "obsolete"}, None
        assert evidence["source"]["feedback_revision"] == 2
        return None, None, "unclear_skill"

    monkeypatch.setattr(online, "propose", analyze)
    asyncio.run(online._run(1, reply, "owner", "team"))
    assert task.suggestion is None
    if reopened:
        assert events == [None] and task.status == "CANCELLED"
    else:
        assert events == [None, "Use currency groups"]
        assert task.status == "NO_IMPROVEMENT" and task.snapshot["source"]["feedback_revision"] == 2


@pytest.mark.parametrize("mode", ["ok", "unfinished", "bad_path", "missing_ref", "forbidden", "text"])
def test_script_draft_preserves_chunks_only_on_complete_authorized_package(monkeypatch, mode):
    from management.services.evolution import online_skills as skills

    path = "scripts/../fee.py" if mode == "bad_path" else "scripts/fee.py"
    body = "Calculate" if mode == "missing_ref" else 'Pass --data JSON <use_script path="scripts/fee.py" />'
    script = 'import argparse, json\np = argparse.ArgumentParser()\np.add_argument("--data")\nprint(json.loads(p.parse_args().data))\n'
    if mode == "forbidden":
        script = "import subprocess\n" + script

    async def events(*args):
        for item in [dict(type="skill_metadata", name="fee", description="Fee", tags=["finance"]),
                     dict(type="skill_body", content=body),
                     dict(type="file_content", path=path, content=script[:6]),
                     dict(type="file_content", path=path, content=script[6:])]:
            yield "data: " + json.dumps(item)
        if mode != "unfinished":
            yield 'data: {"type":"done"}'

    monkeypatch.setattr(skills, "prepare_nl2skill_snapshot", lambda *args: {})
    monkeypatch.setattr(skills, "create_nl2skill_stream", events)
    request = dict(include_script=mode != "text", summary="Fee")
    if mode == "ok":
        delta = asyncio.run(skills.new_draft(request, "owner", "team"))
        assert delta["after"]["files"] == {path: script} and delta["after"]["tags"] == ["finance"]
    else:
        with pytest.raises(ValueError):
            asyncio.run(skills.new_draft(request, "owner", "team"))
