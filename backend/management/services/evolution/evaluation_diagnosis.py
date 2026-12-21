# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Analyze only the selected report rows, without planning edits or writing AI summaries."""

import json
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from management.db.evaluation.runs import get_agent_evaluation, get_agent_evaluation_case
from management.services.evaluation.execution import _compute_case_average_score
from management.services.evolution import jiuwen
from management.services.evolution.trace_agent import _creator, _excerpt
from nexent.core.concurrency import run_blocking


def _score(score):
    if isinstance(score, str):
        try:
            score = json.loads(score)
        except ValueError:
            return None
    values = score.values() if isinstance(score, dict) else [score]
    if not any(isinstance(v, (int, float)) and isfinite(v) for v in values):
        return None
    average = _compute_case_average_score(score)
    return average if isfinite(average) else None


def _prepare(body, tenant):
    run_id = body.sources[0].agent_evaluation_id
    run = get_agent_evaluation(run_id, tenant)
    items, cases, rows = {}, [], []
    for source in body.sources:
        cid = source.agent_evaluation_case_id
        item = items[str(cid)] = dict(source=source.model_dump(), source_type="evaluation", method="jiuwen_rsi",
                                      status="failed", findings=[], missing=[], segments=[])
        try:
            row = get_agent_evaluation_case(cid, tenant)
            if row["agent_evaluation_id"] != run_id:
                raise AppException(ErrorCode.COMMON_RESOURCE_NOT_FOUND)
        except AppException:
            if len(body.sources) == 1:
                raise
            item["missing"].append("source_unavailable")
            continue
        item.update(agent_id=run["agent_id"], agent_version_no=run["agent_version_no"])
        predict = row.get("predict") or {}
        answer = predict.get("answer")
        process = predict.get("process") or {}
        if not process.get("complete"):
            item["missing"].append("execution_steps")
        if process.get("execution_id"):
            item["process"] = process
        score = _score(row.get("score"))
        if answer is None or score is None or row.get("pass_status") not in ("pass", "fail"):
            item.update(status="insufficient_evidence", missing=["evaluation_material"])
            continue
        passed = row["pass_status"] == "pass"
        cases.append(dict(evaluation_set_case_id=cid, inputs={"query": _excerpt(row["inputs"].get("query"))}))
        evidence = {key: row.get(key) for key in ("score", "reason", "label")}
        evidence["process"] = process
        rows.append(dict(case_id=cid, status="VALID", passed=passed, quality_score=score,
                         reason=_excerpt(evidence, 4000), answer=_excerpt(answer, 4000), receipt={}))
    objective = ("Write the issue summary and recommendation in the language of the case question. "
                 "State the concrete business error and its cause concisely, without internal identifiers. "
                 + _excerpt(body.objective))
    snapshot = dict(targets=[], cases=cases, evaluators=[dict(evaluator_type="llm")], objective=objective)
    return items, snapshot, rows


async def analyze_cases(body, tenant):
    options = dict(lane="control-io", owner="management")
    items, snapshot, rows = await run_blocking("read-report", _prepare, body, tenant, **options)
    if rows:
        with TemporaryDirectory(prefix="diagnosis-") as directory:
            root = Path(directory).resolve()
            model = await run_blocking("report-creator", _creator, tenant, **options)
            ref = await run_blocking("report-model", jiuwen.model_config, root / "model.json",
                                     {"model_id": model}, tenant, **options)
            issues = await jiuwen.diagnose(root, snapshot, rows, [], ref, analysis_only=True)
        valid = {str(r["case_id"]) for r in rows}
        for cid in valid:
            items[cid].update(status="no_findings")
        for issue in issues:
            if not issue.affected_cases or not set(issue.affected_cases) <= valid:
                raise AppException(ErrorCode.AGENT_EVOLUTION_INVALID, details={"reason": "unknown_case_reference"})
            for cid in issue.affected_cases:
                item = items[cid]
                item["status"] = "findings"
                item["findings"].append(dict(
                    phenomenon=_excerpt(issue.summary), cause=_excerpt(issue.category), impact=issue.severity,
                    alternative="", verification=_excerpt(issue.recommendation), expected="", missing=item["missing"],
                    evidence=[dict(item["source"], agent_id=item["agent_id"], agent_version_no=item["agent_version_no"])],
                    counterevidence=[],
                ))
    return list(items.values())
