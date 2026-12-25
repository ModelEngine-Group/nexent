# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""A diagnosis refers to its own authorized sources and tasks only."""

import json
from concurrent.futures import Future
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AgentDraftEditError, AppException
from contracts.system.trajectory_queries import DiagnosisHistoryQuery
from management.db.evolution import diagnosis as db
from management.services.evolution import attribution, diagnosis_jobs
from management.services.evolution import context, diagnosis_history as service, execution, jiuwen, material, runner
from management.services.evolution.preflight import TaskInput, TraceInput, TraceStart


@pytest.fixture
def report(monkeypatch):
    run = dict(status="COMPLETED", agent_id=9, agent_version_no=3, agent_name="Delivery",
               agent_evaluation_id=12, evaluation_set_id=20, evaluation_set_name="Fees",
               evaluator_config=dict(evaluator_ids=[88], private_token="private"))
    row = dict(evaluation_set_case_id=40, inputs=dict(query="Calculate fees for a cold order"),
               label=dict(answer="50"), predict=dict(answer="30"))
    source = dict(agent_evaluation_id=12, agent_evaluation_case_id=14)
    finding = dict(id="1.1", cause="member_harness", phenomenon="漏计保温箱",
                   verification="按仓补计", evidence=[source], expected="", counterevidence=[])
    item = dict(agent_id=9, agent_version_no=3, source_type="evaluation", findings=[finding], source=source)
    saved = dict(request={}, report=dict(history_id=5, items=[item]))
    monkeypatch.setattr(service, "authorize_history", lambda *args: (run, [row]))
    monkeypatch.setattr(service.diagnosis, "detail", lambda *args: saved)
    monkeypatch.setattr(service, "require_agent_draft_edit", lambda **kwargs: {})
    return saved, finding, run, source


def config(**kwargs):
    return dict(title="Fees", agent_id=9, agent_version_no=3,
                diagnosis=dict(history_id=5, finding_ids=["1.1"]), **kwargs)


def test_selection_and_history_membership(report):
    saved, finding, run, source = report
    request = TraceInput(**config(trace_sources=[source]))
    current, [(item, selected)] = service.selection(request, "owner", "tenant")
    assert current["evaluation_set_id"] == 20 and current["evaluator_config"]["evaluator_ids"] == [88]
    assert "private_token" not in current["evaluator_config"]
    assert item["question"].startswith("Calculate") and item["reference"] == "50" and item["answer"] == "30"
    assert item["evaluation_set_case_id"] == 40 and selected["id"] == "1.1"
    for field, value in (("agent_id", 1), ("agent_version_no", 6)):
        with pytest.raises(AppException):
            service.selection(request.model_copy(update={field: value}), "owner", "tenant")
    request.diagnosis.finding_ids = ["2.1"]
    with pytest.raises(AppException):
        service.selection(request, "owner", "tenant")
    with pytest.raises(ValidationError):
        TraceInput(title="Fees", agent_id=9, agent_version_no=3, trace_sources=[source])


@pytest.mark.parametrize("block", ["platform", "denied", "missing"])
def test_non_actionable_findings_are_rejected(monkeypatch, report, block):
    saved, finding, run, source = report
    if block == "platform":
        finding.update(owner="平台运维")
    elif block == "denied":
        def denied(**kwargs):
            raise AgentDraftEditError("agent_read_only")
        monkeypatch.setattr(service, "require_agent_draft_edit", denied)
    else:
        finding["phenomenon"] = "日志缺失"
    with pytest.raises(AppException):
        service.selection(TraceInput(**config(trace_sources=[source])), "owner", "tenant")
    assert finding["blocked"] == ("readOnly" if block == "denied" else "manual")


def test_keyword_search_precedes_pagination(monkeypatch, report):
    saved, *_ = report
    def read(user, tenant, cursor, limit, *filters):
        return 33, [dict(history_id=i, snapshot=saved) for i in range(cursor, min(33, cursor + limit))]
    monkeypatch.setattr(service.diagnosis, "history", read)
    def page(query):
        return service.history("owner", "tenant", 30, 10, since=None, until=None, source=None, result=None,
                               keyword=query, agent="DELIV")
    assert [r["history_id"] for r in page("cold")["items"]] == [30, 31, 32]
    assert page("补计")["total"] == 0
    assert page("保温箱")["total"] == 33
    assert page("private")["total"] == 0


def test_history_queries_bind_each_caller_and_recheck_unavailable_sources(monkeypatch, report):
    saved, *_ = report
    calls = []

    def read(user, tenant, cursor, limit, *filters):
        calls.append(("read", user, tenant, cursor, limit))
        return 7, [{"history_id": 4, "snapshot": saved, "summary": {"findings": 1}}]

    def deny(snapshot, user, tenant):
        assert snapshot is saved
        calls.append(("authorize", user, tenant))
        raise AppException(ErrorCode.COMMON_FORBIDDEN)

    monkeypatch.setattr(service.diagnosis, "history", read)
    monkeypatch.setattr(service, "authorize_history", deny)
    first = service.queries_for("owner", "alpha")
    second = service.queries_for("viewer", "beta")
    query = DiagnosisHistoryQuery(offset=3, limit=1, agent="  ", keyword="  ")
    for bound, user, tenant in ((first, "owner", "alpha"), (second, "viewer", "beta"), (first, "owner", "alpha")):
        assert bound.query(query) == {
            "total": 7,
            "items": [{"history_id": 4, "summary": {"findings": 1}, "unavailable": True}],
        }
        assert calls[-2:] == [("read", user, tenant, 3, 1), ("authorize", user, tenant)]


def test_history_query_counts_only_authorized_matches_across_batches(monkeypatch, report):
    saved, *_ = report
    read_batches = []
    authorized = service.authorize_history
    since = datetime(2026, 1, 1, tzinfo=UTC)
    until = since + timedelta(days=1)

    def read(user, tenant, cursor, limit, *filters):
        assert (user, tenant) == ("ops", "alpha")
        assert filters == (since, until, "evaluation", "findings")
        read_batches.append((cursor, limit))
        return 28, [{"history_id": i, "snapshot": {**saved, "id": i}} for i in range(cursor, min(28, cursor + limit))]

    def check(snapshot, user, tenant):
        assert (user, tenant) == ("ops", "alpha")
        if snapshot["id"] in (0, 24, 26):
            raise AppException(ErrorCode.COMMON_RESOURCE_NOT_FOUND)
        return authorized(snapshot, user, tenant)

    monkeypatch.setattr(service.diagnosis, "history", read)
    monkeypatch.setattr(service, "authorize_history", check)
    request = DiagnosisHistoryQuery(
        offset=22,
        limit=2,
        since=since,
        until=until,
        source="evaluation",
        result="findings",
        agent=" DELIv ",
        keyword=" COLD ",
    )
    page = service.queries_for("ops", "alpha").query(request)
    assert read_batches == [(0, 25), (25, 25)]
    assert page["total"] == 25
    assert [row["history_id"] for row in page["items"]] == [23, 25]
    assert all(set(row) == {"history_id", "title", "agents"} for row in page["items"])


def test_history_query_does_not_return_partial_results_after_read_failure(mocker, report):
    saved, *_ = report
    batch = [{"history_id": i, "snapshot": saved} for i in range(25)]
    read = mocker.patch.object(service.diagnosis, "history", side_effect=[(26, batch), TimeoutError("database")])
    with pytest.raises(TimeoutError, match="database"):
        service.queries_for("ops", "alpha").query(DiagnosisHistoryQuery(keyword="cold", limit=1))
    assert read.call_count == 2


def test_history_http_and_legacy_entry_points_dispatch_the_same_typed_query(mocker):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    # isort: split
    from management.api.evolution import attribution as api
    from management.api.evolution.tasks import identity

    caller = ("ops", "alpha")
    page = {"items": [{"history_id": 72}], "total": 12}
    bind = mocker.patch.object(service, "queries_for")
    bind.return_value.query.return_value = page
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[identity] = lambda: caller
    filters = {"agent": "  Delivery ", "keyword": "  fees ", "source": "reply", "result": "running"}
    with TestClient(app) as client:
        response = client.get("/attribution/history", params=dict(filters, offset=3, limit=1, tenant_id="other"))
        assert response.status_code == 200 and response.json() == page
        assert response.headers["Cache-Control"] == "no-store"
        assert client.get("/attribution/history", params={"limit": 51}).status_code == 422
    assert service.history(*caller, 3, 1, since=None, until=None, **filters) == page
    expected = DiagnosisHistoryQuery(
        offset=3, limit=1, agent="Delivery", keyword="fees", source="reply", result="running"
    )
    assert bind.call_args_list == [mocker.call(*caller)] * 2
    assert bind.return_value.query.call_args_list == [mocker.call(expected)] * 2


@pytest.mark.parametrize("status", ["RUNNING", "DRAFT", "VALIDATED", "PUBLISHED", "NO_IMPROVEMENT"])
def test_progress_belongs_to_exact_finding(monkeypatch, status):
    task = SimpleNamespace(status=status if status in {"RUNNING", "NO_IMPROVEMENT"} else "COMPLETED",
                           snapshot=config(), task_id=7, selected_candidate_id=9, kind="offline")
    candidate = SimpleNamespace(candidate_id=9, status=status, published_version=4)
    monkeypatch.setattr(service.access, "authorized", lambda *_: True)
    monkeypatch.setattr(service.diagnosis, "related", lambda *_: nullcontext([(task, [candidate])]))
    assert service._progress(5, "owner", "tenant") == {
        "1.1": [dict(task_id=7, status=status, published_version=4 if status == "PUBLISHED" else None)]}


@pytest.fixture
def editable(monkeypatch):
    monkeypatch.setattr(context, "authorize_debug_version", lambda *_: None)
    monkeypatch.setattr(context, "require_edit", lambda *_: None)
    monkeypatch.setattr(context, "search_version_by_version_no", lambda *_: dict(status="PUBLISHED"))
    agent = dict(tenant_id="t", name="Delivery", prompt="Count boxes")
    monkeypatch.setattr(context, "query_agent_snapshot", lambda *_: (agent, [], None))


@pytest.mark.asyncio
async def test_linked_focus_cannot_be_replaced_by_another_case(monkeypatch, report, editable):
    monkeypatch.setattr(execution, "freeze_execution", AsyncMock(return_value=dict(
        prepared=dict(resource=dict(tools=[], skill_refs=[])))))
    cases = [dict(evaluation_set_case_id=i, inputs={"query": str(i)}, label={"answer": "yes"}) for i in [40, 41]]
    monkeypatch.setattr(context, "load_evaluation", lambda *_: (cases, dict(evaluators=[]), []))
    request = TaskInput(**config(source_evaluation_id=12, evaluation_set_id=20,
                                 primary_evaluator_id=88, focus_case_ids=[40]))
    preview, snapshot = await context.resolve(request, "u", "t")
    assert snapshot["case_ids"] == [40, 41] and snapshot["focus_case_ids"] == [40]
    assert snapshot["issues"][0]["cause"] == "漏计保温箱"
    assert snapshot["issues"][0]["expected"] == "按仓补计" and "50" not in str(snapshot["issues"])
    request.focus_case_ids = [41]
    with pytest.raises(AppException):
        await context.resolve(request, "u", "t")


@pytest.mark.asyncio
async def test_draft_without_a_set_rechecks_report_and_freezes_only_authorized_material(monkeypatch, report, editable):
    from management.services.agent.preparation import evaluation_snapshot

    _, _, run, source = report
    run.update(evaluation_set_name=None, evaluation_set_id=None, evaluator_config={"no_set_mode": True})
    monkeypatch.setattr(context, "query_current_version_no", lambda *_: 3)
    prepared = SimpleNamespace(models=SimpleNamespace(llm=SimpleNamespace(model_id=1)),
                               model_dump=lambda **_: dict(resource=dict(tools=[], skill_refs=[])))
    monkeypatch.setattr(evaluation_snapshot, "prepare_evaluation_snapshot", AsyncMock(return_value=prepared))
    request = TraceInput(**config(trace_sources=[source]))
    preview, snapshot = await context.resolve(request, "u", "t")
    assert preview["can_start"] and preview["validation_missing"] == ["evaluator_required", "target_and_control"]
    assert snapshot["resolved_components"] == ["prompt"] and snapshot["source_evaluation_id"] == 12
    assert snapshot["trace_sources"] == [] and not snapshot["case_ids"]
    assert snapshot["evidence"] == [dict(source, input="Calculate fees for a cold order", output="30")]
    store = {}
    def put(tenant, name, value):
        store[name] = value
        return name
    monkeypatch.setattr(material, "put", put)
    monkeypatch.setattr(material, "read", lambda tenant, key: store[key])
    monkeypatch.setattr(runner, "get_db_session", lambda: nullcontext(None))
    tasks, scheduled = [], []
    def create(session, cls, user, tenant, **fields):
        tasks.append(fields)
        return SimpleNamespace(task_id=7)
    monkeypatch.setattr(runner.db, "create", create)
    monkeypatch.setattr(runner, "add_attempt", lambda *a, **k: scheduled.append(a[4]))
    monkeypatch.setattr(runner, "dispatch", lambda *a: scheduled.append(a[1]))
    start = TraceStart(**config(trace_sources=[source]), config_digest=preview["config_digest"])
    assert await runner.start(start, "u", "t") == {"task_id": 7, "status": "QUEUED"}
    assert scheduled == ["GENERATING", 7] and tasks[0]["source_evaluation_id"] == 12
    frozen = tasks[0]["snapshot"]
    assert "evidence" not in frozen and "issues" not in frozen
    assert material.restore_snapshot("t", frozen) == dict(snapshot, asset_ref="asset_ref")
    start.trace_sources[0].agent_evaluation_case_id = 15
    with pytest.raises(AppException):
        await runner.start(start, "u", "t")
    assert len(tasks) == 1


def test_generator_evidence_uses_only_the_current_case(tmp_path):
    rows = [dict(case_id=i, status="VALID", quality_score=0, passed=False, reason="wrong",
                 answer="30", receipt={}) for i in (40, 41, 42)]
    snapshot = dict(diagnosis=dict(history_id=5), targets=[], evaluators=[dict(evaluator_type="llm")],
                    cases=[dict(evaluation_set_case_id=i, inputs=dict(query=str(i))) for i in (40, 41, 42)],
                    focus_case_ids=[40, 41], issues=[dict(case_id=40, cause="fees"), dict(case_id=41, cause="refund")])
    jiuwen.export_batch(tmp_path, snapshot, rows, [])
    for i in (40, 41, 42):
        reason = json.loads((tmp_path / "cases" / str(i) / "result.json").read_text(encoding="utf8"))["evaluation"]["reason"]
        if i == 42:
            assert reason == "wrong"
        else:
            assert json.loads(reason)["selected_findings"] == [snapshot["issues"][i - 40]]


def test_progress_marks_rejected_review_and_never_exposes_another_users_link(monkeypatch):
    task = SimpleNamespace(status="COMPLETED", snapshot=config(), task_id=7, selected_candidate_id=None,
                           kind="offline", created_by="owner", stop_reason="review_rejected")
    monkeypatch.setattr(service.diagnosis, "related", lambda *_: nullcontext([(task, [])]))
    assert service._progress(5, "another", "tenant") == {}
    monkeypatch.setattr(service.access, "authorized", lambda *_: True)
    assert service._progress(5, "owner", "tenant")["1.1"][0]["status"] == "REJECTED"

@pytest.fixture
def job_store(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'jobs.db').as_posix()}",
                           execution_options={"schema_translate_map": {"nexent": None}})
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE diagnosis_history_t (history_id INTEGER PRIMARY KEY, "
                             "summary TEXT, snapshot TEXT, created_by TEXT, updated_by TEXT, tenant_id TEXT, "
                             "delete_flag TEXT, create_time TIMESTAMP, update_time TIMESTAMP)")
    monkeypatch.setattr(db, "get_db_session", sessionmaker(engine).begin)
    monkeypatch.setattr(attribution, "authorize_history", lambda *args, **kwargs: (None, []))
    monkeypatch.setattr(attribution, "_load", AsyncMock(return_value=dict(segments=[], agent_name="Demo")))
    body = attribution.Analysis(sources=[dict(conversation_id=1, assistant_message_id=i,
                                             reply_revision=1, feedback_revision=0) for i in (7, 8)])
    yield body
    engine.dispose()


@pytest.fixture
def submitted(monkeypatch, job_store):
    jobs = []

    def schedule(lane, spec, fn, *args):
        assert lane == "evaluation"
        handle = SimpleNamespace(future=Future(), run=lambda: fn(*args))
        jobs.append(handle)
        return handle

    monkeypatch.setattr(diagnosis_jobs.config_thread_manager, "submit", schedule)
    return job_store, jobs


def test_submission_rechecks_permission_before_saving(submitted, monkeypatch):
    body, jobs = submitted

    def deny(*args, **kwargs):
        raise AppException(ErrorCode.COMMON_FORBIDDEN)

    monkeypatch.setattr(attribution, "authorize_history", deny)
    with pytest.raises(AppException):
        diagnosis_jobs.submit(body, "u", "t")
    assert not jobs
    assert db.history("u", "t", 0, 10, None, None, None, None)[0] == 0


@pytest.mark.asyncio
async def test_api_returns_while_worker_is_running(job_store, monkeypatch):
    from fastapi import Response
    from management.api.evolution.attribution import analyze_source

    from nexent.core.concurrency import LanePolicy, ThreadManager

    started, release = Event(), Event()
    manager = ThreadManager("diagnosis-test", {
        name: LanePolicy(name=name, max_workers=1, max_queue_size=1, queue_timeout_seconds=0,
                         cancel_grace_seconds=1, shutdown_grace_seconds=2)
        for name in ("evaluation", "control-io")
    })
    manager.start()
    monkeypatch.setattr(diagnosis_jobs, "config_thread_manager", manager)
    submit = manager.submit
    futures = []

    def observe(lane, *args, **kwargs):
        task = submit(lane, *args, **kwargs)
        if lane == "evaluation":
            futures.append(task.future)
        return task

    async def process(*args, **kwargs):
        started.set()
        assert release.wait(10)
        return dict(status="no_findings", findings=[], missing=[])

    monkeypatch.setattr(manager, "submit", observe)
    monkeypatch.setattr(attribution, "analyze_trace", process)
    response = Response()
    try:
        pending = await analyze_source(job_store, ("u", "t"), response, background=True)
        assert response.status_code == 202 and response.headers["Cache-Control"] == "no-store"
        hid = pending["history_id"]
        assert started.wait(5)
        assert db.detail(hid, "u", "t")["report"]["job_status"] == "running"
    finally:
        release.set()
        try:
            for future in futures:
                future.result(timeout=10)
        finally:
            await manager.shutdown(timeout=10)
    assert db.detail(hid, "u", "t")["report"]["job_status"] == "completed"


def test_background_history_claim_progress_and_terminal_state(submitted, monkeypatch):
    body, jobs = submitted
    pending = diagnosis_jobs.submit(body, "u", "t")
    hid = pending["history_id"]
    assert pending["job_status"] == "queued"
    assert db.detail(hid, "u", "t")["report"]["processed"] == 0
    for identity in [("other", "t"), ("u", "other")]:
        with pytest.raises(AppException):
            db.detail(hid, *identity)
        assert not db.advance(hid, *identity, processed=0)
    observed = []

    async def process(*args, **kwargs):
        state = db.detail(hid, "u", "t")["report"]
        observed.append((state["job_status"], state["processed"]))
        return dict(status="no_findings", findings=[], missing=[])

    monkeypatch.setattr(attribution, "analyze_trace", process)
    jobs[0].run()
    jobs[0].run()
    assert observed == [("running", 0), ("running", 1)]
    assert not db.advance(hid, "u", "t")
    final = db.detail(hid, "u", "t")["report"]
    assert final["job_status"] == "completed" and final["history_id"] == hid
    assert final["create_time"] == pending["create_time"]
    assert [item["status"] for item in final["items"]] == ["no_findings", "no_findings"]
    assert db.history("u", "t", 0, 10, None, None, None, "running")[0] == 0


@pytest.mark.parametrize("reason", ["exception", "cancel", "stalled", "capacity"])
def test_background_failure_is_saved_and_retry_is_independent(submitted, reason, monkeypatch):
    body, jobs = submitted
    with monkeypatch.context() as patch:
        if reason == "capacity":
            def full(*args):
                raise RuntimeError("queue full")
            patch.setattr(diagnosis_jobs.config_thread_manager, "submit", full)
        hid = diagnosis_jobs.submit(body, "u", "t")["history_id"]
        if reason == "exception":
            jobs[0].future.set_exception(RuntimeError("secret"))
        elif reason == "cancel":
            jobs[0].future.cancel()
        elif reason == "stalled":
            assert db.advance(hid, "u", "t", processed=0)
            later = db.utcnow() + timedelta(minutes=31)
            patch.setattr(db, "utcnow", lambda: later)
        saved = db.detail(hid, "u", "t")
        assert saved["report"]["job_status"] == "failed"
        assert all(item["missing"] == ["analysis_failed"] for item in saved["report"]["items"])
    retry = diagnosis_jobs.submit(attribution.Analysis.model_validate(saved["request"]), "u", "t")
    assert retry["history_id"] != hid
    assert db.detail(hid, "u", "t")["report"]["job_status"] == "failed"
    assert db.history("u", "t", 0, 10, None, None, None, "running")[0] == 1


def test_user_expectation_requires_explicit_answer():
    assert service._explicit_expectation("正确答案：50", "按规则核实") == "50"
    assert service._explicit_expectation(None, "Expected output: 0") == "0"
    assert service._explicit_expectation("冷链每仓加一个箱，每箱10元") is None
    assert service._explicit_expectation("正确答案：50", "期望输出：30") is None
