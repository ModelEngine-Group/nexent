# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Safe, call-scoped tracing at actual tool execution boundaries."""

import hashlib
import inspect
import json
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from functools import partial
from uuid import uuid4

from nexent.monitor.local_content import local_capture_enabled, local_content_value, set_local_span_content
from nexent.monitor.tool_arguments import rejection_phase

from .tool_errors import tool_trace_message


_active_trace = ContextVar("active_tool_trace", default=(None, False, {}))


def active_tool_attributes():
    return _active_trace.get()[2]


def record_tool_preview(manager, field, value):
    """Only the smolagents business-tool wrapper opts into public payload previews."""
    span = _active_trace.get()[0]
    try:
        if span is not None and span.is_recording() is True:
            span.set_attributes(manager.tool_preview_attributes(field, value))
    except Exception:
        # A failed conversion must never publish raw data or interrupt the tool.
        pass


def binding_rejection(target, name, args, kwargs):
    """Observe invalid Python argument binding without validating values or calling a tool twice."""
    if not (inspect.ismethod(target) or inspect.isfunction(target)):
        return None
    try:
        if inspect.getattr_static(target, "__signature__", None) is not None:
            return None
        signature = inspect.signature(target, follow_wrapped=False)
    except (TypeError, ValueError):
        return None
    try:
        bound = signature.bind_partial(*args, **kwargs)
    except (TypeError, ValueError):
        reason, missing = "arguments_schema_mismatch", ()
    else:
        missing = [
            key for key, param in signature.parameters.items()
            if param.default is param.empty and param.kind not in (param.VAR_POSITIONAL, param.VAR_KEYWORD)
            and key not in bound.arguments
        ]
        if not missing:
            return None
        reason = "arguments_required"
    return rejection_phase(active_tool_attributes().get("nexent.model.request_id"), reason, name, missing)


@contextmanager
def tool_execution_trace(
    manager_factory, name, agent_name, attributes, *, tool_input=None, tool=None, observer=None, metadata_provider=None,
):
    manager_context, span = None, None
    capture_body = False
    try:
        if metadata_provider is None:
            from nexent.monitor import get_agent_monitoring_context

            metadata_provider = get_agent_monitoring_context
        metadata = metadata_provider()
        attributes = dict(attributes)
        parent = active_tool_attributes()
        if "nexent.tool.local_call_id" not in attributes:
            call_id = getattr(observer, "current_tool_call_id", None)
            if not isinstance(call_id, str) or not call_id or call_id == parent.get("nexent.tool.local_call_id"):
                call_id = uuid4().hex
            attributes["nexent.tool.local_call_id"] = call_id
            attributes["nexent.tool.parent_call_id"] = parent.get("nexent.tool.local_call_id")
            attributes.setdefault("nexent.model.request_id", parent.get("nexent.model.request_id"))
            attributes.setdefault("nexent.runtime.step_number", parent.get("nexent.runtime.step_number"))
        extra = getattr(metadata, "extra_metadata", None)
        run_id = extra.get("agentos_run_id") if isinstance(extra, dict) else None
        if isinstance(run_id, str) and run_id:
            attributes = {**attributes, "nexent.agentos.run_id": run_id}
        manager = manager_factory()
        capture_body = local_capture_enabled(manager)
        if tool is not None and capture_body:
            from nexent.monitor.run_capture import tool_capture_attributes

            attributes = {**tool_capture_attributes(manager, tool, observer), **attributes}
        if capture_body:
            attributes["nexent.local.nexent.call_id"] = attributes["nexent.tool.local_call_id"]
        manager_context = manager.trace_tool_call(
            name, agent_name, safe_diagnostics=True,
            safe_error_message=partial(
                tool_trace_message, source=attributes.get("nexent.tool.source", "tool"), name=name,
                lang=getattr(observer, "lang", None) or getattr(metadata, "language", "en"),
            ),
            **{key: value for key, value in attributes.items() if value is not None},
        )
        span = manager_context.__enter__()
    except Exception:
        manager_context = None
    context = {key: attributes.get(key) for key in (
        "nexent.tool.local_call_id", "nexent.tool.source", "nexent.model.request_id", "nexent.runtime.step_number",
    )}
    token = _active_trace.set((span, capture_body, context))
    try:
        _fingerprint(span, "input", tool_input)
        if span is not None and capture_body:
            try:
                set_local_span_content(span, "input", tool_input)
            except Exception:
                pass
        yield span
    except BaseException as exc:
        error_info = sys.exc_info()
        if span is not None:
            try:
                cancelled = type(exc).__name__ in {"RunTerminated", "CancelledError", "GeneratorExit"}
                span.set_attributes({
                    "nexent.tool.execution_state": "cancelled" if cancelled else "raised",
                    "nexent.business_status": "cancelled" if cancelled else "failed",
                })
            except Exception:
                pass
        if manager_context is not None:
            try:
                manager_context.__exit__(*error_info)
            except BaseException:
                pass
        raise
    else:
        if manager_context is not None:
            try:
                manager_context.__exit__(None, None, None)
            except Exception:
                pass
    finally:
        _active_trace.reset(token)


def tool_result_state(result, source):
    """Separate a normal return from a structured business error without rewriting the body."""
    value = result.model_dump() if hasattr(result, "model_dump") else result
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            pass
    failure = value
    if source == "mcp" and isinstance(value, dict) and set(value) == {"result"} and isinstance(value["result"], str):
        try:
            failure = json.loads(value["result"])
        except ValueError:
            pass
    is_error = isinstance(failure, dict) and (
        failure.get("success") is False or failure.get("isError") is True
        or failure.get("status") in ("error", "failed")
        or (failure.get("success") is not True and failure.get("status") != "success"
            and isinstance(failure.get("error"), str) and bool(failure["error"]))
    )
    return value, is_error


def record_returned_tool(result):
    """Record the active invocation, leaving legacy callers without this context untouched."""
    span, _, attributes = _active_trace.get()
    if span is None:
        return True
    try:
        if not hasattr(span, "is_recording") or span.is_recording() is not True:
            return False
        value, is_error = tool_result_state(result, attributes.get("nexent.tool.source"))
        record_tool_result(is_error, result, fingerprint_value=value)
    except Exception:
        _fingerprint(span, "output", result)
    return True


def record_tool_result(is_error, result, *, fingerprint_value):
    """Structured result state is separate from normal call-return success."""
    span, capture_body, _ = _active_trace.get()
    if span is not None:
        try:
            span.set_attributes({"nexent.tool.result.is_error": bool(is_error),
                                 "nexent.tool.execution_state": "returned"})
            _fingerprint(span, "output", fingerprint_value)
            if capture_body:
                set_local_span_content(span, "output", result)
        except Exception:
            pass


def _fingerprint(span, field, value):
    """Identify the redacted runtime observation without exporting its body."""
    if span is None:
        return
    prefix = f"nexent.tool.{field}"
    try:
        cleaned = local_content_value(value)
        encoded = json.dumps(cleaned, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), allow_nan=False).encode("utf-8")
        span.set_attributes({prefix + ".sha256": hashlib.sha256(encoded).hexdigest(),
                             prefix + ".size_bytes": len(encoded),
                             prefix + ".available": True,
                             prefix + ".representation": "redacted_runtime_value"})
    except Exception:
        try:
            span.set_attribute(prefix + ".available", False)
        except Exception:
            pass
