# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Rehydrate authorized report metadata and resolve selected findings."""

import re
from functools import partial

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AgentDraftEditError, AppException
from contracts.system.trajectory_queries import (
    DiagnosisHistoryQuery,
    DiagnosisPage,
    TrajectoryQueries,
)
from management.db.agent.repository import batch_search_agent_display_names
from management.db.evolution import diagnosis
from management.services.agent.authorization import require_agent_draft_edit
from management.services.evolution import access
from management.services.evolution.attribution import authorize_history
from management.services.evolution.trace_agent import _excerpt


def _target(item, finding):
    if item["source_type"] == "evaluation":
        return item.get("agent_id"), item.get("agent_version_no")
    cited = {ref["trajectory_id"] for ref in finding["evidence"]}
    roots = {(int(s["agent_id"]), s.get("agent_version_no")) for s in item["segments"]
             if s["trajectory_id"] in cited and str(s.get("agent_id")).isdigit()}
    return roots.pop() if len(roots) == 1 else (None, None)


def _manual(finding, evaluation):
    owner = finding.get("owner", "")
    if re.search(r"platform|external|human|infra|upstream|平台|运维|基础设施|上游|第三方|人工", owner, re.I):
        return True
    if not finding["evidence"] or any(not finding.get(k, "").strip() for k in ("cause", "verification")):
        return True
    if not evaluation and not finding.get("expected", "").strip():
        return True
    return bool(re.search(
        r"(日志|埋点|轨迹|平台|采集|基础设施).{0,5}(缺失|故障|异常|不完整|丢失|失败|截断)|缺少(日志|埋点|轨迹)"
        r"|(?:missing|incomplete|truncated) (?:logs?|traces?|telemetry)|platform (?:failure|outage)"
        r"|(?:logs?|traces?|telemetry) (?:are |is )?(?:missing|incomplete|truncated)",
        finding["phenomenon"] + " " + finding["cause"], re.I))


def _metadata(snapshot, run, rows, tenant):
    items = snapshot["report"]["items"]
    names = {}
    if not run:
        ids = {int(r["agent_id"]) for i, r in zip(items, rows, strict=True)
               if not i.get("agent_name") and str(r.get("agent_id")).isdigit()}
        if ids:
            names = batch_search_agent_display_names(list(ids), tenant)
    labels, words, titles = [], [snapshot["request"].get("objective", "")], []
    for item, row in zip(items, rows, strict=True):
        name = (run or {}).get("agent_name") or item.get("agent_name")
        if not name and str(row.get("agent_id")).isdigit():
            name = names.get(int(row["agent_id"]))
        if name:
            item["agent_name"] = name
            if name not in labels:
                labels.append(name)
        question = (row.get("inputs") or {}).get("query") if run else row.get("question") or item.get("question")
        words.extend([item.get("title"), _excerpt(question) if question else None])
        for finding in item["findings"]:
            titles.append(finding["phenomenon"])
            words.extend([finding["cause"], finding.get("suggestion")])
    title = next((s for s in titles if s), None)
    if title and not re.search(r"[一-龥]", title):
        question = next((w for w in words if isinstance(w, str) and re.search(r"[一-龥]", w)), None)
        title = question or title
    title = title or next((i["title"] for i in items if i.get("title")), None)
    if (run or snapshot["report"].get("job_status") in diagnosis.ACTIVE) and not title:
        title = next((w for w in words[1:] if w), None)
    title = title or (run or {}).get("name") or words[0] or ""
    title = re.split(r"[。！？\n]", title.strip(), 1)[0]
    return dict(title=" ".join(title.split())[:60], agents=labels), [*words, *titles]


def queries_for(user: str, tenant: str) -> TrajectoryQueries:
    """Bind private report search to this request's verified identity."""
    return TrajectoryQueries(diagnoses=partial(_query_history, user, tenant))


def history(user, tenant, offset, limit, *, since, until, source, result, keyword, agent) -> DiagnosisPage:
    request = DiagnosisHistoryQuery(
        offset=offset,
        limit=limit,
        since=since,
        until=until,
        source=source,
        result=result,
        keyword=keyword,
        agent=agent,
    )
    return queries_for(user, tenant).query(request)


def _query_history(user: str, tenant: str, request: DiagnosisHistoryQuery) -> DiagnosisPage:
    # Never search the serialized snapshot: hidden prompts, IDs and revoked sources are not searchable.
    agent, keyword = request.agent.casefold(), request.keyword.casefold()
    offset, limit = request.offset, request.limit
    filtered = bool(keyword or agent)
    cursor, count, page = (0 if filtered else offset), 0, []
    while True:
        total, rows = diagnosis.history(
            user, tenant, cursor, 25 if filtered else limit, request.since, request.until, request.source, request.result
        )
        for entry in rows:
            snapshot = entry.pop("snapshot")
            try:
                run, records = authorize_history(snapshot, user, tenant)
            except AppException:
                if not filtered:
                    page.append(dict(entry, unavailable=True))
                continue
            meta, words = _metadata(snapshot, run, records, tenant)
            report = snapshot["report"]
            if report.get("job_status") in diagnosis.ACTIVE:
                entry.update(job_status=report["job_status"], processed=report["processed"], total=len(report["items"]))
            if agent and not any(agent in name.casefold() for name in meta["agents"]):
                continue
            if keyword and not any(keyword in str(word).casefold() for word in words if word):
                continue
            if not filtered or offset <= count < offset + limit:
                page.append(dict(entry, **meta))
            count += 1
        cursor += len(rows)
        if not filtered or cursor >= total or not rows:
            return {"total": count if filtered else total, "items": page}


def _progress(history_id, user, tenant):
    links = {}
    with diagnosis.related(history_id, user, tenant) as rows:
        for task, candidates in rows:
            try:
                access.authorized(task, user)
            except AppException:
                continue
            chosen = access.select_candidate(task, candidates)
            status = task.status
            if status == "COMPLETED" and chosen:
                status = chosen.status
            elif status == "COMPLETED" and task.stop_reason == "review_rejected":
                status = "REJECTED"
            for key in task.snapshot["diagnosis"]["finding_ids"]:
                links.setdefault(key, []).append(dict(
                    task_id=task.task_id, status=status,
                    published_version=chosen.published_version if status == "PUBLISHED" else None,
                ))
    return links


def _explicit_expectation(*texts):
    """Only a clearly labelled answer is user-supplied. Rules alone require inference."""
    answers = set()
    for text in texts:
        match = re.fullmatch(
            r"(?:正确答案|期望答案|期望输出|预期答案|预期输出|用户期望|correct answer|expected (?:answer|output))"
            r"\s*(?:[：:]|是|为|is\s+)\s*(\S[^\n]*)", (text or "").strip(), re.I,
        )
        if match:
            answers.add(match[1].strip())
    return answers.pop() if len(answers) == 1 else None


def decorate(snapshot, user, tenant, *, progress=True):
    run, rows = authorize_history(snapshot, user, tenant)
    report = snapshot["report"]
    meta, _ = _metadata(snapshot, run, rows, tenant)
    report.update(meta)
    if run:
        report["evaluation"] = {k: run.get(k) for k in (
            "agent_evaluation_id", "agent_id", "agent_version_no", "status", "evaluation_set_id"
        )}
        config = run.get("evaluator_config") or {}
        report["evaluation"]["evaluator_config"] = {
            k: config.get(k) for k in ("no_set_mode", "evaluator_ids")
        }
        if not run.get("evaluation_set_name"):
            report["evaluation"]["evaluation_set_id"] = None
    allowed = {}
    for item, row in zip(report["items"], rows, strict=True):
        if not run:
            feedback = _excerpt(row.get("comment"))
            if feedback:
                item["feedback"] = feedback
            objective = snapshot["request"].get("objective") if len(rows) == 1 else None
            answer = _explicit_expectation(feedback, _excerpt(objective))
            if answer:
                item["user_expectation"] = answer
        if not item["findings"]:
            continue
        if run:
            label = row.get("label") or {}
            item.update(evaluation_set_case_id=row.get("evaluation_set_case_id"),
                        question=_excerpt(row["inputs"].get("query")),
                        answer=_excerpt((row.get("predict") or {}).get("answer")),
                        reference=_excerpt(label.get("answer") if isinstance(label, dict) else label))
        elif row.get("question"):
            item.update(question=_excerpt(row["question"]), answer=_excerpt(row.get("answer")))
        for finding in item["findings"]:
            agent_id, version = _target(item, finding)
            finding.update(agent_id=agent_id, agent_version_no=version)
            if _manual(finding, bool(run)):
                finding["blocked"] = "manual"
            elif not agent_id or not version:
                finding["blocked"] = "versionRequired"
            else:
                if agent_id not in allowed:
                    try:
                        require_agent_draft_edit(agent_id=agent_id, tenant_id=tenant, user_id=user)
                        allowed[agent_id] = True
                    except AgentDraftEditError:
                        allowed[agent_id] = False
                if not allowed[agent_id]:
                    finding["blocked"] = "readOnly"
    if progress and report.get("job_status") not in diagnosis.ACTIVE:
        report["tasks"] = _progress(report["history_id"], user, tenant)
    return snapshot


def detail(history_id, user, tenant):
    return decorate(diagnosis.detail(history_id, user, tenant), user, tenant)


def selection(request, user, tenant):
    ref = request.diagnosis
    saved = diagnosis.detail(ref.history_id, user, tenant)
    report = decorate(saved, user, tenant, progress=False)["report"]
    chosen = [(i, f) for i in report["items"] for f in i["findings"] if f["id"] in ref.finding_ids]
    if len(chosen) != len(ref.finding_ids) or any(
        f.get("blocked") or f["agent_id"] != request.agent_id or f["agent_version_no"] != request.agent_version_no
        for _, f in chosen
    ):
        raise AppException(ErrorCode.AGENT_EVOLUTION_INVALID, details={"reason": "invalid_case_selection"})
    return report.get("evaluation"), chosen
