# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Backend-owned plan validation, transitions and bounded HITL forms."""

import ast
import json
import uuid

from nexent.core.agents.contracts.clarification import ClarificationForm, _terminal_clarification_call


def build_plan(title, steps):
    """Validate only public plan content; execution state belongs to the tool."""
    from nexent.core.agents.contracts.config import AgentPlan, PlanStep

    if not isinstance(title, str) or not title.strip() or len(title) > 256:
        raise ValueError("Plan title must contain 1-256 characters")
    if not isinstance(steps, list) or not 1 <= len(steps) <= 32:
        raise ValueError("Plan requires 1-32 steps")
    seen = set()
    for step in steps:
        if not isinstance(step, dict) or not {"id", "title", "description"} <= set(step) <= {
            "id",
            "title",
            "description",
            "status",
        }:
            raise ValueError("Each step requires id, title, description and optional terminal status")
        if any(not isinstance(step[key], str) or not step[key].strip() for key in step):
            raise ValueError("Plan step fields must be nonempty strings")
        if len(step["id"]) > 128 or len(step["title"]) > 256 or step["id"] in seen:
            raise ValueError("Step IDs must be unique and bounded; titles must be bounded")
        if step.get("status", "pending") not in {"pending", "completed", "skipped"}:
            raise ValueError("Confirmed plan status must be pending, completed or skipped")
        seen.add(step["id"])
    content = json.dumps({"title": title, "steps": steps}, ensure_ascii=False, separators=(",", ":"))
    if len(content.encode("utf-8")) > 8000:
        raise ValueError("Plan content exceeds the 8000-byte HITL answer budget")
    plan = AgentPlan(
        plan_id=str(uuid.uuid4()),
        title=title,
        steps=[PlanStep(**{**step, "status": step.get("status", "pending")}) for step in steps],
    )
    plan.current_step_index = next(
        (i for i, step in enumerate(plan.steps) if step.status not in {"completed", "skipped"}), len(plan.steps)
    )
    return plan


def plan_form(plan, language="en"):
    """Reuse a choice and text answer; no new reply protocol is needed."""
    zh = str(language).startswith("zh")
    return ClarificationForm.model_validate(
        {
            "questions": [
                {
                    "id": "plan_action_" + plan.plan_id,
                    "type": "single_choice",
                    "required": True,
                    "title": "如何处理计划？" if zh else "How should we proceed with this plan?",
                    "options": [
                        {"id": "execute_plan", "label": "执行计划" if zh else "Execute plan"},
                        {"id": "execute_direct", "label": "不使用plan执行" if zh else "Execute without plan"},
                        {"id": "revise_plan", "label": "提出修改意见" if zh else "Request changes"},
                    ],
                },
                {
                    "id": "plan_content_" + plan.plan_id,
                    "type": "text",
                    "required": False,
                    "title": "修改意见（仅选择提出修改意见时填写）" if zh else "Feedback (for Request changes only)",
                },
            ]
        }
    )


def parse_plan_call(code):
    """Recognize an exclusive literal registration or proposal before business execution."""
    tree = ast.parse(code)
    if not any(
        (isinstance(node, ast.Name) and node.id == "create_plan")
        or (isinstance(node, ast.Attribute) and node.attr == "create_plan")
        or (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == "create_plan")
        or (isinstance(node, ast.arg) and node.arg == "create_plan")
        or (isinstance(node, ast.alias) and "create_plan" in (node.name, node.asname))
        for node in ast.walk(tree)
    ):
        return None
    if len(code) > 32768:
        raise ValueError("Plan action exceeds its size budget")
    call = _terminal_clarification_call(tree, "create_plan", {"title", "steps", "require_confirmation"})
    values = {}
    for keyword in call.keywords:
        nodes = list(ast.walk(keyword.value))
        if len(nodes) > 4096 or any(
            not isinstance(node, (ast.List, ast.Dict, ast.Constant, ast.Load)) for node in nodes
        ):
            raise ValueError("Plan arguments must be literal data")
        for node in nodes:
            if isinstance(node, ast.Dict):
                keys = [ast.literal_eval(key) for key in node.keys]
                if len(set(keys)) != len(keys):
                    raise ValueError("Duplicate plan fields")
        values[keyword.arg] = ast.literal_eval(keyword.value)
    if not {"title", "steps"} <= set(values):
        raise ValueError("Plan title and steps are required")
    if type(values.get("require_confirmation", True)) is not bool:
        raise ValueError("require_confirmation must be a boolean")
    return build_plan(values["title"], values["steps"]), values.get("require_confirmation", True)


def advance_plan(plan):
    """Maintain one model index and activate the next unfinished step."""
    index = next(
        (i for i, step in enumerate(plan.steps) if step.status not in {"completed", "skipped"}), len(plan.steps)
    )
    plan.current_step_index = index
    if index < len(plan.steps) and plan.steps[index].status == "pending":
        plan.steps[index].status = "in_progress"


def render_plan_review_text(plan, form):
    """Keep a complete readable fallback for clients that do not render plan events."""
    from nexent.core.agents.contracts.clarification import render_question_text

    rows = [plan.title, ""]
    rows.extend(f"{index}. {step.title}: {step.description}" for index, step in enumerate(plan.steps, 1))
    return "\n".join(rows) + "\n\n" + render_question_text(form)


def parse_plan_update_call(code):
    """Validate a standalone structural update before dispatching any business code."""
    tree = ast.parse(code)
    references = [node for node in ast.walk(tree) if isinstance(node, ast.Name) and node.id == "update_plan"]
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "update_plan"
    ]
    mentioned = references or any(
        (isinstance(node, ast.Attribute) and node.attr == "update_plan")
        or (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.arg))
            and getattr(node, "name", getattr(node, "arg", None)) == "update_plan"
        )
        or (isinstance(node, ast.alias) and "update_plan" in (node.name, node.asname))
        for node in ast.walk(tree)
    )
    if not mentioned:
        return None
    # Pure progress calls retain their ordinary tool execution path.
    if (
        calls
        and len(references) == len(calls)
        and all(
            len(call.args) <= 2 and all(keyword.arg in {"step_id", "status"} for keyword in call.keywords)
            for call in calls
        )
    ):
        return None
    if len(code) > 32768:
        raise ValueError("Plan action exceeds its size budget")
    call = _terminal_clarification_call(tree, "update_plan", {"title", "steps", "require_confirmation"})
    values = {}
    for keyword in call.keywords:
        nodes = list(ast.walk(keyword.value))
        if len(nodes) > 4096 or any(
            not isinstance(node, (ast.List, ast.Dict, ast.Constant, ast.Load)) for node in nodes
        ):
            raise ValueError("Plan arguments must be literal data")
        for node in nodes:
            if isinstance(node, ast.Dict):
                keys = [ast.literal_eval(key) for key in node.keys]
                if len(set(keys)) != len(keys):
                    raise ValueError("Duplicate plan fields")
        values[keyword.arg] = ast.literal_eval(keyword.value)
    if not {"title", "steps"} <= set(values):
        raise ValueError("Structural updates require title and steps")
    if type(values.get("require_confirmation", True)) is not bool:
        raise ValueError("require_confirmation must be a boolean")
    build_plan_revision(values["title"], values["steps"])
    return values


def build_plan_revision(title, steps):
    """Validate structure and optional assertions, without assigning execution facts."""
    if not isinstance(steps, list):
        raise ValueError("Plan requires a list of steps")
    for step in steps:
        if isinstance(step, dict) and "status" in step:
            status = step["status"]
            if not isinstance(status, str) or status not in {"pending", "in_progress", "completed", "skipped"}:
                raise ValueError("Step status assertion must be a valid plan status")
    return build_plan(
        title,
        [
            {key: value for key, value in step.items() if key != "status"} if isinstance(step, dict) else step
            for step in steps
        ],
    )
