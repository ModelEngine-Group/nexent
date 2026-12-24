# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve coverage, allowed edit surfaces and a reproducible preview without running a model."""

import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, model_validator

from contracts.constants.constants import MAX_CASES_PER_SET, MAX_EVALUATORS_PER_RUN
from contracts.reply_trace import ReplySource, StrictBody, TraceInputs
from management.services.evaluation.standards import case_issue
from management.services.evolution.attribution import Evaluation, Execution

Component = Literal[
    "prompt",
    "skill_description",
    "skill_content",
    "skill_script",
    "tool_description",
    "tool_parameter_description",
    "tool_config",
]
UNAVAILABLE = {
    "prompt": "prompt_unavailable",
    "skill_description": "no_bound_skill",
    "skill_content": "no_bound_skill",
    "skill_script": "no_skill_script",
    "tool_description": "no_bound_tool",
    "tool_parameter_description": "no_bound_tool",
    "tool_config": "no_tunable_parameter",
}


class DiagnosisLink(StrictBody):
    history_id: PositiveInt
    finding_ids: list[str] = Field(min_length=1, max_length=MAX_CASES_PER_SET)

    @model_validator(mode="after")
    def unique(self):
        if len(set(self.finding_ids)) != len(self.finding_ids):
            raise ValueError("duplicate_selection")
        return self


class CommonInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)

    diagnosis: DiagnosisLink | None = None
    title: str = Field(min_length=1, max_length=100)
    agent_id: PositiveInt
    agent_version_no: PositiveInt
    required_evaluator_ids: list[PositiveInt] = Field(
        default_factory=list, max_length=MAX_EVALUATORS_PER_RUN - 1
    )
    scope_mode: Literal["auto", "custom"] = "auto"
    components: list[Component] | None = Field(default=None, min_length=1)
    objective: str | None = None
    max_rounds: PositiveInt = 3
    batch_size: PositiveInt = 5
    max_agent_runs: PositiveInt | None = None

    @model_validator(mode="after")
    def check_sets(self):
        if self.scope_mode == "auto":
            if "components" in self.model_fields_set:
                raise ValueError("automatic_scope_conflict")
        elif not self.components:
            raise ValueError("custom_scope_conflict")
        if self.components and len(set(self.components)) != len(self.components):
            raise ValueError("duplicate_selection")
        return self

    def normalized(self):
        fields = self.model_dump(mode="json", exclude=set() if self.components else {"components"})
        if self.diagnosis is None:
            fields.pop("diagnosis")
        return {key: sorted(value) if isinstance(value, list) and key not in ("trace_sources", "issues", "cases", "matched_cases")
                else value for key, value in fields.items()}


class TaskInput(CommonInput):
    evaluation_set_id: PositiveInt
    source_evaluation_id: PositiveInt | None = None
    primary_evaluator_id: PositiveInt
    case_ids: list[PositiveInt] | None = Field(default=None, min_length=1)
    focus_case_ids: list[PositiveInt] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_selection(self):
        for values in (self.case_ids, self.focus_case_ids, [self.primary_evaluator_id, *self.required_evaluator_ids]):
            if values and len(values) != len(set(values)):
                raise ValueError("duplicate_selection")
        if self.case_ids and not set(self.focus_case_ids).issubset(self.case_ids):
            raise ValueError("focus_outside_coverage")
        return self

class Evidence(StrictBody):
    trajectory_id: str
    node_id: str
    trace_id: str
    span_id: str


class Issue(StrictBody):
    cause: str = Field(min_length=1, max_length=2000)
    expected: str = Field(min_length=1, max_length=3000)
    verification: str = Field(min_length=1, max_length=3000)
    evidence: list[Evidence] = Field(min_length=1)
    counterevidence: list[Evidence] = []


class PrivateLabel(StrictBody):
    answer: str = ""
    requirements: list[str] = []


class PriorTurn(TraceInputs):
    answer: str = Field(min_length=1)


class TrialInput(StrictBody):
    content_digest: str
    inputs: TraceInputs
    history: list[PriorTurn] = Field(default_factory=list, max_length=50)


class TaskInputs(TraceInputs):
    context: str | None = Field(default=None, max_length=12000)


class SetReference(StrictBody):
    evaluation_set_id: PositiveInt
    evaluation_set_case_id: PositiveInt


class TaskCase(StrictBody):
    set_ref: SetReference | None = None
    inputs: TaskInputs
    label: PrivateLabel
    source: ReplySource | Execution | None = None
    is_target: bool
    review: Literal["human_verified"]
    session_id: str | None = Field(default=None, min_length=1, max_length=128)
    turn_order: PositiveInt | None = None

    @model_validator(mode="after")
    def ordered(self):
        if self.set_ref and (self.source or self.is_target):
            raise ValueError("invalid_case_selection")
        if (self.session_id is None) != (self.turn_order is None):
            raise ValueError("session_gap")
        return self


class TraceInput(CommonInput):
    trace_sources: list[ReplySource | Execution | Evaluation] = Field(min_length=1, max_length=MAX_CASES_PER_SET)
    issues: list[Issue] = Field(default_factory=list, max_length=MAX_CASES_PER_SET)
    review_first: bool = False
    evaluation_set_id: PositiveInt | None = None
    primary_evaluator_id: PositiveInt | None = None
    target_case_ids: list[PositiveInt] | None = Field(default=None, min_length=1)
    matched_cases: list[TaskCase] | None = Field(default=None, min_length=1, max_length=MAX_CASES_PER_SET)
    cases: list[TaskCase] | None = Field(default=None, min_length=1, max_length=MAX_CASES_PER_SET)

    @model_validator(mode="after")
    def one_dataset(self):
        evaluation = [isinstance(s, Evaluation) for s in self.trace_sources]
        if any(evaluation):
            if not all(evaluation) or not self.diagnosis or self.issues:
                raise ValueError("invalid_case_selection")
        elif not self.issues:
            raise ValueError("missing_issues")
        if self.matched_cases and not (self.evaluation_set_id and self.target_case_ids):
            raise ValueError("invalid_case_selection")
        if self.cases and (self.evaluation_set_id or self.target_case_ids):
            raise ValueError("ambiguous_dataset")
        return self


class TraceStart(TraceInput):
    config_digest: str


class StartInput(TaskInput):
    config_digest: str


def digest(value) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return "sha256:" + hashlib.sha256(data.encode()).hexdigest()


def expand_cases(cases, ids):
    """Include earlier turns once; unrelated single-turn rows have no session identity."""
    selected = set(ids)
    last = {}
    for row in cases:
        group = row.get("session_id")
        if group and row["evaluation_set_case_id"] in selected:
            last[group] = max(last.get(group, 0), row.get("turn_order") or 0)
    return [
        row
        for row in cases
        if row["evaluation_set_case_id"] in selected
        or (row.get("session_id") in last and (row.get("turn_order") or 0) <= last[row["session_id"]])
    ]


def compile_plan(request: TaskInput | TraceInput, cases, targets, execution, reasons=()):
    reasons = list(reasons)
    args = request.normalized()
    args.pop("config_digest", None)
    trace = isinstance(request, TraceInput)
    if trace:
        execution = dict(execution, validation_input={k: args.pop(k) for k in (
            "cases", "matched_cases", "target_case_ids", "evaluation_set_id", "primary_evaluator_id", "required_evaluator_ids"
        )})
        args.update(case_ids=[], focus_case_ids=[], source_evaluation_id=None)
    args["origin"] = "trace" if trace else ("evaluation" if request.source_evaluation_id else "set")
    available = {row["evaluation_set_case_id"] for row in cases}
    ids = args["case_ids"] or sorted(available)
    selected = set(ids)
    if not trace and (not selected or not selected <= available or not set(request.focus_case_ids) <= selected):
        reasons.append("invalid_case_selection")
    covered = expand_cases(cases, ids)
    n = len(covered)
    for case in covered:
        issue = case_issue(case, execution.get("evaluators", []))
        if issue and issue not in reasons:
            reasons.append(issue)
    resource = (execution.get("prepared") or {}).get("resource", {})
    options = resource.get("evaluation_options") or {}
    capacity = options.get("capacity_snapshot") or {}
    context = options.get("context_budget_snapshot") or {}
    limit = (
        context.get("effective_input_limit_tokens")
        or capacity.get("max_input_tokens")
        or context.get("input_budget")
        or context.get("hard_input_budget_tokens")
    )
    if not trace and request.max_agent_runs is not None and request.max_agent_runs < 2 * n + 1:
        reasons.append("budget_insufficient")
    requested = set(request.components or UNAVAILABLE)
    options, resolved = [], []
    targets = sorted(targets, key=lambda x: (x["component"], x.get("binding_id", 0), x["field_path"]))
    for name, unavailable in UNAVAILABLE.items():
        matches = [t for t in targets if t["component"] == name]
        reason = None if matches else execution.get("unavailable", {}).get(name, unavailable)
        option = dict(component=name, available=bool(matches), target_count=len(matches), reason=reason)
        if name == "tool_config":
            option["targets"] = matches
        if name == "skill_script" and name in requested:
            option["targets"] = [{k: t[k] for k in ("binding_id", "skill_id", "name", "field_path")} for t in matches]
        options.append(option)
        if name in requested:
            if matches:
                resolved.append(name)
            elif request.components:
                reasons.append(reason)
    if request.components and len(resolved) != len(requested):
        resolved = []
    elif not resolved:
        reasons.append("no_available_component")
    run_estimate = n * (1 + (3 if "skill_content" in resolved else 2) * request.max_rounds)
    snapshot = {
        **args,
        **execution,
        "case_ids": ids,
        "available_case_count": len(available),
        "cases": covered,
        "resolved_components": resolved,
        "diagnosis_fields": targets,
        "targets": [t for t in targets if t["component"] in resolved],
    }
    # Prepared runtime credentials and transient handles are not part of the configuration identity.
    fingerprint = {k: v for k, v in snapshot.items() if k not in {"prepared", "attachments"}}
    snapshot["config_digest"] = digest(fingerprint)
    return dict(
        can_start=not reasons,
        reasons=list(dict.fromkeys(reasons)),
        source_case_count=execution.get("source_case_count"),
        available_case_count=snapshot["available_case_count"],
        case_count=len(ids),
        prefix_case_ids=[
            c["evaluation_set_case_id"] for c in covered if c["evaluation_set_case_id"] not in selected
        ],
        baseline_runs=n,
        min_agent_runs=2 * n + 1 if n else 0,
        validation_missing=execution.get("validation_missing", ["target_and_control", "evaluator_required"] if trace else []),
        editable_targets=[{k: v for k, v in field.items() if k not in {"value", "asset_digest", "sha256"}}
                          for field in snapshot["targets"]] if trace else [],
        matched_rule=execution.get("matched_rule"),
        run_estimate=run_estimate,
        token_budget=limit * run_estimate if limit else None,
        token_budget_basis="max_input_tokens_per_run",
        component_options=options,
        resolved_components=resolved,
        core=execution.get("core"),
        runtime_build=execution.get("runtime_build"),
        config_digest=snapshot["config_digest"],
    ), snapshot
