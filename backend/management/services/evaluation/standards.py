# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Scoring prerequisites for imported replies and private validation material."""

from functools import lru_cache

from nexent.core.agents.evaluation.scoring import scoring_requirements


@lru_cache(maxsize=128)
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


def case_issue(case, evaluators, *, private=False, require_answer=False):
    ref = case.get("source_ref")
    if ref and not (ref.get("reviewed_by") and ref.get("reviewed_at")):
        return "unreviewed_case"
    if not (ref or private or require_answer):
        return None  # Legacy datasets can use custom reference-free evaluators.
    label = case.get("label") or {}
    if str(label.get("answer") or "").strip():
        return None
    checks = scoring_requirements(label.get("requirements"))

    def supports(ev):
        if ev.get("evaluator_type") == "code":
            return (not private or ev.get("name") in checks) and process_only(ev.get("code"))
        return not private and checks and "{{expected}}" in (ev.get("prompt") or "")

    if not evaluators or not all(supports(ev) for ev in evaluators):
        return "verified_answer_required"
    return None
