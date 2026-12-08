# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Prepare an overflow replacement from the exact history sent in one step."""

import time
from copy import deepcopy

from nexent.core.model_service.contracts import ModelMessage
from nexent.core.model_service.service import ModelServiceError

from .bounded_summary import SUMMARY_TIMEOUT_SECONDS, summarize_with_splits
from .maintenance import AgentHistoryBoundary
from .models import ContextItemType, CurrentActionContextItem


_PREVIEW_EDGE = 800


def result_preview(text):
    if len(text) <= _PREVIEW_EDGE * 3:
        return None
    return text[:_PREVIEW_EDGE] + "\n[... execution output omitted ...]\n" + text[-_PREVIEW_EDGE:]


def _identity(message):
    return (
        message.semantic_role, message.content_parts, message.tool_call_id,
        [(call.name, call.provider_call_id, call.raw_arguments) for call in message.tool_calls],
    )


def _history_span(messages, history):
    """Only remove an unambiguous contiguous match of the authorized history."""
    if not history:
        return None
    needle = [_identity(message) for message in history]
    haystack = [_identity(message) for message in messages]
    matches = [index for index in range(len(haystack) - len(needle) + 1)
               if haystack[index:index + len(needle)] == needle]
    return (matches[0], matches[0] + len(needle)) if len(matches) == 1 else None


class AgentRequestRecovery:
    """A candidate must leave the source history unchanged until Core acceptance."""

    def __init__(self, manager, boundary, model, *, cancelled, deadline=None, native_results=None):
        self.manager, self.boundary, self.model = manager, boundary, model
        self.cancelled, self.deadline = cancelled, deadline
        self.candidate = None
        self.request_id = None
        self.cutoff = None
        self.showing_progress = False
        self.native_results = native_results if native_results is not None else {}
        self.preview_only = False
        self.rebuilt_request = None

    def _valid(self):
        current = self.manager.agent_history_boundary()
        return (not self.cancelled() and isinstance(self.boundary, AgentHistoryBoundary)
                and current.epoch == self.boundary.epoch and current.items == self.boundary.items)

    def rebuild(self, request, error, convert_history):
        if self.request_id is not None or not self._valid():
            raise ModelServiceError(error)
        self.request_id = request.request_id
        stop = time.monotonic() + SUMMARY_TIMEOUT_SECONDS
        if self.deadline is not None:
            stop = min(stop, self.deadline)
        self.cutoff = stop
        self._emit("compacting")
        self.showing_progress = True
        preview = self._restore_references(request, convert_history)
        if preview is not None and self._valid():
            self.preview_only = True
            self.rebuilt_request = request.model_copy(update={"messages": preview})
            self._emit("ready", summary={"markdown": self._preview_note()})
            return self.rebuilt_request

        items = self.manager._selected_recovery_items
        rendered = self.manager.build_context_messages(items)
        span = _history_span(request.messages, convert_history(rendered)) if rendered else None
        if span is None:
            self.clear()
            raise ModelServiceError(error)

        def summarize(text, _deadline):
            return self.manager._llm.generate_summary(text, self.model, call_type="history_summary",
                                                      retry_context_error=False)

        def blocks():
            return [{"messages": self.manager.build_context_messages([item])} for item in items]

        text = summarize_with_splits({"messages": rendered}, blocks, summarize,
                                     cancelled=lambda: not self._valid(), deadline=stop)
        if not text or not self._valid():
            self.clear()
            raise ModelServiceError(error)
        self.candidate = text
        start, end = span
        replacement = ModelMessage(semantic_role="user", content_parts=[
            {"type": "text", "text": "Context summary of completed conversation history:\n" + text},
        ])
        self.rebuilt_request = request.model_copy(
            update={"messages": [*request.messages[:start], replacement, *request.messages[end:]]},
        )
        self._emit("ready", summary={"markdown": text})
        return self.rebuilt_request

    def _restore_references(self, request, convert_history):
        history = self.manager.config.execution_history
        if history is None:
            return None
        messages = list(request.messages)
        changed = False
        if any(tool.name == "read_execution_output" for tool in request.tools):
            for index, message in enumerate(messages):
                key = self.native_results.get(message.tool_call_id) if message.semantic_role == "tool" else None
                record = history.get(key) if key else None
                if record is None or not record.ready.is_set() or not record.reference:
                    continue
                content = record.fields.get("OUTPUT")
                if not isinstance(content, str) or message.content_parts != [{"type": "text", "text": content}]:
                    continue
                preview = result_preview(content)
                if preview is not None:
                    messages[index] = message.model_copy(update={"content_parts": [{
                        "type": "text", "text": f"{preview}\n<OUTPUT_REF>{record.reference}</OUTPUT_REF>",
                    }]})
                    changed = True
        for raw_item in self.boundary.executions:
            item = CurrentActionContextItem.model_validate_json(raw_item)
            record = history.get(item.content["execution_key"])
            if record is None or not record.ready.is_set() or not record.reference:
                continue
            preview = result_preview(record.text)
            if preview is None:
                continue
            original = convert_history(self.manager.build_context_messages([item]))
            span = _history_span(messages, original)
            if span is None:
                continue
            content = deepcopy(item.content)
            content.pop("summary", None)
            content.update(preview=preview, output_ref=record.reference)
            compacted = item.model_copy(update={"content": content})
            replacement = convert_history(self.manager.build_context_messages([compacted]))
            start, end = span
            messages[start:end] = replacement
            changed = True
        return messages if changed else None

    def accept(self, message):
        physical = getattr(message, "_agent_input", None)
        if (not (self.candidate or self.preview_only) or physical is None
                or physical.request_id != self.request_id or not self._valid()):
            return False
        if self.preview_only:
            self._emit("accepted", summary={"markdown": self._preview_note()})
            self.showing_progress = self.preview_only = False
            return True
        checkpoint = self._history_checkpoint()
        if not self.manager.adopt_agent_summary(self.boundary, self.candidate, self.request_id):
            return False
        self.manager._agent_triggered = True
        self.manager._agent_summary_current = ()
        self._emit("accepted", summary={"markdown": self.candidate}, **checkpoint)
        self.showing_progress = False
        self.candidate = None
        return True

    def _preview_note(self):
        observer = getattr(self.model, "observer", None)
        if getattr(observer, "lang", "en") == "zh":
            return "已缩短模型输入中的工具结果，可按引用读取原文。"
        return "Tool output was shortened in the model input. Its reference opens the original."

    def _history_checkpoint(self):
        """Propose only an authoritative, completed history prefix for persistence."""
        if not self.manager.config.defer_completed_turn_compaction:
            return {}
        items = self.manager._selected_recovery_items
        turns = [item for item in items if item.type == ContextItemType.CONVERSATION_TURN]
        if not turns or any(type(item.content.get("assistant_message_id")) is not int
                            or item.content["assistant_message_id"] <= 0 for item in turns):
            return {}
        previous = next((item for item in items if item.type == ContextItemType.HISTORY_SUMMARY), None)
        previous_id = previous.content.get("unit_id") if previous is not None else None
        if previous is not None and (type(previous_id) is not int or previous_id <= 0):
            return {}
        return {"persist_status": "not_configured", "trigger": "provider_overflow_recovery",
                "covered_through_message_id": turns[-1].content["assistant_message_id"],
                "previous_summary_unit_id": previous_id}

    def _emit(self, status, **fields):
        self.manager._emit_history_summary_status(status, display_id=f"recovery:{self.request_id}",
                                                  display_scope="run", **fields)

    def clear(self):
        if self.showing_progress:
            self._emit("idle")
        self.showing_progress = False
        self.candidate = None
        self.preview_only = False

    def continuation_prefix(self, message):
        from .continuation import prose

        if (message.finish_reason != "length" or self.manager._agent_continuation_used or self.cancelled()):
            return None
        prefix = prose(message)
        if prefix is not None:
            self.manager._agent_continuation_used = True
        return prefix
