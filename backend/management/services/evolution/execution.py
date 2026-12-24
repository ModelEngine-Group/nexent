# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Run a frozen assessment through the normal signed AgentOS evaluation path."""

import hashlib
import json
from contextlib import closing
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

from contracts.evolution_skill import ScriptGrant, script_digest
from agentos.protocol import (
    ANALYSIS_TOOL_BINDING_PREFIX, KNOWLEDGE_TOOL_BINDING_PREFIX, EvaluationAgentRun, EvaluationAnalysisTool,
    EvaluationFileTool, EvaluationSkillTool, EvolutionScope, PreparedEvaluationRun,
)
from contracts.constants.constants import MAX_TURNS_PER_SESSION
from agentos.errors import RuntimeUpstreamError
from contracts.evaluation.requests import EvalCaseStatus, EvalPassStatus, EvalRunStatus
from web.server.agent_attachments import validate_attachment_references
from web.server.agent_attachment_input import build_evaluation_input
from tools.local.execution import LOCAL_SDK_TOOL_CLASSES, local_tool_binding_name
from management.db.evaluation import runs
from management.services.agent.preparation.evaluation_snapshot import prepare_evaluation_snapshot
from management.services.agent.runtime.client import _agentos_client, _run_prepared_evaluation_with_auth_retry
from management.services.evolution.preflight import digest, expand_cases
from management.services.evolution.scoring import assess_case, check_effects, check_joint_skill
from nexent.core.agents.cores.jiuwen.parallel import is_read_only_tool
from nexent.core.concurrency import run_blocking
from nexent.multi_modal.utils import parse_s3_url


def is_runtime_mismatch(exc):
    """Only a mismatched frozen runtime requires a new baseline."""
    if isinstance(exc, ValueError):
        return str(exc) == "runtime_mismatch"
    if not isinstance(exc, RuntimeUpstreamError) or exc.status_code != 409:
        return False
    try:
        return json.loads(exc.content)["message"]["code"] == "AGENTOS_RUNTIME_MISMATCH"
    except (ValueError, TypeError, KeyError):
        return False


def session_plan(cases, ids):
    selected = expand_cases(cases, ids)
    if not ids or not set(ids).issubset({row["evaluation_set_case_id"] for row in selected}):
        raise ValueError("invalid_case_selection")
    groups = {}
    for row in selected:
        key = row.get("session_id") or ("single", row["evaluation_set_case_id"])
        groups.setdefault(key, []).append(row)
    for turns in groups.values():
        turns.sort(key=lambda c: c.get("turn_order") or 0)
        if turns[0].get("session_id"):
            if len(turns) > MAX_TURNS_PER_SESSION:
                raise ValueError("session_too_long")
            if any(row.get("turn_order") != i for i, row in enumerate(turns, 1)):
                raise ValueError("session_gap")
    return list(groups.values())


def _materials(inputs):
    return [{"url": url, "name": url.rsplit("/", 1)[-1]} for url in inputs.get("attachment_refs") or []]


def _file_digests(urls, user_id, tenant_id):
    from infrastructure.object_storage.client import minio_client

    validate_attachment_references(urls, user_id, tenant_id)
    fingerprints = {}
    for url in urls:
        bucket, key = parse_s3_url(url)
        ok, stream = minio_client.get_file_stream(key, bucket)
        if not ok:
            raise ValueError("missing_attachment")
        with closing(stream):
            checksum = hashlib.sha256()
            for part in iter(lambda: stream.read(1024 * 1024), b""):
                checksum.update(part)
        fingerprints[url] = checksum.hexdigest()
    return fingerprints


async def _files_for(cases, user_id, tenant_id):
    urls = sorted({f["url"] for case in cases for f in _materials(case["inputs"])})
    if not urls:
        return {}
    return await run_blocking("evolution-attachments", _file_digests, urls, user_id, tenant_id,
                              owner="management", lane="control-io")


def _check_resources(resource):
    if resource.external_a2a:
        raise ValueError("external_agent_not_replayable")
    for binding in resource.tools:
        name = binding.tool_id
        if name in {*EvaluationFileTool, *EvaluationSkillTool, *EvaluationAnalysisTool,
                    "knowledge_base_search", "aidp_search", "parallel_executor", "mcp"}:
            # Only the canonical shared AIDP binding is eligible. Runtime rechecks the caller's KDS scope.
            # MCP admission is checked against live readOnlyHint immediately before execution.
            continue
        if name.startswith((ANALYSIS_TOOL_BINDING_PREFIX, KNOWLEDGE_TOOL_BINDING_PREFIX)):
            continue
        local = local_tool_binding_name(name)
        if not is_read_only_tool(SimpleNamespace(source="local", class_name=LOCAL_SDK_TOOL_CLASSES.get(local))):
            raise ValueError("tool_not_replayable")
    for child in resource.subagents:
        _check_resources(child)


def _assets(prepared, attachments):
    return digest({"resource": prepared["resource"], "models": prepared["models"],
                   "attachments": attachments, "language": prepared["language"]})


async def _freeze_workbench(target, user_id, tenant_id):
    from contracts.agent.requests import AgentRequest
    from management.db.conversation.repository import get_conversation
    from management.services.agent.preparation.evaluation_snapshot import prepare_debug_snapshot

    row = await run_blocking(
        "evolution-workbench", get_conversation, target["conversation_id"], user_id, tenant_id,
        owner="management", lane="control-io",
    )
    if not row or row["workbench_config_version"] != target["expected_version"] or not row["workbench_config"]:
        raise ValueError("workbench_changed")
    request = AgentRequest(
        query="", entrypoint="workbench", workbench=row["workbench_config"], is_debug=True,
        model_id=row.get("selected_model_id"), model_parameter_preferences=row.get("model_parameter_preferences"),
    )
    debug = await prepare_debug_snapshot(request, user_id, tenant_id, language="zh", timezone=None)
    if debug is None or debug.workbench is None:
        raise ValueError("workbench_unavailable")
    prepared = PreparedEvaluationRun.model_validate_json(debug.payload.model_dump_json(
        exclude={"debug", "run_id", "runtime_metadata", "workbench_debug", "native_knowledge"},
    ))
    return prepared, debug.workbench.model_dump(mode="json")


async def _run_case(client, payload, workbench, user_id, tenant_id):
    if not workbench or not payload.resource.workbench_skill_refs:
        return await _run_prepared_evaluation_with_auth_retry(client, payload, user_id, tenant_id)
    from contracts.agent.requests import WorkbenchSessionConfig
    from infrastructure.redis.workbench_debug_grant import close_workbench_debug_grant
    from management.services.agent.runtime.client import grant_prepared_debug

    prepared = SimpleNamespace(
        payload=SimpleNamespace(run_id=payload.evolution_scope.workbench_run_id, resource=payload.resource),
        workbench=WorkbenchSessionConfig.model_validate(workbench),
    )
    grant = await grant_prepared_debug(prepared, user_id, tenant_id)
    try:
        return await _run_prepared_evaluation_with_auth_retry(client, payload, user_id, tenant_id)
    finally:
        if grant:
            await run_blocking(
                "close-evolution-workbench-grant", close_workbench_debug_grant, grant.run_id,
                owner="management", lane="control-io",
            )


async def freeze_execution(*, agent_id: int | None, agent_version_no: int | None, cases: list[dict], user_id: str,
                           tenant_id: str, target=None):
    """Freeze signed resource references; never store materialized tools or model credentials."""
    session_plan(cases, [row["evaluation_set_case_id"] for row in cases])
    if any(not (case.get("inputs", {}).get("query") or "").strip() for case in cases):
        raise ValueError("empty_input")
    workbench = None
    if target and target["kind"] == "workbench_mount":
        prepared, workbench = await _freeze_workbench(target, user_id, tenant_id)
    else:
        if target and (target["agent_id"], target["base_version"]) != (agent_id, agent_version_no):
            raise ValueError("agent_version_changed")
        request = EvaluationAgentRun(agent_id=agent_id, version_no=agent_version_no, query="")
        prepared = await prepare_evaluation_snapshot(request, user_id, tenant_id)
        if prepared is None:
            raise ValueError("agent_version_unavailable")
    _check_resources(prepared.resource)
    attachments = await _files_for(cases, user_id, tenant_id)
    profile = await _agentos_client().evaluation_profile(prepared, user_id, tenant_id)
    if profile.get("reason") == "tool_service_unavailable":
        raise ValueError("tool_service_unavailable")
    if not profile["replayable"]:
        raise ValueError("tool_not_replayable")
    payload = prepared.model_dump(mode="json")
    return {
        "agent_id": prepared.resource.agent_id, "agent_version_no": prepared.resource.version_no,
        "workbench": workbench, "core": profile["core"], "runtime_build": profile["runtime_build"],
        "model_ref": {"model_id": prepared.models.llm.model_id, "revision": prepared.models.llm.revision},
        "asset_digest": _assets(payload, attachments), "prepared": payload, "attachments": attachments,
    }


async def _phase_snapshot(snapshot, changes, user_id, tenant_id):
    prepared = PreparedEvaluationRun.model_validate_json(json.dumps(snapshot["prepared"]))
    if _assets(snapshot["prepared"], snapshot["attachments"]) != snapshot["asset_digest"]:
        raise ValueError("snapshot_changed")
    prompt = next((c for c in changes if c["component"] == "prompt"), None)
    if prompt is None:
        return prepared
    # Recompile the authorized copy, then prove that all non-business inputs remain frozen.
    request = EvaluationAgentRun(agent_id=prepared.resource.agent_id, version_no=prepared.resource.version_no, query="")
    candidate = await prepare_evaluation_snapshot(request, user_id, tenant_id, evaluation_prompt=prompt["after"])
    if _without_duty(candidate) != _without_duty(prepared):
        raise ValueError("snapshot_changed")
    return candidate


def _without_duty(run):
    payload = run.model_dump(mode="json")
    options = payload["resource"]["evaluation_options"]
    options["context_items"] = [item for item in options["context_items"] if item["id"] != "system:duty"]
    return payload


def _open_report(snapshot, metadata, scored, user_id, tenant_id):
    private = {}
    if snapshot.get("private_set"):
        metadata["private_task_id"] = metadata["task_id"]
        private["private_task_id"] = metadata["task_id"]
    config = {"evaluator_ids": [snapshot["primary_evaluator_id"], *snapshot.get("required_evaluator_ids", [])],
              "language": snapshot["prepared"]["language"], "evolution": metadata}
    record = runs.create_agent_evaluation(
        tenant_id=tenant_id, agent_id=snapshot["agent_id"], agent_version_no=snapshot["agent_version_no"],
        evaluation_set_id=snapshot["evaluation_set_id"], total=len(scored),
        judge_model_id=snapshot.get("judge_model_id") or snapshot["model_ref"]["model_id"],
        created_by=user_id, evaluator_config=config,
    )
    report = record["agent_evaluation_id"]
    runs.update_agent_evaluation_status(report, tenant_id, EvalRunStatus.RUNNING, updated_by=user_id)
    runs.create_agent_evaluation_cases(tenant_id, report, scored, user_id)
    records = runs.list_agent_evaluation_cases(report, tenant_id, limit=len(scored), **private)["items"]
    return report, {c["evaluation_set_case_id"]: c["agent_evaluation_case_id"] for c in records}


def _write_case(row, evaluation_case_id, tenant_id, user_id):
    valid = row["status"] == "VALID"
    evolution = {k: row[k] for k in ("case_id", "status", "quality_score", "required_passed", "scores", "reason")}
    evolution["evidence_ref"] = row["receipt"]["execution_id"]
    runs.update_agent_evaluation_case_result(
        evaluation_case_id, tenant_id, EvalCaseStatus.COMPLETED if valid else EvalCaseStatus.FAILED,
        predict={"answer": row["answer"], "evolution": evolution},
        score={s["name"]: s["raw_score"] for s in row["scores"] if s["status"] == "VALID"},
        reason=json.dumps({s["name"]: s["reason"] for s in row["scores"]}, ensure_ascii=False),
        error_message=None if valid else row["reason"], updated_by=user_id,
        pass_status=(EvalPassStatus.PASS if row["passed"] else EvalPassStatus.FAIL) if valid else None,
    )


async def execute_phase(*, task_id: int, attempt_id: int, phase: str, snapshot: dict, tenant_id: str, user_id: str,
                        candidate_id=None, cumulative_diff=None, case_ids=None, target_ids=None, is_cancelled=None,
                        delta=None, new_skill=None, completed=None, checkpoint=None):
    completed = completed or {}
    ids = set(snapshot["case_ids"] if case_ids is None else case_ids)
    plan = session_plan(snapshot["cases"], ids)
    scored = [row for turns in plan for row in turns if row["evaluation_set_case_id"] in ids]
    changes = cumulative_diff or []
    baseline = await _phase_snapshot(snapshot, changes, user_id, tenant_id)
    metadata = {"task_id": task_id, "attempt_id": attempt_id, "candidate_id": candidate_id,
                "phase": phase, "target_case_ids": sorted(target_ids or ids)}
    report, report_cases = _open_report(snapshot, metadata, scored, user_id, tenant_id)
    rows = []
    agent_runs = 0
    current = None
    step = "prepare"
    scored_count = 0

    def persist(row):
        nonlocal scored_count
        _write_case(row, report_cases[row["case_id"]], tenant_id, user_id)
        rows.append(row)
        scored_count += int(row["status"] == "VALID")
        runs.update_agent_evaluation_status(report, tenant_id, EvalRunStatus.RUNNING,
                                            updated_by=user_id, progress_done=scored_count)

    client = _agentos_client()
    try:
        for session in plan:
            history = []
            for index, case in enumerate(session):
                current = case
                step = "prepare"
                execution_id = None
                # Shared cases may supply a distinct note for each turn. Private
                # trace drafts carry the preceding conversation on every row.
                private = (case.get("source_ref") or {}).get("task_id")
                if (not index or not private) and (prefix := case["inputs"].get("context")):
                    history.append(SimpleNamespace(role="user", content=prefix, minio_files=[]))
                if is_cancelled and is_cancelled():
                    raise ValueError("cancelled")
                case_id = case["evaluation_set_case_id"]
                previous = completed.get(str(case_id))
                if previous:
                    if case_id in ids:
                        persist(previous)
                    history.extend(_history(case["inputs"], previous["answer"]))
                    continue
                query = case["inputs"]["query"]
                files = _materials(case["inputs"])
                model_input = build_evaluation_input(query, files, history, user_id, tenant_id)
                refs = [*model_input.attachment_refs, *(ref for turn in model_input.history for ref in turn.attachment_refs)]
                scope = EvolutionScope(
                    attachment_digests={ref.url: snapshot["attachments"][ref.url] for ref in refs},
                    task_id=task_id, attempt_id=attempt_id, candidate_id=candidate_id, phase=phase,
                    case_id=case_id, expected_core=snapshot["core"], expected_runtime_build=snapshot["runtime_build"],
                    asset_digest=snapshot["asset_digest"], changes=changes, new_skill=new_skill,
                    script_grants=script_grants(snapshot.get("targets", []), changes, new_skill, candidate_id),
                    workbench_run_id=uuid4().hex if snapshot.get("workbench") else None,
                )
                payload = baseline.model_copy(update={
                    "input": model_input, "conversation_id": -((report << 64) | case_id), "evolution_scope": scope,
                })
                step = "execute"
                agent_runs += 1
                result = await _run_case(client, payload, snapshot.get("workbench"), user_id, tenant_id)
                if is_cancelled and is_cancelled():
                    raise ValueError("cancelled")
                step = "receipt"
                receipt = verified_receipt(result, scope)
                execution_id = receipt.get("execution_id")
                answer = receipt["root_answer"]
                if case_id in ids:
                    step = "score"
                    row = await assess_case(
                        snapshot, case, receipt, result.events, history, user_id, tenant_id,
                    )
                    persist(row)
                else:
                    row = dict(case_id=case_id, status="VALID", answer=answer)
                current = None
                step = "checkpoint"
                if checkpoint and row["status"] == "VALID":
                    checkpoint(row, report)
                history.extend(_history(case["inputs"], answer))
        current = None
        step = "effects"
        statuses = [row["status"] for row in rows]
        check_effects(rows, changes, set(target_ids or ids), delta=delta, full=phase == "FULL_EVAL")
        if new_skill:
            check_joint_skill(rows, new_skill, snapshot["case_groups"])
        # Phase-wide evidence can invalidate a previously scored case.
        for old, row in zip(statuses, rows, strict=True):
            if old != row["status"]:
                _write_case(row, report_cases[row["case_id"]], tenant_id, user_id)
    except BaseException as exc:
        exc.agent_runs = agent_runs
        exc.report_ref = report
        exc.attempt_id = attempt_id
        exc.phase = phase
        code = execution_error(exc)
        failure = dict(step=step, completed=scored_count, total=len(scored))
        if current is not None and code != "cancelled":
            cid = current["evaluation_set_case_id"]
            failure.update(case_id=cid, prefix=cid not in ids, turn=current.get("turn_order"))
            execution_id = execution_id or getattr(exc, "execution_id", None)
            if execution_id:
                failure["execution_id"] = execution_id
            if cid in ids:
                runs.update_agent_evaluation_case_result(
                    report_cases[cid], tenant_id, EvalCaseStatus.FAILED, error_message=code, updated_by=user_id,
                )
        exc.failure = failure
        passed = sum(row["passed"] for row in rows)
        runs.update_agent_evaluation_status(
            report, tenant_id, EvalRunStatus.FAILED, updated_by=user_id, progress_done=scored_count,
            pass_count=passed, fail_count=scored_count - passed, error_message=code,
        )
        raise
    status = next((row["status"] for row in rows if row["status"] != "VALID"), "VALID")
    total = len(rows)
    scored_count = sum(row["status"] == "VALID" for row in rows)
    passed = sum(row["passed"] for row in rows)
    runs.update_agent_evaluation_status(
        report, tenant_id, EvalRunStatus.COMPLETED if status == "VALID" else EvalRunStatus.FAILED,
        updated_by=user_id, progress_done=scored_count, pass_count=passed, fail_count=scored_count - passed,
        score_overall=sum(row["quality_score"] for row in rows) / total if status == "VALID" else None,
    )
    return {"report_ref": report, "cases": rows, "agent_runs": agent_runs, "status": status}


def script_grants(targets, changes, draft, candidate_id):
    """Derive grants from the frozen scope, including baseline runs with no edits."""
    grants = []
    for target in targets:
        if target["component"] != "skill_script":
            continue
        identity = {k: target[k] for k in ("binding_id", "skill_id")}
        path = target["field_path"]
        text = next((d["after"] for d in changes if d["component"] == "skill_script"
                     and d["field_path"] == path and all(d[k] == v for k, v in identity.items())), target["value"])
        grants.append(ScriptGrant(**identity, path=path, sha256=script_digest(text)))
    for path, text in ((draft or {}).get("files") or {}).items():
        grants.append(ScriptGrant(candidate_id=candidate_id, path=path, sha256=script_digest(text)))
    return grants


def execution_error(exc):
    if is_runtime_mismatch(exc):
        return "runtime_mismatch"
    if isinstance(exc, TimeoutError):
        return "execution_timeout"
    if isinstance(exc, ValueError) and str(exc) in {
        "candidate_not_effective", "invalid_report", "root_answer_missing", "model_request_missing", "replay_blocked", "cancelled",
        "tool_service_unavailable", "script_sandbox_required", "invalid_case_selection", "session_gap",
        "runtime_mismatch", "input_unavailable", "attachment_unavailable", "asset_changed",
    }:
        return str(exc)
    return "execution_failed"


def verified_receipt(result, scope):
    receipt = result.receipt
    if not receipt or any(receipt.get(key) != value for key, value in {
        "core": scope.expected_core, "runtime_build": scope.expected_runtime_build, "phase": scope.phase,
        "task_id": scope.task_id, "attempt_id": scope.attempt_id, "candidate_id": scope.candidate_id, "case_id": scope.case_id,
        "asset_digest": scope.asset_digest,
    }.items()):
        raise ValueError("runtime_mismatch")
    answer = receipt.get("root_answer")
    if receipt["blocked"]:
        raise ValueError("replay_blocked")
    if not answer:
        error = ValueError("root_answer_missing")
        error.execution_id = receipt.get("execution_id")
        raise error
    if not receipt["requests"]:
        raise ValueError("model_request_missing")
    return receipt


def _history(inputs, answer):
    return [SimpleNamespace(role="user", content=inputs["query"], minio_files=_materials(inputs)),
            SimpleNamespace(role="assistant", content=answer, minio_files=[])]


async def trial_pair(task_id, attempt_id, candidate_id, agent_id, version, changes, body, user, tenant, expected, targets=()):
    """Reuse the signed evaluation route, without opening or scoring an evaluation."""
    from nexent.monitor.local_content import local_content_value

    turns = [dict(evaluation_set_case_id=i, inputs=turn.model_dump())
             for i, turn in enumerate([*body.history, body.inputs], 1)]
    frozen = await freeze_execution(agent_id=agent_id, agent_version_no=version, cases=turns,
                                    user_id=user, tenant_id=tenant)
    if expected and expected != digest(frozen["prepared"]):
        raise ValueError("snapshot_changed")
    history = [message for turn in body.history for message in _history(turn.model_dump(), turn.answer)]
    inputs = build_evaluation_input(body.inputs.query, _materials(body.inputs.model_dump()), history, user, tenant)
    results = {}
    for name, cid, edits in (("baseline", None, []), ("candidate", candidate_id, changes)):
        prepared = await _phase_snapshot(frozen, edits, user, tenant)
        scope = EvolutionScope(task_id=task_id, attempt_id=attempt_id, candidate_id=cid, phase="TRIAL",
                               case_id=len(turns), expected_core=frozen["core"],
                               expected_runtime_build=frozen["runtime_build"], asset_digest=frozen["asset_digest"],
                               attachment_digests=frozen["attachments"], changes=edits,
                               script_grants=script_grants(targets, edits, None, cid))
        payload = prepared.model_copy(update=dict(input=inputs, conversation_id=-uuid4().int, evolution_scope=scope))
        started = monotonic()
        run = await _run_case(_agentos_client(), payload, None, user, tenant)
        receipt = verified_receipt(run, scope)
        tools = [event["tool_name"] for event in run.events if event.get("type") == "tool" and event.get("tool_name")]
        results[name] = dict(answer=local_content_value(receipt["root_answer"], redact_json_strings=True),
                             execution_id=receipt["execution_id"], duration_ms=round((monotonic() - started) * 1000),
                             model_calls=len(receipt["requests"]), tools=tools, agent_runs=1,
                             script_calls=[call for s in receipt["skills"] for call in s.get("script_calls", [])])
    return results
