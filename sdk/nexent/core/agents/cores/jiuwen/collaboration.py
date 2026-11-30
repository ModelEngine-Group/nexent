# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Bind Nexent-owned collaborators to Jiuwen's AgentCard dispatch."""

import asyncio
import json
from contextlib import contextmanager
from contextvars import ContextVar

from jsonschema import validate
from openjiuwen.core.foundation.tool import ToolCard
from openjiuwen.core.runner import Runner
from openjiuwen.core.single_agent import AgentCard, BaseAgent
from openjiuwen.core.single_agent.ability_manager import AbilityManager
from openjiuwen.harness.deep_agent import DeepAgent
from openjiuwen.harness.factory import apply_deep_agent_parts, resolve_deep_agent_parts

from nexent.core.concurrency import DEFAULT_PARALLEL_TASK_WORKERS


_dispatch = ContextVar("jiuwen_collaboration_dispatch", default=None)
_native_tool_dispatch = ContextVar("jiuwen_native_tool_dispatch", default=None)
_parallel_batch = ContextVar("jiuwen_parallel_batch", default=frozenset())
_a2a_batch_slots = ContextVar("jiuwen_a2a_batch_slots", default=None)


@contextmanager
def collaboration_dispatch(session_id, provider_call_id):
    """Bind trusted dispatch identity to one native or controlled Python invocation."""
    token = _dispatch.set((session_id, provider_call_id))
    try:
        yield
    finally:
        _dispatch.reset(token)


def native_tool_call_id(session_id, name):
    dispatch = _native_tool_dispatch.get()
    if dispatch is None or dispatch[1] != name:
        return None
    if dispatch[0] != session_id:
        raise PermissionError("Jiuwen tool call is not owned by this session")
    return dispatch[2]


def is_parallel_dispatch(call_id):
    return call_id in _parallel_batch.get()


def current_a2a_batch_slots():
    return _a2a_batch_slots.get()


class _CollaborationAbilityManager(AbilityManager):
    def __init__(self, owner_id):
        super().__init__(owner_id=owner_id)
        self.collaborators = {}
        self.dispatch_tools = set()
        self.resource_accesses = {}

    def add_collaborator(self, agent, *, parallel_safe):
        card = agent.card
        if self.get(card.name) is not None:
            raise ValueError(f"Duplicate Jiuwen ability name: {card.name}")
        registered = Runner.resource_mgr.add_agent(card, lambda: agent)
        if registered.is_err():
            raise registered.msg()
        self.collaborators[card.name] = ToolCard(name=card.name, parallel_safe=parallel_safe)
        self.add(card)

    async def _execute_parallel_tool_tasks(self, tool_calls, tasks, tool_cards=None, *, on_task_started=None):
        # Jiuwen 0.1.19 reads concurrency policy from ToolCards only. Supply
        # the AgentCards' policy here while leaving dispatch and barriers native.
        cards = {**(tool_cards or {}), **self.collaborators}
        results = []
        start = 0
        while start < len(tool_calls):
            end = self._batch_end(tool_calls, start, cards)
            batch = tool_calls[start:end]
            token = _parallel_batch.set(frozenset(call.id for call in batch) if len(batch) > 1 else frozenset())
            slots = asyncio.Semaphore(DEFAULT_PARALLEL_TASK_WORKERS) if len(batch) > DEFAULT_PARALLEL_TASK_WORKERS else None
            slot_token = _a2a_batch_slots.set(slots)
            try:
                results.extend(await super()._execute_parallel_tool_tasks(
                    batch, tasks[start:end], cards, on_task_started=on_task_started,
                ))
            finally:
                _a2a_batch_slots.reset(slot_token)
                _parallel_batch.reset(token)
            start = end
        return results

    def _batch_end(self, calls, start, cards):
        occupied = []
        for index in range(start, len(calls)):
            targets = self._call_accesses(calls[index], cards)
            if targets is None or any(left.conflicts(right) for left in targets for right in occupied):
                return max(index, start + 1)
            occupied.extend(targets)
        return len(calls)

    def _call_accesses(self, call, cards):
        if call.name not in cards or not self._is_parallel_safe_tool_call(call, cards):
            return None
        resolver = self.resource_accesses.get(call.name)
        if resolver is None:
            return ()
        try:
            arguments = json.loads(call.arguments) if isinstance(call.arguments, str) else call.arguments
            return resolver(arguments) if isinstance(arguments, dict) else None
        except Exception:
            # An unresolved target can still use normal tool validation in isolation.
            return None

    async def _execute_single_tool_call(self, tool_call, session, tag=None, callback_context=None):
        if tool_call.name in self.dispatch_tools:
            if not isinstance(tool_call.id, str) or not tool_call.id.strip():
                raise PermissionError("Jiuwen tool call ID is missing")
            token = _native_tool_dispatch.set((session.get_session_id(), tool_call.name, tool_call.id))
            try:
                return await super()._execute_single_tool_call(tool_call, session, tag, callback_context)
            finally:
                _native_tool_dispatch.reset(token)
        if tool_call.name not in self.collaborators:
            return await super()._execute_single_tool_call(tool_call, session, tag, callback_context)
        if not isinstance(tool_call.id, str) or not tool_call.id.strip():
            raise PermissionError("Jiuwen collaborator call ID is missing")
        # The native agent-as-tool branch assigns this scoped session before
        # Runner.invoke. Release it after Runner has finished its post-run work.
        session_id = f"{session.get_session_id()}:{tool_call.id}"
        try:
            with collaboration_dispatch(session_id, tool_call.id):
                return await super()._execute_single_tool_call(tool_call, session, tag, callback_context)
        finally:
            await Runner.release(session_id)


class CollaborationAgent(BaseAgent):
    """A native delegate whose body stays under Nexent's execution policy."""

    def __init__(self, card, parent_session, execute):
        super().__init__(card)
        self.parent_session = parent_session
        self.execute = execute

    def configure(self, config):
        self._config = config
        return self

    async def invoke(self, inputs, session=None):
        session_id = session.get_session_id() if session is not None else ""
        if not isinstance(session_id, str) or not session_id.startswith(f"{self.parent_session}:"):
            raise PermissionError("Jiuwen collaborator is not owned by this session")
        dispatch = _dispatch.get()
        if dispatch is None or dispatch[0] != session_id:
            raise PermissionError("Jiuwen collaborator dispatch identity could not be verified")
        arguments = {key: value for key, value in inputs.items() if key != "conversation_id"}
        validate(arguments, self.card.input_params)
        return await self.execute(arguments, provider_call_id=dispatch[1])

    async def stream(self, inputs, session=None, stream_modes=None):
        yield await self.invoke(inputs, session=session)


def create_collaboration_host(model, **settings):
    parts = resolve_deep_agent_parts(model, **settings)
    agent = DeepAgent(parts.config.card)
    agent.ability_manager = _CollaborationAbilityManager(parts.config.card.id)
    apply_deep_agent_parts(agent, parts)
    return agent


def remove_run_abilities(agent):
    for card in agent.ability_manager.list():
        if isinstance(card, AgentCard):
            Runner.resource_mgr.remove_agent(card.id)
        elif isinstance(card, ToolCard):
            Runner.resource_mgr.remove_tool(card.id)
        else:
            continue
        agent.ability_manager.remove(card.name)
