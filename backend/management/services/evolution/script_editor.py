# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Bound one native OpenJiuwen script edit, including its JSON repair."""

import asyncio
import logging
from collections import Counter
from uuid import uuid4

from openjiuwen.core.foundation.llm import UserMessage
from openjiuwen.core.session.agent import Session
from openjiuwen.harness.rails.base import DeepAgentRail
from openjiuwen.rsi.harness_rsi.member_optimizer import action_executor as native

logger = logging.getLogger(__name__)
MAX_TURNS = 12
TIMEOUT = 120
FINAL = ('File editing has ended. Do not call tools or provide file contents. Return only '
         '{"status":"succeeded","errors":[]} if the requested edit is complete, otherwise '
         '{"status":"failed","errors":["reason"]}.')


class ScriptBudget(DeepAgentRail):
    def __init__(self, target):
        super().__init__()
        self.target = target
        self.original = self.last = target.read_bytes()
        self.seen = {self.original}
        self.reads = Counter()
        self.turns = 0
        self.finalizing = False
        self.stalled = False

    async def after_tool_call(self, ctx):
        if self.target.is_symlink():
            raise ValueError("unexpected_link")
        current = self.target.read_bytes()
        if current != self.last:
            self.stalled |= current in self.seen
            self.seen.add(current)
            self.last = current
            self.reads.clear()
        elif "read" in ctx.inputs.tool_name.lower():
            key = str(ctx.inputs.tool_args)
            self.reads[key] += 1
            self.stalled |= self.reads[key] >= 3

    async def before_model_call(self, ctx):
        if self.turns >= MAX_TURNS:
            raise ValueError("script_edit_limit")
        self.turns += 1
        if self.target.is_symlink():
            raise ValueError("unexpected_link")
        data = self.target.read_bytes()
        if data != self.original:
            try:
                compile(data.decode("utf8"), self.target.name, "exec")
            except SyntaxError:
                pass  # Allow a partial edit to be completed within the same budget.
            else:
                self.finalizing = True
        if self.finalizing or self.stalled or self.turns == MAX_TURNS:
            ctx.inputs.tools = None
            ctx.extra["_finalizing_max_iterations"] = True
            await ctx.context.add_messages(UserMessage(content=FINAL))


async def edit(work, action, behavior, ref):
    editor = native.MemberActionExecutorAgent(model_config_ref=ref)
    path = action.target_path
    budget = ScriptBudget(work / path)
    request = editor._build_user_message(action, behavior, [], [], action_worktree=work)
    request += ("\nApply the complete Python change in one edit. No shell or verification reads. "
                "Only edit " + path + ". Then return status and errors as JSON.")
    agent = native.create_action_execution_agent(
        model_config_ref=ref, workspace=work, declared_write_paths=[path],
        enable_skill_creator=False, extra_rails=[budget],
    )
    try:
        async with native.optimizer_agent_resources(agent), asyncio.timeout(TIMEOUT):
            for attempt in range(2):
                remaining = MAX_TURNS - budget.turns
                if remaining <= 0:
                    raise ValueError("script_edit_limit")
                response = await agent.invoke(
                    inputs={"query": request, "_host_max_iterations": remaining},
                    session=Session(session_id=f"script_{uuid4().hex}", card=agent.card),
                )
                if budget.stalled:
                    raise ValueError("script_edit_stalled")
                try:
                    result = editor._parse_action_response(native.extract_agent_text(response))
                except ValueError as exc:
                    if attempt or budget.target.read_bytes() == budget.original:
                        raise ValueError("script_edit_failed") from exc
                    budget.finalizing = True
                    request = "You edited " + path + ". " + FINAL
                    continue
                if result["status"] != "succeeded" or result.get("errors") or result.get("file_writes"):
                    raise ValueError("script_edit_failed")
                break
    except TimeoutError as exc:
        logger.warning("script_edit_timeout seconds=%s turns=%s", TIMEOUT, budget.turns)
        raise ValueError("script_edit_timeout") from exc
    finally:
        logger.info("script_edit_finished turns=%s stalled=%s", budget.turns, budget.stalled)

    if budget.target.is_symlink() or budget.target.read_bytes() == budget.original:
        raise ValueError("script_edit_failed")
    written = editor._sync_action_registries(
        action_worktree=work, action=action, declared_paths=native.resolve_declared_paths(action),
        written_files=[path],
    )
    if native._validate_generated_action_resources(work, action, written):
        raise ValueError("script_edit_failed")
