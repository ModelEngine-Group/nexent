# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Freeze the first formal evaluation of a trace draft in its owning transaction."""

from types import SimpleNamespace

from contracts.constants.constants import MAX_CASES_PER_SET, MAX_EVALUATORS_PER_RUN
from management.db.evaluation.sets import PRIVATE_SET, materialize_cases
from management.db.evolution import repository as db
from management.services.evolution import context, execution, material
from management.services.evolution.context import conflict, fail
from management.services.evolution.preflight import digest, expand_cases


def process_only(code):
    """Only allow answer-free checks that actually read runtime events."""
    import ast

    try:
        tree = ast.parse(code or "")
    except SyntaxError:
        return False
    functions = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "evaluate"]
    if len(functions) != 1 or len(functions[0].args.args) != 4:
        return False
    _, expected, actual, events = functions[0].args.args
    reads = {n.id for n in ast.walk(functions[0]) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    return events.arg in reads and not reads.intersection({expected.arg, actual.arg})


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
        if any(c.get("source_ref") and not (c["source_ref"].get("reviewed_by")
               and c["source_ref"].get("reviewed_at")) for c in cases):
            fail("unreviewed_case")
    else:
        if len(pending) > MAX_CASES_PER_SET:
            fail("invalid_case_selection")
        settings = dict(evaluators=context.load_evaluators(request, tenant, reasons))
        cases = []
        for index, item in enumerate(pending, 1):
            source = item.get("source")
            if source:
                model = Execution if "trajectory_id" in source else ReplySource
                await _load(model.model_validate(source), user, tenant)
            cases.append(dict(evaluation_set_case_id=index, inputs=item["inputs"], label=item["label"],
                              session_id=item.get("session_id"), turn_order=item.get("turn_order") or 0,
                              source_ref=dict(source=source, reviewed_by=user, reviewed_at=db.utcnow().isoformat(),
                                              task_id=task.task_id, is_target=item["is_target"])))
            if item["is_target"]:
                targets.append(index)
    if reasons:
        fail(reasons[0])
    _check_coverage(cases, targets)
    for case in cases:
        label = case.get("label") or {}
        if not (label.get("answer") or "").strip():
            checks = {x.strip() for x in label.get("requirements", []) if x.strip()}
            if not checks or not all(
                ev.get("evaluator_type") == "code" and ev.get("name") in checks
                and process_only(ev.get("code"))
                for ev in settings["evaluators"]
            ):
                fail("verified_answer_required")
    needed = 2 * len(cases) + len(expand_cases(cases, targets))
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
