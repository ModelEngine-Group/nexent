# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Existing tool observation and monitoring wrappers."""

import functools
import inspect
from contextlib import contextmanager
from typing import Any, Callable, Dict

from nexent.monitor import get_monitoring_manager


def _tool_name(tool_obj: Any) -> str:
    """Return the most useful tool name for monitoring."""
    return (
        getattr(tool_obj, "name", None)
        or getattr(tool_obj, "__name__", None)
        or type(tool_obj).__name__
    )


def _is_retriever_tool(tool_obj: Any) -> bool:
    """Classify tools that should use RETRIEVER rather than TOOL semantics."""
    name = type(tool_obj).__name__
    return name in ("KnowledgeBaseSearchTool", "SearchMemoryTool")


def _build_tool_input(callable_obj: Callable, args: tuple, kwargs: Dict[str, Any], inputs=None) -> Dict[str, Any]:
    """Best-effort conversion of tool call arguments into span input attributes."""
    try:
        signature = inspect.signature(callable_obj)
        bound = signature.bind_partial(*args, **kwargs)
        values = dict(bound.arguments)
        if isinstance(inputs, dict):
            # Include only public tool parameters with an actual Python default.
            for key, parameter in signature.parameters.items():
                if key in inputs and key not in values and type(parameter.default) in (str, int, float, bool, type(None)):
                    values[key] = parameter.default
        return values
    except (TypeError, ValueError):
        tool_input: Dict[str, Any] = {}
        if args:
            tool_input["args"] = list(args)
        if kwargs:
            tool_input.update(kwargs)
        return tool_input


def _wrap_tool_with_monitoring(tool_obj: Any, agent_name: str, observer=None, *, retriever_only=False) -> Any:
    """Wrap smolagents tools and callables with a tool span."""
    if getattr(tool_obj, "_nexent_monitoring_wrapped", False):
        return tool_obj

    monitoring_manager = get_monitoring_manager()
    tool_name = _tool_name(tool_obj)
    is_retriever_tool = _is_retriever_tool(tool_obj)

    @contextmanager
    def monitored_span(target, args, kwargs):
        from nexent.core.agents.resources.tool_tracing import (
            binding_rejection,
            record_tool_preview,
            tool_execution_trace,
        )
        from nexent.monitor.local_content import local_capture_enabled

        local = local_capture_enabled(monitoring_manager)
        tool_input = _build_tool_input(target, args, kwargs, getattr(tool_obj, "inputs", None))
        if tool_name == "run_sandbox_command":
            tool_input = {k: v for k, v in tool_input.items() if k in {"command", "args", "mode"}}
        if is_retriever_tool and (retriever_only or not local):
            attributes = {}
            if local:
                from nexent.monitor.run_capture import tool_capture_attributes

                attributes = tool_capture_attributes(monitoring_manager, tool_obj, observer)
            # Jiuwen has already opened the outer TOOL span. Retain the retrieval details only.
            with monitoring_manager.trace_retriever_call(
                tool_name, agent_name, tool_input, **attributes,
            ):
                yield
            return
        if local:
            rejected = binding_rejection(target, tool_name, args, kwargs)
            if rejected is not None:
                # Let Python raise its original binding error without recording a tool execution.
                with rejected:
                    yield
                return
        source = "mcp" if isinstance(getattr(tool_obj, "_nexent_mcp_server_url", None), str) else "tool"
        with tool_execution_trace(
            lambda: monitoring_manager, tool_name, agent_name, {"nexent.tool.source": source},
            tool_input=tool_input, tool=tool_obj, observer=observer,
        ):
            if is_retriever_tool:
                with monitoring_manager.trace_retriever_call(tool_name, agent_name, tool_input):
                    yield
            else:
                record_tool_preview(monitoring_manager, "input", tool_input)
                yield

    def set_monitored_output(result: Any) -> None:
        from nexent.core.agents.resources.tool_tracing import record_returned_tool, record_tool_preview

        if is_retriever_tool:
            from nexent.monitor.local_content import local_capture_enabled

            monitoring_manager.set_retriever_output(result)
            if retriever_only or not local_capture_enabled(monitoring_manager):
                return
        else:
            record_tool_preview(monitoring_manager, "output", result)
        if not record_returned_tool(result) and not is_retriever_tool:
            monitoring_manager.set_tool_output(result)

    if hasattr(tool_obj, "forward") and callable(tool_obj.forward):
        original_forward = tool_obj.forward

        if inspect.iscoroutinefunction(original_forward):
            @functools.wraps(original_forward)
            async def monitored_forward(*args, **kwargs):
                with monitored_span(original_forward, args, kwargs):
                    result = await original_forward(*args, **kwargs)
                    set_monitored_output(result)
                    return result
        else:
            @functools.wraps(original_forward)
            def monitored_forward(*args, **kwargs):
                with monitored_span(original_forward, args, kwargs):
                    result = original_forward(*args, **kwargs)
                    set_monitored_output(result)
                    return result

        tool_obj.forward = monitored_forward
        setattr(tool_obj, "_nexent_monitoring_wrapped", True)
        return tool_obj

    if callable(tool_obj):
        original_callable = tool_obj

        if inspect.iscoroutinefunction(original_callable):
            @functools.wraps(original_callable)
            async def monitored_callable(*args, **kwargs):
                with monitored_span(original_callable, args, kwargs):
                    result = await original_callable(*args, **kwargs)
                    set_monitored_output(result)
                    return result
        else:
            @functools.wraps(original_callable)
            def monitored_callable(*args, **kwargs):
                with monitored_span(original_callable, args, kwargs):
                    result = original_callable(*args, **kwargs)
                    set_monitored_output(result)
                    return result

        setattr(monitored_callable, "_nexent_monitoring_wrapped", True)
        return monitored_callable

    return tool_obj
