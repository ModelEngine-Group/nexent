# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""One-field edits, lineage and promotion proofs for a frozen experiment."""

from math import isfinite

from contracts.evolution_skill import check_script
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
    elif target["component"] == "skill_script":
        check_script(target["field_path"], value)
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
    if key in current and target.get("skill_id") != current[key].get("skill_id"):
        raise ValueError("skill_binding_changed")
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


def change_origins(candidate_id, lineage, changes):
    """Follow only actual parent edges, resolving each remaining field once."""
    remaining = {field_key(change) for change in changes}
    origins = {}
    while candidate_id in lineage and remaining:
        parent_id, delta = lineage[candidate_id]
        key = field_key(delta)
        if key in remaining:
            origins[key] = candidate_id
            remaining.remove(key)
        candidate_id = parent_id
    return origins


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
    from management.services.evolution.scoring import missing_originals

    missing = missing_originals(parent, target, "parent")
    improved = policy.targets_improved(measured, baseline, keys, MARGIN)
    failed = [row["case_id"] for row in target["cases"] if not row["required_passed"]]
    return dict(
        identity=identity,
        target_case_ids=sorted(keys),
        baseline_scores_digest=policy.digest(baseline),
        target_scores_digest=digest(measured),
        qualified=improved and not failed and not missing,
        reason="missing_script_baseline" if missing else (
            "required_check_failed" if failed else "qualified" if improved else "target_not_improved"
        ),
        failed_case_ids=missing or failed
        or [int(k) for k in keys if not policy.first_improved(measured[k], baseline[k], MARGIN)],
    )


def decide_full(initial, parent, full, proof, identity):
    from openjiuwen.rsi.harness_rsi.single_harness import promotion_policy as policy

    start, previous, measured = scores(initial), scores(parent), scores(full)
    if set(start) != set(previous) or set(start) != set(measured):
        raise ValueError("incomplete_coverage")
    from management.services.evolution.scoring import missing_originals

    missing = missing_originals(initial, full, "initial") or missing_originals(parent, full, "parent")
    if missing:
        return dict(accepted=False, reason="missing_script_baseline", failed_case_ids=missing)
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
