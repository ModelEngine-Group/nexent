# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Wrappers for sub-agents invoked by a managed parent.

The parent agent owns a single ``MessageObserver``. When the parent's ReAct
loop dispatches to a managed sub-agent (or to an external A2A wrapper), we
want the frontend to render that nested execution inside a dedicated container
so users can tell the main agent's thinking from the sub-agent's thinking.

This module provides :class:`SubAgentToolWrapper`, an opaque passthrough that
emits ``subagent_start`` / ``subagent_end`` observer signals around every
invocation while still behaving like a smolagents ``Tool`` from the parent's
perspective.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from dataclasses import replace
from typing import Any, Callable, Iterable

from nexent.core.utils.observer import MessageObserver
from nexent.monitor import (
    OPENINFERENCE_SPAN_KIND_AGENT,
    AgentRunMetadata,
    agent_monitoring_context,
    get_agent_monitoring_context,
    get_monitoring_manager,
)
from nexent.monitor.agent_core import recorded_core
from nexent.monitor.agent_fact import child_run_scope
from nexent.monitor.run_timing import RunTiming


class SubAgentDefinition:
    """Expose the managed-tool contract without allocating execution resources."""

    def __init__(self, name: str, description: str):
        self.name = name
        self.description = description
        self.inputs = {"task": {"type": "string", "description": "Task to execute."}}
        self.output_type = "string"
        self.managed_agents = {}
        self.tools = {}
        self.state = {}

    def get_runtime_metadata(self) -> dict:
        return deepcopy(self.state.get("metadata", {}))

    def set_runtime_metadata(self, metadata: dict) -> None:
        self.state["metadata"] = deepcopy(metadata)


class SubAgentToolWrapper:
    """Wrap an inner sub-agent ``Tool``/callable so the shared observer
    records a nesting boundary on every invocation.

    The wrapper is designed to satisfy smolagents' managed-agent contract:

    * Exposes ``name``, ``description``, ``inputs`` and ``output_type``
      attributes (forwarded from the inner agent when present).
    * Is callable: ``wrapper(task=...)`` runs the inner agent, optionally
      surfacing the task string into the ``subagent_start`` chunk.
    * Forwards every attribute read AND write to the inner agent via
      ``__getattr__`` / ``__setattr__`` so smolagents can mutate the wrapped
      agent's Tool contract fields without hitting read-only properties.

    The inner agent remains the source of truth for execution. The wrapper
    annotates the observer stream and scopes the nested Agent trace.
    """

    # Managed-agent orchestration must stay in the trusted Runtime process.
    # Remote code executors expose this wrapper through the authenticated host
    # tool bridge, while the inner agent uses its own sandbox executor.
    _nexent_execute_on_host = True

    # Attributes that live on the wrapper itself rather than being forwarded
    # to the inner agent. Anything else is dispatched via ``__getattr__`` /
    # ``__setattr__`` so the wrapper stays transparent.
    _WRAPPER_OWN_ATTRS = frozenset({
        "_inner",
        "_observer",
        "_agent_id",
        "_agent_name",
        "_invocation_name",
        "_runtime_identity",
        "_agent_version_name",
        "_agent_core",
        "_task_extractor",
        "_invocation_factory",
        "_on_success",
    })

    def __init__(
        self,
        inner_agent: Any,
        observer: MessageObserver,
        agent_id: Any = None,
        agent_name: str | None = None,
        invocation_name: str | None = None,
        task_extractor: Callable[[Iterable[Any], dict], str | None] | None = None,
        runtime_identity: dict | None = None,
        invocation_factory: Callable | None = None,
    ):
        # Set attributes through ``object.__setattr__`` so the new
        # ``__setattr__`` below (which forwards everything to the inner
        # agent) does not interfere with our own construction.
        object.__setattr__(self, "_inner", inner_agent)
        object.__setattr__(self, "_on_success", None)
        object.__setattr__(self, "_invocation_factory", invocation_factory)
        object.__setattr__(self, "_observer", observer)
        object.__setattr__(self, "_agent_id", agent_id)
        object.__setattr__(self, "_agent_version_name", (runtime_identity or {}).get("version_name"))
        object.__setattr__(self, "_agent_core", recorded_core((runtime_identity or {}).get("agent_core")))
        object.__setattr__(self, "_runtime_identity", {
            key: value for key, value in (runtime_identity or {}).items()
            if key in {"runtime_ref", "version_no", "display_name", "origin"} and value is not None
        })
        object.__setattr__(
            self,
            "_agent_name",
            agent_name
            if agent_name is not None
            else getattr(inner_agent, "name", None) or "subagent",
        )
        object.__setattr__(
            self,
            "_invocation_name",
            invocation_name,
        )
        # Optional callable that extracts the task string from the parent's
        # call args. Default: read the first positional arg or the ``task``
        # kwarg, whichever is present.
        object.__setattr__(
            self,
            "_task_extractor",
            task_extractor or _default_task_extractor,
        )

    # --- attribute dispatch -------------------------------------------------

    def __getattr__(self, item: str) -> Any:
        # ``__getattr__`` is only invoked when normal lookup fails, so any
        # attribute set on the wrapper (including smolagents-mutated fields)
        # is served from the wrapper's own ``__dict__`` first.
        return getattr(self._inner, item)

    def __setattr__(self, item: str, value: Any) -> None:
        # Wrapper-owned state stays on the wrapper. Anything else — most
        # importantly smolagents' Tool contract fields (``name``,
        # ``description``, ``inputs``, ``output_type``) — is forwarded to the
        # inner agent so its prompt rendering sees consistent values.
        if item in self._WRAPPER_OWN_ATTRS:
            object.__setattr__(self, item, value)
            return
        try:
            setattr(self._inner, item, value)
        except AttributeError:
            # Inner agent does not accept this attribute (e.g. some tools
            # raise on unknown attrs); fall back to storing it on the wrapper
            # so subsequent reads still work.
            object.__setattr__(self, item, value)

    def set_success_callback(self, callback):
        """Bind a parent-run completion hook without changing child configuration."""
        self._on_success = callback

    # --- invocation --------------------------------------------------------

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        """Invoke the inner agent and wrap the call with observer signals.

        The wrapper does not swallow exceptions; if the inner agent raises,
        we still emit ``subagent_end`` so the frontend nesting state stays
        balanced. Callers can still rely on the exception propagating up to
        smolagents for normal retry / fail semantics.

        A unique ``invocation_id`` (UUID4) is generated for each call and
        propagated to both ``subagent_start`` and ``subagent_end`` so the
        observer — and downstream consumers — can group every chunk produced
        during this invocation, even when sibling sub-agents execute in
        parallel.
        """
        return self._invoke(self._inner, args, kwargs)

    # Some smolagents versions dispatch via ``forward`` rather than
    # ``__call__``. Forward through to the inner agent's ``forward`` if it
    # exists, but still wrap with the observer signals.
    def forward(self, *args: Any, **kwargs: Any) -> Any:
        inner_forward = getattr(self._inner, "forward", None)
        target = inner_forward if callable(inner_forward) else self._inner
        return self._invoke(target, args, kwargs, forward_call=True)

    def _invoke(self, target: Callable, args: tuple, kwargs: dict, *, forward_call: bool = False) -> Any:
        """Keep tracing and observer boundaries identical for both entry points."""
        with self._observe_invocation(args, kwargs) as manager:
            invocation = (
                self._invocation_factory()
                if self._invocation_factory is not None
                else nullcontext(self._inner)
            )
            with invocation as agent:
                if self._invocation_factory is not None:
                    target = getattr(agent, "forward", agent) if forward_call else agent
                result = target(*args, **kwargs)
            self._record_result(manager, result)
            return result

    async def invoke_async(self, target, **kwargs):
        """Observe an asynchronous remote delegate for its full request lifetime."""
        with self._observe_invocation((), kwargs) as manager:
            result = await target(**kwargs)
            self._record_result(manager, result)
            return result

    def _record_result(self, manager, result):
        manager.set_openinference_output(result)
        if self._on_success is not None:
            self._on_success(self.name)

    @contextmanager
    def _observe_invocation(self, args, kwargs):
        task_text = self._task_extractor(args, kwargs)
        invocation_id = uuid.uuid4().hex
        if self._invocation_factory is None:
            from nexent.core.model_service.turn_usage import register_unreported_delegate

            register_unreported_delegate(invocation_id)
        start_kwargs = dict(self._runtime_identity)
        if self._invocation_name is not None:
            start_kwargs["invocation_name"] = self._invocation_name
        self._observer.add_subagent_start(
            agent_id=self._agent_id,
            agent_name=self._agent_name,
            task=task_text,
            invocation_id=invocation_id,
            **start_kwargs,
        )
        try:
            manager = get_monitoring_manager()
            parent = get_agent_monitoring_context() or AgentRunMetadata()
            metadata = replace(
                parent, agent_id=self._agent_id, agent_name=self._agent_name,
                agent_display_name=getattr(self._inner, "display_name", None), query=task_text,
                agent_version_no=self._runtime_identity.get("version_no"),
                agent_version_name=self._agent_version_name,
                extra_metadata={**(parent.extra_metadata or {}), "core_type": self._agent_core},
                monitoring_run_id=str(invocation_id),
                monitoring_parent_run_id=parent.monitoring_run_id,
            )
            attributes = manager.build_agent_run_attributes(metadata, attributes={
                "subagent.invocation_id": invocation_id,
                **({"parent.agent.id": parent.agent_id} if parent.agent_id is not None else {}),
                **({"parent.agent.name": parent.agent_name} if parent.agent_name is not None else {}),
            })
            timing = RunTiming(run_id=str(invocation_id))
            timing.start()
            with agent_monitoring_context(metadata), manager.trace_operation(
                f"agent.subagent.{self._agent_name}", OPENINFERENCE_SPAN_KIND_AGENT,
                run_timing=timing, **attributes,
            ):
                with child_run_scope(metadata, timing):
                    yield manager
        finally:
            end_kwargs = dict(self._runtime_identity)
            if self._invocation_name is not None:
                end_kwargs["invocation_name"] = self._invocation_name
            self._observer.add_subagent_end(
                agent_id=self._agent_id,
                agent_name=self._agent_name,
                invocation_id=invocation_id,
                **end_kwargs,
            )


def _default_task_extractor(args: Iterable[Any], kwargs: dict) -> str | None:
    """Best-effort extraction of the task string passed to a sub-agent.

    Sub-agents in Nexent typically expose ``task`` as their primary input,
    but the parent may also call positionally. We accept either form.
    """
    if "task" in kwargs and kwargs["task"] is not None:
        return str(kwargs["task"])
    for arg in args:
        if arg is None:
            continue
        if isinstance(arg, (str, int, float, bool)):
            return str(arg)
        if isinstance(arg, dict):
            task_value = arg.get("task")
            if task_value is not None:
                return str(task_value)
    return None
