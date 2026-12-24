# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Judge one root execution against the frozen primary and required evaluators."""

import hashlib
import json
import re

from contracts.evolution_skill import script_digest

from contracts.constants.constants import DEFAULT_PASS_THRESHOLD
from nexent.core.agents.evaluation.scoring import judge_reference
from nexent.core.agents.evaluation.scoring import _build_evaluator_prompt, evaluate_code, evaluation_measurement
from management.services.model.runtime_api import invoke_chat_prompt
from nexent.core.models.response_text import remove_think_blocks
from nexent.core.agents.prompt.auxiliary import compose_auxiliary_prompt


PROCESS_COUNTS = ("calls", "repeats", "failures", "retries", "import_errors", "missing_steps")


def process_summary(parent, report):
    """Compare only complete, matched evidence from the same evaluator and case set."""
    before = {row["case_id"]: row for row in parent["cases"]}
    rows = report["cases"]
    if not rows or any(row["case_id"] not in before for row in rows):
        return {}
    pairs = [(before[row["case_id"]], row) for row in rows]
    summary = []
    for score in rows[0].get("scores", []):
        if not score.get("process_metrics"):
            continue
        eid = score["evaluator_id"]
        counts = [
            next((s.get("process_metrics") for s in row.get("scores", []) if s["evaluator_id"] == eid), None)
            for pair in pairs for row in pair
        ]
        if all(counts):
            totals = {k: [sum(c[k] for c in counts[i::2]) for i in (0, 1)] for k in PROCESS_COUNTS}
            summary.append({"evaluator_id": eid, "name": score["name"], "counts": totals})
    return {"process": summary} if summary else {}


async def _measure(ev, snapshot, case, receipt, events, history, user_id, tenant_id):
    query = case["inputs"]["query"]
    label = case["label"]
    expected = label.get("answer", "")
    actual = receipt["root_answer"]
    try:
        if ev.get("evaluator_type") == "code":
            from contracts.constants.environment import EVALUATOR_CODE_SCORING_TIMEOUT_SECONDS

            result = evaluate_code(ev, query, expected, actual, events, timeout=EVALUATOR_CODE_SCORING_TIMEOUT_SECONDS)
        else:
            expected = judge_reference(expected, label.get("requirements"))
            prompt = _build_evaluator_prompt(
                ev, query, expected, actual, events, snapshot.get("judge_context_window", 4096),
                [{"role": m.role, "content": m.content} for m in history],
            )
            response = await invoke_chat_prompt(
                model_id=snapshot.get("judge_model_id") or snapshot["model_ref"]["model_id"],
                user_prompt=prompt,
                system_prompt=compose_auxiliary_prompt(snapshot["prepared"]["language"], "evaluation_judge").system,
                user_id=user_id, tenant_id=tenant_id,
            )
            result = json.loads(remove_think_blocks(response))
    except Exception:
        # A code exception or failed judge call has no business score.
        result = None
    metric = evaluation_measurement(ev, result, evidence_ref=receipt["execution_id"])
    if ev.get("evaluator_type") == "code" and isinstance(result, dict):
        counts = result.get("process_metrics")
        if metric["status"] == "VALID" and isinstance(counts, dict) and all(
            type(counts.get(k)) is int and counts[k] >= 0 for k in PROCESS_COUNTS
        ):
            metric["process_metrics"] = {k: counts[k] for k in PROCESS_COUNTS}
        elif result.get("score") is None and result.get("reason") == "Missing execution events":
            metric["reason"] = "missing_execution_events"
    metric["name"] = ev.get("name", str(ev["evaluator_id"]))
    metric["passed"] = (
        metric["status"] == "VALID" and metric["raw_score"] >= ev.get("pass_threshold", DEFAULT_PASS_THRESHOLD)
    )
    return metric


async def assess_case(snapshot, case, receipt, events, history, user_id, tenant_id):
    by_id = {ev["evaluator_id"]: ev for ev in snapshot["evaluators"]}
    scores = []
    for eid in [snapshot["primary_evaluator_id"], *snapshot.get("required_evaluator_ids", [])]:
        ev = by_id.get(eid)
        if ev is None:
            missing = evaluation_measurement({"evaluator_id": eid}, None, evidence_ref=receipt["execution_id"])
            scores.append(dict(missing, name=str(eid), passed=False, reason="missing_evaluator"))
        else:
            scores.append(await _measure(ev, snapshot, case, receipt, events, history, user_id, tenant_id))
    failed = next((s for s in scores if s["status"] != "VALID"), None)
    return {
        "case_id": case["evaluation_set_case_id"], "receipt": receipt, "events": events,
        "answer": receipt["root_answer"], "scores": scores,
        "quality_score": None if failed else scores[0]["quality_score"],
        "status": "INVALID" if failed else "VALID", "passed": all(s["passed"] for s in scores),
        "required_passed": all(s["passed"] for s in scores[1:]),
        "reason": (failed or next((s for s in scores if not s["passed"]), scores[0]))["reason"],
    }


def _script_calls(skill, path, sha256):
    """Only comparable, completed calls may establish an effect."""
    for call in skill.get("script_calls") or ():
        if call.get("path") != path or call.get("sha256") != sha256 or call.get("success") is not True:
            continue
        pair = (call.get("arguments_digest"), call.get("result_digest"))
        if all(isinstance(d, str) and re.fullmatch(r"(?:sha256:)?[a-f0-9]{64}", d) for d in pair):
            yield tuple(d.removeprefix("sha256:") for d in pair)


def _ran_script(skill, path, text):
    return any(_script_calls(skill, path, script_digest(text)))


def missing_originals(reference, candidate, version):
    """Compare each edited script against the same case, binding and frozen file."""
    by_id = {row["case_id"]: row for row in reference["cases"]}
    missing = []
    for row in candidate["cases"]:
        expected = row.get("script_reference")
        if not expected:
            continue
        guide = _guide(by_id[row["case_id"]]["receipt"], expected)
        if not guide or not any(_script_calls(guide, expected["field_path"], expected[version])):
            missing.append(row["case_id"])
    return missing


def _observed(change, receipt):
    component, value = change["component"], change["after"]
    if component == "prompt":
        return receipt.get("prompt_section_digest") == _text_digest(value)
    if component.startswith("skill_"):
        for skill in receipt.get("skills", []):
            if skill["binding_id"] != change["binding_id"] or skill["skill_id"] != change["skill_id"]:
                continue
            if component == "skill_script":
                return _ran_script(skill, change["field_path"], value)
            if component == "skill_description":
                return skill.get("description_digest") == _text_digest(value) and skill["skill_read"]
            return skill["skill_read"] and skill.get("content_digest") == _text_digest(value.strip())
        return False
    for tool in receipt.get("tools", []):
        if tool["binding_id"] != change["binding_id"] or tool["tool_id"] != change["tool_id"]:
            continue
        calls = tool["calls"]
        if component == "tool_description":
            return bool(calls) and tool.get("tool_description_digest") == _text_digest(value)
        key = change["field_path"].split(".")[1]
        if component == "tool_parameter_description":
            return (tool["parameter_digests"].get(key) == _text_digest(value)
                    and any(key in call["arguments"] for call in calls))
        if component == "tool_config":
            return any(call["params"].get(key) == value for call in calls)
    return False


def _text_digest(text):
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def _missing(row, field):
    if row["status"] == "VALID":
        row.update(status="INCONCLUSIVE", passed=False, quality_score=None, reason="missing_effect:" + field)


def _guide(receipt, change):
    for skill in receipt.get("skills", []):
        if change["component"] == "new_skill":
            if skill["name"] == change["after"]["name"]:
                return skill
        elif skill["binding_id"] == change["binding_id"] and skill["skill_id"] == change["skill_id"]:
            return skill
    return None


def check_effects(rows, changes, target_ids, *, delta=None, full=True):
    """Check this edit per target, retaining evidence of inherited edits across the full set."""
    from management.services.evolution.decisions import field_key

    targets = [row for row in rows if row["case_id"] in target_ids]
    current = changes if delta is None else delta
    # A round edits one field. Keep hashes only, including when the edit reverts to the original.
    for edit in current:
        if edit["component"] == "skill_script":
            original = next((c["before"] for c in changes if field_key(c) == field_key(edit)), edit["after"])
            reference = {k: edit[k] for k in ("component", "skill_id", "binding_id", "field_path")}
            reference.update(parent=script_digest(edit["before"]), initial=script_digest(original))
            for row in targets:
                row["script_reference"] = reference
            if full and not any(field_key(c) == field_key(edit) for c in changes):
                for row in targets:
                    if not _observed(edit, row["receipt"]):
                        _missing(row, edit["field_path"])
    edited = {field_key(item) for item in current}
    for change in changes if full else current:
        if field_key(change) not in edited:
            if not any(_observed(change, row["receipt"]) for row in rows):
                for row in rows:
                    _missing(row, change["field_path"])
            continue
        for row in targets:
            if not _observed(change, row["receipt"]):
                _missing(row, change["field_path"])
        if full and change["component"] == "skill_description":
            controls = [row for row in rows if row["case_id"] not in target_ids]
            visible = _text_digest(change["after"])
            for row in controls:
                guide = _guide(row["receipt"], change)
                if guide and guide.get("description_digest") == visible and not guide["skill_read"]:
                    break
            else:
                for row in controls or targets:
                    _missing(row, "skill_negative_control")


def _effect(change, receipt):
    """Expose only the selected field, never arbitrary tool arguments or model messages."""
    component = change["component"]
    effect = {"component": component, "field_path": change.get("field_path", "content")}
    if change.get("binding_id") is not None:
        effect["binding_id"] = change["binding_id"]
    if component.startswith("skill_") or component == "new_skill":
        guide = _guide(receipt, change)
        effect["skill_read"] = bool(guide and guide.get("skill_read"))
        if guide and guide.get("script_calls"):
            effect["script_calls"] = guide["script_calls"]
        if component == "new_skill":
            return dict(effect, observed=effect["skill_read"] and all(
                _ran_script(guide, path, text) for path, text in change["after"].get("files", {}).items()
            ))
    if component.startswith("tool_"):
        calls = [call for tool in receipt.get("tools", [])
                 if tool["binding_id"] == change["binding_id"] and tool["tool_id"] == change["tool_id"]
                 for call in tool.get("calls", [])]
        effect["called"] = bool(calls)
        if component != "tool_description":
            key = change["field_path"].split(".")[1]
            source = "params" if component == "tool_config" else "arguments"
            values = [call.get(source, {}).get(key) for call in calls]
            effect["values"] = [value for value in values if type(value) in (int, float, bool)]
    return dict(effect, observed=_observed(change, receipt))


def case_evidence(rows, changes):
    return [dict(case_id=row["case_id"], execution_id=row["receipt"]["execution_id"],
                 effects=[_effect(change, row["receipt"]) for change in changes]) for row in rows]


def check_joint_skill(rows, skill, groups):
    """An unpublished skill must work for variants without capturing unrelated intents."""
    positives = set(groups["positive"])
    variants = set(groups["varied_input"])
    negatives = set(groups["negative"])
    positive_outputs = {r["answer"] for r in rows if r["case_id"] in positives}
    files = skill.get("files") or {}
    positive_args, positive_results = set(), set()
    for row in rows:
        if row["case_id"] not in positives or row["status"] != "VALID" or not files:
            continue
        guide = next((s for s in row["receipt"]["skills"] if s["name"] == skill["name"]), {})
        for path, text in files.items():
            for args, result in _script_calls(guide, path, script_digest(text)):
                positive_args.add(args)
                positive_results.add(result)
    for row in rows:
        if row["status"] != "VALID":
            continue
        case_id = row["case_id"]
        guide = next((s for s in row["receipt"]["skills"] if s["name"] == skill["name"]), None)
        if not guide or guide.get("description_digest") != _text_digest(skill["description"]):
            row.update(status="INCONCLUSIVE", passed=False, quality_score=None, reason="missing_skill_description")
        elif case_id in positives | variants and (
            not guide["skill_read"] or guide.get("content_digest") != _text_digest(skill["content"].strip())
        ):
            row.update(status="INCONCLUSIVE", passed=False, quality_score=None, reason="missing_skill_read")
        elif case_id in positives | variants and any(
            not _ran_script(guide, path, text) for path, text in files.items()
        ):
            _missing(row, "skill_script")
        elif case_id in variants and files and not any(
            args not in positive_args and result not in positive_results
            for path, text in files.items()
            for args, result in _script_calls(guide, path, script_digest(text))
        ):
            row.update(passed=False, reason="unchanged_variant_script")
        elif case_id in negatives and (guide["skill_read"] or guide.get("script_calls")):
            row.update(passed=False, reason="unexpected_skill_read")
        elif case_id in variants and row["answer"] in positive_outputs:
            row.update(passed=False, reason="unchanged_variant_answer")
