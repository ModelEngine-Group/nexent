# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Freeze the first formal evaluation of a trace draft in its owning transaction."""

from types import SimpleNamespace

from contracts.constants.constants import MAX_CASES_PER_SET, MAX_EVALUATORS_PER_RUN
from management.services.evaluation.standards import case_issue
from management.db.evaluation.sets import PRIVATE_SET, materialize_cases
from management.db.evolution import repository as db
from management.services.evolution import context, execution, material
from management.services.evolution.context import conflict, fail
from management.services.evolution.preflight import digest, expand_cases


def _content(item):
    inputs = item["inputs"]
    label = item.get("label") or {}
    return (inputs["query"].strip(), inputs.get("context") or "", inputs.get("attachment_refs") or [],
            str(label.get("answer") or "").strip(), label.get("requirements") or [],
            item.get("session_id") or None, item.get("turn_order") or 0)


def check_material(pending, sources, user, tenant):
    """Re-read references before accepting a mixed selection. Never write to the source set."""
    from contracts.reply_trace import TracePreview
    from management.services.evaluation.trace_cases import preview_cases

    references = [item for item in pending if item.get("set_ref")]
    if references:
        set_ids = {item["set_ref"]["evaluation_set_id"] for item in references}
        if len(set_ids) != 1:
            fail("invalid_case_selection")
        dataset = set_ids.pop()
        if not context.get_evaluation_set(dataset, tenant):
            fail("evaluation_set_unavailable")
        original = {c["evaluation_set_case_id"]: c for c in context.get_evaluation_set_cases_all(dataset, tenant)}
        selected = set()
        for item in references:
            cid = item["set_ref"]["evaluation_set_case_id"]
            if cid in selected or cid not in original or _content(item) != _content(original[cid]):
                fail("validation_changed")
            selected.add(cid)
        if any(c["evaluation_set_case_id"] not in selected for c in expand_cases(list(original.values()), selected)):
            fail("session_gap")
    traces = [item for item in pending if item.get("source")]
    if traces:
        preview = preview_cases(TracePreview(purpose="task", sources=[item["source"] for item in traces]), user, tenant)
        if preview["missing"] or len(preview["drafts"]) != len(traces):
            fail("validation_changed")
        for item, original in zip(traces, preview["drafts"], strict=True):
            if (item["source"] != original["source"] or _content(item)[:2] != _content(original)[:2]
                    or _content(item)[2] != _content(original)[2]
                    or _content(item)[5:] != _content(original)[5:]):
                fail("validation_changed")
    if sources and (references or traces):
        actual = [item["source"] for item in traces if item["is_target"]]
        if any(source not in actual for source in sources):
            fail("source_not_covered")


def check_match(cases, targets, matched, sources, user, tenant):
    if not matched:  # Earlier drafts carry only the set and target IDs.
        return
    check_material(matched, sources, user, tenant)
    expected = [_content(item) for item in matched]
    observed = [_content(item) for item in cases if item["evaluation_set_case_id"] in targets]
    if len(observed) != len(expected) or sorted(map(digest, observed)) != sorted(map(digest, expected)):
        fail("validation_changed")


def _check_coverage(cases, target_ids):
    targets = set(target_ids)
    if not targets or len(targets) != len(target_ids) or not targets <= {c["evaluation_set_case_id"] for c in cases}:
        fail("invalid_case_selection")

    def identity(row):
        inputs = row["inputs"]
        return (" ".join(inputs["query"].split()).casefold(), tuple(inputs.get("attachment_refs") or []))

    focus = {identity(c) for c in cases if c["evaluation_set_case_id"] in targets}
    if not any(identity(c) not in focus and c["evaluation_set_case_id"] not in targets for c in cases):
        fail("independent_control_required")


async def freeze_validation(session, task, attempt, body, user, tenant):
    from management.services.evolution.attribution import _load, Execution, ReplySource

    if context.query_current_version_no(task.agent_id, tenant) != task.base_version:
        conflict("agent_version_changed")
    if body.get("case_groups"):
        fail("invalid_case_selection")
    draft = material.restore_snapshot(tenant, task.snapshot)
    primary, required = body.get("primary_evaluator_id"), body.get("required_evaluator_ids") or []
    evaluators = [primary, *required]
    if not primary or len(set(evaluators)) != len(evaluators) or len(evaluators) > MAX_EVALUATORS_PER_RUN:
        fail("evaluator_required")
    dataset, pending = body.get("evaluation_set_id"), body.get("cases")
    targets = body.get("target_case_ids") or []
    if bool(dataset) == bool(pending) or pending and targets:
        fail("ambiguous_dataset")
    request = SimpleNamespace(primary_evaluator_id=primary, required_evaluator_ids=required,
                              evaluation_set_id=dataset, source_evaluation_id=None)
    reasons = []
    if dataset:
        cases, settings, reasons = context.load_evaluation(request, tenant)
        check_match(cases, targets, body.get("matched_cases"), draft.get("trace_sources"), user, tenant)
    else:
        if len(pending) > MAX_CASES_PER_SET:
            fail("invalid_case_selection")
        settings = dict(evaluators=context.load_evaluators(request, tenant, reasons))
        check_material(pending, draft.get("trace_sources"), user, tenant)
        cases = []
        for index, item in enumerate(pending, 1):
            source = item.get("source")
            if source:
                model = Execution if "trajectory_id" in source else ReplySource
                await _load(model.model_validate(source), user, tenant)
            cases.append(dict(evaluation_set_case_id=index, inputs=item["inputs"], label=item["label"],
                              session_id=item.get("session_id"), turn_order=item.get("turn_order") or 0,
                              source_ref=dict(source=source, set_ref=item.get("set_ref"), reviewed_by=user, reviewed_at=db.utcnow().isoformat(),
                                              task_id=task.task_id, is_target=item["is_target"])))
            if item["is_target"]:
                targets.append(index)
    if reasons:
        fail(reasons[0])
    _check_coverage(cases, targets)
    for case in cases:
        issue = case_issue(case, settings["evaluators"], private=bool(pending), require_answer=True)
        if issue:
            fail(issue)
    factor = 2 if (attempt.decision or {}).get("component") == "skill_content" else 1
    needed = 2 * len(cases) + factor * len(expand_cases(cases, targets))
    if task.max_agent_runs and task.consumed_runs + needed > task.max_agent_runs:
        fail("budget_exhausted")
    try:
        frozen = await execution.freeze_execution(agent_id=task.agent_id, agent_version_no=task.base_version,
                                                 user_id=user, tenant_id=tenant, cases=cases)
    except ValueError as exc:
        fail(str(exc) if str(exc).isidentifier() else "input_unavailable")
    if digest(frozen["prepared"]) != draft["resource_digest"]:
        conflict("agent_version_changed")
    if pending:
        record, ids = materialize_cases(session, tenant, f"RSI {task.task_id}", cases, user, PRIVATE_SET)
        dataset = record.evaluation_set_id
        targets = [ids[index - 1] for index in targets]
        for case, cid in zip(cases, ids, strict=True):
            case["evaluation_set_case_id"] = cid
    snapshot = dict(draft, **frozen)
    snapshot.pop("validation_input", None)
    snapshot.update(settings, evaluation_set_id=dataset, private_set=bool(pending), cases=cases,
                    case_ids=[c["evaluation_set_case_id"] for c in cases], available_case_count=len(cases),
                    focus_case_ids=targets, primary_evaluator_id=primary, required_evaluator_ids=required,
                    validation_missing=[])
    snapshot["config_digest"] = digest({k: v for k, v in snapshot.items() if k != "prepared"})
    db.touch(task, user, snapshot=material.persist_snapshot(tenant, snapshot))
    db.touch(attempt, user, target_ids=targets)
    return snapshot
