# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve immutable data and direct root bindings with the same access as the calling user."""

from types import SimpleNamespace

from contracts.evolution_skill import check_script, script_digest
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AgentDraftEditError, AgentNotFoundError, AppException, ForbiddenError
from infrastructure.rdb.resource_versions import pinned_files
from tools.skill.execution import capture_skill_files
from management.db.agent.version import query_agent_snapshot, query_current_version_no, search_version_by_version_no
from management.db.evaluation.evaluator import get_evaluator
from management.db.evaluation.runs import get_agent_evaluation
from management.db.evaluation.sets import get_evaluation_set, get_evaluation_set_cases_all
from management.db.evolution.repository import bound_tools, report_inputs
from management.db.skill.repository import get_skill_by_id, query_skill_instances_by_agent_id
from management.services.agent.authorization import authorize_debug_version, require_agent_draft_edit
from management.services.evolution.preflight import TraceInput, compile_plan, digest, expand_cases
from management.services.skill.permission import _can_edit_skill
from nexent.core.agents.resources.tool_schemas import parse_mcp_tool_inputs
from nexent.skills.skill_loader import SkillLoader


def fail(reason, code=ErrorCode.AGENT_EVOLUTION_INVALID):
    raise AppException(code, details={"reason": reason})


def conflict(reason):
    fail(reason, ErrorCode.AGENT_EVOLUTION_CONFLICT)


def require_edit(agent_id, tenant, user):
    try:
        return require_agent_draft_edit(agent_id=agent_id, tenant_id=tenant, user_id=user)
    except AgentDraftEditError as exc:
        raise AppException(ErrorCode.COMMON_FORBIDDEN, details={"reason": "agent_edit_required"}) from exc


def tool_targets(binding, tool):
    name = tool.get("origin_name") or tool["name"]
    source = dict(name=name, binding_id=binding["tool_instance_id"], tool_id=tool["tool_id"])
    description = binding.get("description_override") or tool.get("description")
    if description:
        yield dict(source, component="tool_description", field_path="description", value=description)
    if tool.get("inputs"):
        try:
            schema = parse_mcp_tool_inputs(SimpleNamespace(**tool))
        except ValueError:
            schema = {}
        overrides = binding.get("parameter_description_overrides") or {}
        for key, definition in schema.get("properties", schema).items():
            if not isinstance(definition, dict) or "." in key:
                continue
            value = overrides.get(key) or definition.get("description") or definition.get("description_zh")
            if value:
                yield dict(
                    source,
                    component="tool_parameter_description",
                    field_path=f"inputs.{key}.description",
                    type=definition.get("type"),
                    value=value,
                )
    params = binding.get("params")
    if isinstance(params, dict):
        for key, expected, low, high in (("top_k", int, 1, 10), ("threshold", float, 0.0, 1.0)):
            value = params.get(key)
            if type(value) is expected and low <= value <= high:
                yield dict(
                    source,
                    component="tool_config",
                    field_path=f"params.{key}",
                    value=value,
                    type="integer" if expected is int else "number",
                    min=low,
                    max=high,
                )


def publishable_skill(binding):
    return not binding.get("uses_shared_tool_config")


def script_sandbox_available(resource):
    from contracts.constants import environment
    from runtime.sandbox.deployment import default_sandbox_policy

    if not environment.NEXENT_SANDBOX_ENABLED:
        return False
    policy = resource.get("sandbox_policy") or default_sandbox_policy() or {}
    if environment.NEXENT_SANDBOX_PROVIDER == "kubernetes":
        return (policy.get("level", "docker") in {"docker", "kubernetes"}
                and environment.NEXENT_SANDBOX_NETWORK_DISABLED and policy.get("network_disabled", True) is True)
    return policy.get("level") == "docker" and policy.get("network_disabled", True) is True


def _script_targets(source, files, resource, unavailable):
    from hashlib import sha256

    if not script_sandbox_available(resource):
        unavailable["skill_script"] = "script_sandbox_required"
        return
    for path, data in files.items():
        if not path.startswith("scripts/") or not path.endswith(".py"):
            continue
        try:
            text = data.decode("utf8")
            check_script(path, text)
        except ValueError:
            unavailable["skill_script"] = "invalid_script"
            continue
        yield dict(source, component="skill_script", field_path=path, value=text, sha256=script_digest(text),
                   asset_digest=digest({k: sha256(v).hexdigest() for k, v in files.items()}))


def root_targets(agent, bindings, resource, user, tenant, unavailable=None, *, scripts=False):
    if agent.get("prompt"):
        yield dict(
            component="prompt", field_path="agent_info.prompt", name=agent["name"], value=agent["prompt"]
        )
    tool_ids = {row["parameters"].get("instance_id") for row in resource["tools"]}
    direct = [b for b in bindings if b["enabled"] and b["tool_instance_id"] in tool_ids]
    tools = bound_tools([b["tool_id"] for b in direct])
    for binding in direct:
        tool = tools.get(binding["tool_id"])
        if tool:
            yield from tool_targets(binding, tool)
    attached = {ref["instance_id"] for ref in resource["skill_refs"]}
    if not attached:
        return
    for binding in query_skill_instances_by_agent_id(agent["agent_id"], tenant, agent["version_no"]):
        sid = binding["skill_instance_id"]
        if not binding["enabled"] or sid not in attached:
            continue
        if not publishable_skill(binding):
            if unavailable is not None:
                unavailable.update(skill_content="official_shared_skill", skill_description="official_shared_skill")
            continue
        skill = get_skill_by_id(binding["skill_id"], tenant)
        if not skill or not _can_edit_skill(skill, user):
            continue
        files = (pinned_files(tenant, binding) if binding.get("skill_version_id") else capture_skill_files(tenant, skill["name"]))
        text = files["SKILL.md"].decode("utf-8-sig")
        fields = SkillLoader.parse(text)
        _, body = SkillLoader._split_frontmatter(text)
        if fields["name"] != skill["name"]:
            continue
        source = dict(name=skill["name"], binding_id=sid, skill_id=binding["skill_id"])
        yield dict(
            source, component="skill_description", field_path="description", value=fields["description"]
        )
        yield dict(source, component="skill_content", field_path="content", value=body.strip())
        if scripts:
            yield from _script_targets(source, files, resource, unavailable)


def load_evaluation(request, tenant):
    dataset = get_evaluation_set(request.evaluation_set_id, tenant)
    if not dataset:
        fail("evaluation_set_unavailable", ErrorCode.COMMON_RESOURCE_NOT_FOUND)
    cases = get_evaluation_set_cases_all(request.evaluation_set_id, tenant)
    reasons = []
    evaluators = load_evaluators(request, tenant, reasons)
    settings = {"evaluation_set_name": dataset["name"], "evaluators": evaluators}
    if request.source_evaluation_id:
        return load_report(request, tenant, cases, settings, reasons)
    return cases, settings, reasons


def load_evaluators(request, tenant, reasons):
    evaluators = []
    for eid in [request.primary_evaluator_id, *sorted(request.required_evaluator_ids)]:
        evaluator = get_evaluator(eid, tenant)
        if not evaluator or evaluator["status"] != "PUBLISHED":
            reasons.append("evaluator_unavailable")
            continue
        if (
            evaluator["score_range_min"] is None
            or evaluator["score_range_max"] is None
            or (evaluator["score_range_min"] >= evaluator["score_range_max"])
        ):
            reasons.append("invalid_score_range")
        evaluators.append(evaluator)
    return evaluators


def load_report(request, tenant, cases, settings, reasons):
    original = get_agent_evaluation(request.source_evaluation_id, tenant)
    config = original.get("evaluator_config") or {}
    if (
        original["status"] != "COMPLETED"
        or config.get("no_set_mode")
        or original["agent_id"] != request.agent_id
        or original["agent_version_no"] != request.agent_version_no
        or original["evaluation_set_id"] != request.evaluation_set_id
    ):
        reasons.append("source_evaluation_mismatch")
        return cases, settings, reasons
    inputs = report_inputs(tenant, request.source_evaluation_id)
    current = {row["evaluation_set_case_id"]: (row["inputs"], row["label"]) for row in cases}
    if any(k not in inputs or current.get(k) != inputs[k] for k in request.focus_case_ids):
        reasons.append("source_case_changed")
    settings.update(
        source_case_count=original["progress_total"],
        judge_model_id=original.get("judge_model_id"),
        field_mappings=config.get("field_mappings", {}),
    )
    return cases, settings, reasons


async def resolve(request, user, tenant):
    from management.services.evolution.execution import freeze_execution, session_plan

    try:
        authorize_debug_version(request.agent_id, request.agent_version_no, user, tenant)
    except (ForbiddenError, AgentNotFoundError) as exc:
        raise AppException(ErrorCode.COMMON_RESOURCE_NOT_FOUND) from exc
    require_edit(request.agent_id, tenant, user)
    version = search_version_by_version_no(request.agent_id, tenant, request.agent_version_no)
    if not version or version["status"] == "DISABLED":
        fail("agent_version_unavailable", ErrorCode.COMMON_RESOURCE_NOT_FOUND)
    agent, tools, _ = query_agent_snapshot(request.agent_id, tenant, request.agent_version_no)
    if not agent or agent["tenant_id"] != tenant or agent.get("agent_origin") == "SYSTEM":
        fail("invalid_root_agent")
    selected = []
    if request.diagnosis:
        from management.services.evolution.diagnosis_history import selection

        run, selected = selection(request, user, tenant)
        if isinstance(request, TraceInput):
            sources = [s.model_dump(mode="json") for s in request.trace_sources]
            if sources != [item["source"] for item in _selected_items(selected)]:
                fail("invalid_case_selection")
            if not run:
                _verify_trace_issues(request, selected)
                selected = []
        elif (not run or run["agent_evaluation_id"] != request.source_evaluation_id
              or {i.get("evaluation_set_case_id") for i, _ in selected} != set(request.focus_case_ids)):
            fail("source_evaluation_mismatch")
    if isinstance(request, TraceInput):
        return await trace_plan(request, agent, tools, user, tenant, selected)
    cases, settings, reasons = load_evaluation(request, tenant)
    if selected:
        settings["issues"] = _evaluation_issues(selected)
    settings.update(
        agent_name=agent.get("display_name") or agent["name"],
        policy={"min_gain": 0.05, "max_regression": 0.05},
    )
    targets = []
    try:
        ids = request.case_ids or [row["evaluation_set_case_id"] for row in cases]
        session_plan(cases, ids)
        frozen = await freeze_execution(
            agent_id=request.agent_id,
            agent_version_no=request.agent_version_no,
            cases=expand_cases(cases, ids),
            user_id=user,
            tenant_id=tenant,
        )
        settings.update(frozen)
        resource = frozen["prepared"]["resource"]
        targets = list(root_targets(agent, tools, resource, user, tenant, settings.setdefault("unavailable", {}),
                                    scripts=request.scope_mode == "auto" or "skill_script" in (request.components or [])))
        if any(row["enabled"] for row in tools):
            settings["unavailable"].update(
                tool_description="tool_description_unverifiable",
                tool_parameter_description="tool_description_unverifiable",
            )
    except ValueError as exc:
        reasons.append(str(exc) if str(exc).isidentifier() else "input_unavailable")
    return compile_plan(request, cases, targets, settings, reasons)


def matching_rule(request, tenant):
    """A verified name must identify exactly one published rule, never a fuzzy match."""
    from management.db.evaluation.evaluator import list_evaluators

    if request.primary_evaluator_id or request.required_evaluator_ids:
        return None
    if not (request.cases or (request.evaluation_set_id and request.target_case_ids)):
        return None
    names = {item.verification.strip() for item in request.issues}
    if len(names) != 1:
        return None
    matches = [rule for rule in list_evaluators(tenant, status="PUBLISHED") if rule["name"] in names]
    if len(matches) == 1:
        return matches[0]
    return None


def _selected_items(selected):
    # Findings are returned in original item order, even for a selection spanning multiple cases.
    previous = None
    for item, _ in selected:
        if item is not previous:
            yield item
            previous = item


def _evaluation_issues(selected):
    # Keep case labels in the scoring path. The generator receives only the diagnosis.
    return [dict(case_id=i.get("evaluation_set_case_id"), cause=f["phenomenon"],
                 expected=f.get("expected") or f["verification"], verification=f["verification"],
                 evidence=f["evidence"]) for i, f in selected]


def _verify_trace_issues(request, selected):
    if len(request.issues) != len(selected):
        fail("invalid_case_selection")
    for issue, (_, finding) in zip(request.issues, selected, strict=True):
        for key in ("cause", "expected", "verification"):
            if getattr(issue, key) != finding[key]:
                fail("invalid_case_selection")
        for key in ("evidence", "counterevidence"):
            saved = [{k: ref[k] for k in ("trajectory_id", "node_id", "trace_id", "span_id")} for ref in finding[key]]
            if [ref.model_dump() for ref in getattr(issue, key)] != saved:
                fail("unknown_evidence")


async def trace_plan(request, agent, tools, user, tenant, evaluation=()):
    from agentos.protocol import EvaluationAgentRun
    from management.services.agent.preparation.evaluation_snapshot import prepare_evaluation_snapshot
    from management.services.evolution.attribution import _load

    if query_current_version_no(request.agent_id, tenant) != request.agent_version_no:
        conflict("agent_version_changed")
    sources, steps, roots = [], {}, set()
    for source in (() if evaluation else request.trace_sources):
        record = await _load(source, user, tenant)
        sources.append(record["source"])
        for node in record["nodes"]:
            identity = tuple(node[key] for key in ("trajectory_id", "node_id", "trace_id", "span_id"))
            steps[identity] = dict(node, conversation_id=source.conversation_id)
            if (node["root"] and str(node["agent_id"]) == str(request.agent_id)
                    and node["agent_version_no"] == request.agent_version_no):
                roots.add((node["trajectory_id"], node["node_id"]))
    if not evaluation and not roots:
        fail("invalid_root_agent")

    def belongs_to_target(node):
        return ((node["trajectory_id"], node["agent_node_id"]) in roots
                and str(node["agent_id"]) == str(request.agent_id)
                and node["agent_version_no"] == request.agent_version_no)

    evidence = {}
    observed = []
    for issue in request.issues:
        supported_by_root = False
        for ref in [*issue.evidence, *issue.counterevidence]:
            key = (ref.trajectory_id, ref.node_id, ref.trace_id, ref.span_id)
            node = steps.get(key)
            if not node:
                fail("unknown_evidence")
            if ref in issue.evidence and belongs_to_target(node):
                supported_by_root = True
                observed.append(node)
            evidence[key] = {k: node.get(k) for k in (
                "trajectory_id", "node_id", "trace_id", "span_id", "conversation_id", "agent_id", "agent_version_no", "name",
                "business_status", "recovered_by", "dispatched", "skill_id", "skill_name", "script_skill_id", "script_skill_name", "kind", "input", "output",
            )}
        if not supported_by_root:
            fail("invalid_root_agent")
    run = EvaluationAgentRun(agent_id=request.agent_id, version_no=request.agent_version_no, query="")
    prepared = await prepare_evaluation_snapshot(run, user, tenant)
    if prepared is None:
        fail("agent_version_unavailable")
    payload = prepared.model_dump(mode="json")
    unavailable = {}
    fields = list(root_targets(agent, tools, payload["resource"], user, tenant, unavailable,
                               scripts=request.scope_mode == "auto" or "skill_script" in (request.components or [])))
    bindings = {}
    for field in fields:
        if field["component"].startswith("tool_"):
            bindings.setdefault(field["name"], set()).add(field["binding_id"])
        elif field.get("skill_id"):
            bindings.setdefault(field["skill_id"], set()).add(field["binding_id"])

    def supported(field):
        if field["component"] == "prompt":
            return True
        if field["component"] == "skill_script":
            for n in observed:
                if str(n["agent_version_no"]) != str(request.agent_version_no) or not n["dispatched"]:
                    continue
                args = n.get("input") or {}
                if not isinstance(args, dict):
                    continue
                args = args.get("kwargs", args)
                if (not isinstance(args, dict) or args.get("source", "skill") != "skill"
                        or args.get("script_path") != field["field_path"]
                        or args.get("skill_name", n["script_skill_name"]) != field["name"]
                        or len(bindings[field["skill_id"]]) != 1):
                    continue
                if n["script_skill_id"] is not None:
                    if (str(n["script_skill_id"]) == str(field["skill_id"])
                            and n["script_skill_name"] == field["name"]):
                        return True
                elif n["name"] == "run_skill_script":
                    # Older archives only stamped guide reads. Never infer a binding from the name alone.
                    ids = {str(step.get("skill_id")) for step in steps.values()
                           if step.get("trajectory_id") == n["trajectory_id"] and step.get("trace_id") == n["trace_id"]
                           and belongs_to_target(step)
                           and step.get("skill_name") == field["name"] and step.get("status") == "success"}
                    if ids == {str(field["skill_id"])}:
                        return True
            return False
        if field.get("skill_id"):
            return len(bindings[field["skill_id"]]) == 1 and any(str(n.get("skill_id")) == str(field["skill_id"]) and n.get("skill_name") == field["name"]
                       for n in observed)
        return len(bindings[field["name"]]) == 1 and any(
            n["dispatched"] and n["name"] == field["name"] for n in observed
        )

    targets = [field for field in fields if supported(field)]
    missing = []
    matched = None if evaluation else matching_rule(request, tenant)
    if matched:
        request = request.model_copy(update={"primary_evaluator_id": matched["evaluator_id"]})
    if not request.primary_evaluator_id:
        missing.append("evaluator_required")
    if not ((request.evaluation_set_id and request.target_case_ids) or request.cases):
        missing.append("target_and_control")
    if request.matched_cases and not missing:
        from management.services.evolution.validation import _check_coverage, check_match

        selection = SimpleNamespace(evaluation_set_id=request.evaluation_set_id, source_evaluation_id=None,
                                    primary_evaluator_id=request.primary_evaluator_id,
                                    required_evaluator_ids=request.required_evaluator_ids)
        cases, _, reasons = load_evaluation(selection, tenant)
        missing.extend(reasons)
        check_match(cases, request.target_case_ids, [item.model_dump(mode="json") for item in request.matched_cases],
                    sources, user, tenant)
        _check_coverage(cases, request.target_case_ids)
    if request.cases and not missing:
        from management.services.evaluation.standards import case_issue
        from management.services.evolution.validation import _check_coverage, check_material

        rows = [dict(item.model_dump(mode="json"), evaluation_set_case_id=i)
                for i, item in enumerate(request.cases, 1)]
        check_material(rows, sources, user, tenant)
        _check_coverage(rows, [row["evaluation_set_case_id"] for row in rows if row["is_target"]])
        evaluators = load_evaluators(request, tenant, missing)
        for row in rows:
            issue = case_issue(row, evaluators, private=True, require_answer=True)
            if issue and issue not in missing:
                missing.append(issue)
    settings = dict(agent_name=agent.get("display_name") or agent["name"], unavailable=unavailable,
                    prepared=payload, attachments={}, model_ref={"model_id": prepared.models.llm.model_id},
                    resource_digest=digest(payload), evidence=list(evidence.values()),
                    validation_missing=missing, trace_sources=sources,
                    matched_rule=matched["name"] if matched else None,
                    policy={"min_gain": 0.05, "max_regression": 0.05})
    if evaluation:
        settings.update(
            trace_sources=[], issues=_evaluation_issues(evaluation),
            evidence=[dict(item["source"], input=item["question"], output=item["answer"])
                      for item in _selected_items(evaluation)],
            source_evaluation_id=evaluation[0][0]["source"]["agent_evaluation_id"],
        )
    return compile_plan(request, [], targets, settings)
