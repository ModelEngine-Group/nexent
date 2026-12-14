# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""One-field edits, lineage and promotion proofs for a frozen experiment."""

from math import isfinite

from management.services.evolution.preflight import digest

MARGIN = 0.05


def field_key(entry):
    return entry["component"], entry.get("binding_id"), entry["field_path"]


def validate_value(target, value):
    if target["component"] == "tool_config":
        expected = int if target["type"] == "integer" else float
        if type(value) is not expected or not target["min"] <= value <= target["max"]:
            raise ValueError("invalid_preset")
    elif not isinstance(value, str) or not value.strip():
        raise ValueError("empty_replacement")
    elif target["component"] == "skill_content" and value.lstrip().startswith("---"):
        from nexent.skills.skill_loader import SkillLoader

        if SkillLoader._split_frontmatter(value.lstrip())[0] is not None:
            raise ValueError("skill_header_changed")
    elif target["component"] == "skill_description" and len(value) > 1000:
        raise ValueError("description_too_long")
    return value


def apply_edit(parent, target, value):
    """Do not mutate the approved ancestor or turn a sibling into a parent."""
    validate_value(target, value)
    current = {field_key(row): row for row in parent}
    key = field_key(target)
    before = current.get(key, {}).get("after", target["value"])
    if before == value:
        raise ValueError("no_change")
    delta = {k: v for k, v in target.items() if k != "value"}
    delta.update(before=before, after=value)
    if target["value"] == value:
        current.pop(key)
    else:
        current[key] = dict(delta, before=target["value"])
    return delta, list(current.values())


def artifact_revisions(candidates):
    """Number edits by creation order but inherit bindings along the actual parent edge."""
    counts, by_candidate, revisions = {}, {}, {}
    for cid, parent, delta in candidates:
        inherited = by_candidate.get(parent, {}).copy()
        kind = "skill" if delta["component"] == "new_skill" else delta["component"].split("_")[0]
        key = kind, delta.get("binding_id")
        previous = inherited.get(key, 0)
        if delta.get("before") != delta["after"]:
            counts[key] = counts.get(key, 0) + 1
            inherited[key] = counts[key]
        revisions[cid] = dict(
            kind=kind,
            binding_id=key[1],
            revision_no=inherited.get(key, 0),
            parent_revision_no=previous,
            component=delta["component"],
            field_path=delta["field_path"],
        )
        by_candidate[cid] = inherited
    return revisions


def scores(report):
    if report["status"] != "VALID" or not report["cases"]:
        raise ValueError("invalid_report")
    result = {}
    for row in report["cases"]:
        score = row["quality_score"]
        if (
            row["status"] != "VALID"
            or type(score) not in (float, int)
            or not isfinite(score)
            or not 0 <= score <= 1
        ):
            raise ValueError("invalid_score")
        key = str(row["case_id"])
        if key in result:
            raise ValueError("duplicate_result")
        result[key] = score
    return result


def screen(parent, target, ids, identity):
    from openjiuwen.rsi.harness_rsi.single_harness import promotion_policy as policy

    baseline, measured = scores(parent), scores(target)
    keys = {str(i) for i in ids}
    if not keys or set(measured) != keys or not keys <= set(baseline):
        raise ValueError("incomplete_coverage")
    improved = policy.targets_improved(measured, baseline, keys, MARGIN)
    failed = [row["case_id"] for row in target["cases"] if not row["required_passed"]]
    return dict(
        identity=identity,
        target_case_ids=sorted(keys),
        baseline_scores_digest=policy.digest(baseline),
        target_scores_digest=digest(measured),
        qualified=improved and not failed,
        reason="required_check_failed" if failed else "qualified" if improved else "target_not_improved",
        failed_case_ids=failed
        or [int(k) for k in keys if not policy.first_improved(measured[k], baseline[k], MARGIN)],
    )


def decide_full(initial, parent, full, proof, identity):
    from openjiuwen.rsi.harness_rsi.single_harness import promotion_policy as policy

    start, previous, measured = scores(initial), scores(parent), scores(full)
    if set(start) != set(previous) or set(start) != set(measured):
        raise ValueError("incomplete_coverage")
    if (
        identity != proof["identity"]
        or not proof["qualified"]
        or policy.digest(previous) != proof["baseline_scores_digest"]
    ):
        raise ValueError("invalid_target_proof")
    decision = policy.full_evaluation_decision(
        measured,
        previous,
        set(proof["target_case_ids"]),
        max_regression=MARGIN,
        proof=proof,
        identity=identity,
    )
    required = [r["case_id"] for r in full["cases"] if not r["required_passed"]]
    protected = [int(k) for k in start if start[k] - measured[k] > MARGIN + policy.EPSILON]
    failures = decision["failed_target_case_ids"] + decision["regressed_non_target_case_ids"]
    decision["failed_case_ids"] = sorted(set(required + protected + [int(k) for k in failures]))
    if required:
        decision.update(accepted=False, reason="required_check_failed")
    elif protected and decision["accepted"]:
        decision.update(accepted=False, reason="initial_regression")
    return decision
