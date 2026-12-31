# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Translate Jiuwen facts to public observations and one explicit run result."""

import json
import logging
import threading
import time
import uuid

from nexent.core.agents.contracts.output import RunResult, StepObservation
from nexent.core.agents.cores.jiuwen.errors import JiuwenExecutionError, protocol_error, public_error
from nexent.core.agents.output.answer import AnswerBoundaryError, PublicTextFilter, normalize_public_answer
from nexent.core.utils.observer import ProcessType

logger = logging.getLogger(__name__)
_RUNNER_STOP_REASONS = {"MaxOuterRounds": "runner_round_limit", "NoProgressAnswerEvaluator": "runner_no_progress"}
_RUNNER_ERROR_REASONS = {
    "completion_timeout": "runner_completion_timeout",
    "no LoopCoordinator": "runner_task_loop_unavailable",
    "task_manager is None": "runner_task_loop_unavailable",
}


def _matches_schema_defaults(provided, executed, schema=None, *, allow_defaults=True):
    """Compare without coercion, allowing only declared LocalFunction defaults.

    Jiuwen's SchemaUtils materializes non-required fields as None when their
    schema has no explicit default. Nested object/array payloads are not
    materialized by its tool-card formatter and must retain exact values.
    This comparison never changes execution inputs or original arguments.
    """
    if type(provided) is not type(executed):
        return False
    schema = schema if isinstance(schema, dict) else {}
    if isinstance(provided, dict):
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        if not isinstance(properties, dict) or not isinstance(required, list):
            return False
        if any(key not in provided for key in required) or not provided.keys() <= executed.keys():
            return False
        for key, value in provided.items():
            if not _matches_schema_defaults(value, executed[key], properties.get(key), allow_defaults=False):
                return False
        for key in executed.keys() - provided.keys():
            declaration = properties.get(key)
            if not allow_defaults or key in required or not isinstance(declaration, dict):
                return False
            if not _matches_schema_defaults(declaration.get("default"), executed[key]):
                return False
        return True
    if isinstance(provided, list):
        return len(provided) == len(executed) and all(
            _matches_schema_defaults(left, right, schema.get("items"), allow_defaults=False)
            for left, right in zip(provided, executed))
    return provided == executed


class JiuwenEventAdapter:
    def __init__(self, observer, agent_name, turn_id=None, *, capacity_provider=None):
        self.observer, self.agent_name = observer, agent_name
        self.turn_id = turn_id or uuid.uuid4().hex
        self.final_answer = None
        self.result = None
        self.last_error = None
        self.resource_error = None
        self.blocks = []
        self.calls = []
        self.local_tool_schemas = {}
        self._call_history = {}
        self.sequence = 0
        self.step_number = 0
        self.model_request_id = None
        self._lock = threading.RLock()
        self.capacity_provider = capacity_provider
        self.artifact_output = False
        self._artifact_attempt_id = None
        self.waiting_for_input = False

    def _capacity(self):
        return self.capacity_provider() if self.capacity_provider is not None else None

    def output(self, kind, content="", **metadata):
        with self._lock:
            if self.result is not None:
                raise RuntimeError("Runtime output after terminal result")
            self.sequence += 1
            diagnostic = {key: metadata.pop(key) for key in ("error_code", "retryable") if key in metadata}
            self.observer.add_message(self.agent_name, kind, content, **diagnostic, runtime_envelope={
                "schema_version": 1, "runtime_mode": "native_agent", "agent_core": "jiuwen",
                "turn_id": self.turn_id, "sequence": self.sequence, **metadata,
            })

    def begin_step(self, request):
        if self.final_answer is not None:
            raise RuntimeError("Model step after Runner terminal")
        self.step_number += 1
        self.model_request_id = getattr(request, "request_id", None)
        self.output(ProcessType.STEP_COUNT, str(self.step_number), step_number=self.step_number)
        self.blocks.append({"id": uuid.uuid4().hex, "text": "", "reasoning": "", "started": time.monotonic(),
                            "filters": {"text": PublicTextFilter(), "reasoning": PublicTextFilter()},
                            "received": set()})
        if self.artifact_output:
            self._artifact_attempt_id = self.blocks[-1]["id"]
            self.output(ProcessType.MODEL_ATTEMPT_CONTROL, phase="begin", attempt_id=self._artifact_attempt_id)

    def _end_artifact_attempt(self, phase):
        if self._artifact_attempt_id is not None:
            self.output(ProcessType.MODEL_ATTEMPT_CONTROL, phase=phase, attempt_id=self._artifact_attempt_id)
            self._artifact_attempt_id = None

    def _model_text(self, block, key, text, kind):
        block["received"].add(key)
        visible = text if self.artifact_output and key == "text" else block["filters"][key].push(text)
        block[key] += visible
        if visible:
            attempt = {"attempt_id": self._artifact_attempt_id} if self._artifact_attempt_id is not None else {}
            self.output(kind, visible, block_id=block["id"], phase="partial", **attempt)

    def model_event(self, event):
        if event.type == "error":
            self.record_error(event.error)
            return
        block = self.blocks[-1]
        if event.type in {"text_delta", "reasoning_delta"}:
            reasoning = event.type == "reasoning_delta"
            self._model_text(block, "reasoning" if reasoning else "text", event.delta,
                             ProcessType.MODEL_OUTPUT_DEEP_THINKING if reasoning else ProcessType.MODEL_OUTPUT)
        elif event.type == "message_completed":
            message = event.message
            self.resource_error = None
            for key, parts, kind in (("reasoning", message.reasoning_parts, ProcessType.MODEL_OUTPUT_DEEP_THINKING),
                                     ("text", message.content_parts, ProcessType.MODEL_OUTPUT)):
                text = "".join(part.get("text", "") for part in parts if part.get("type") == "text")
                if key not in block["received"] and text:
                    self._model_text(block, key, text, kind)
            block["observed"] = True
            self.calls = list(message.tool_calls)
            self._call_history.clear()
            for index, call in enumerate(message.tool_calls):
                self._call_history[call.provider_call_id] = {
                    "source_protocol": "model_native_fc", "call_group_id": block["id"],
                    "call_index": index, "call_count": len(message.tool_calls),
                    "raw_arguments": call.raw_arguments,
                }
            observation = StepObservation(turn_id=self.turn_id, block_id=block["id"],
                step_number=self.step_number, duration=max(0, time.monotonic() - block["started"]),
                usage=message.usage, finish_reason=message.finish_reason, context_capacity=self._capacity())
            self.output(ProcessType.STEP_OBSERVATION, observation.model_dump_json(),
                        block_id=block["id"], phase="intermediate",
                        **observation.model_dump(exclude={"turn_id", "block_id"}))

    def record_error(self, error):
        self.last_error = error
        self._end_artifact_attempt("rollback")
        if self.blocks and not self.blocks[-1].get("observed"):
            block = self.blocks[-1]
            block["observed"] = True
            observation = StepObservation(turn_id=self.turn_id, block_id=block["id"],
                step_number=self.step_number, duration=max(0, time.monotonic() - block["started"]),
                step_error=public_error(error, getattr(self.observer, "lang", "en")),
                context_capacity=self._capacity())
            self.output(ProcessType.STEP_OBSERVATION, observation.model_dump_json(), block_id=block["id"],
                        phase="partial", **observation.model_dump(exclude={"turn_id", "block_id"}))

    def recovery(self, details):
        """Keep the rejected observation, but do not poison a later successful result."""
        self.output(ProcessType.OTHER, json.dumps({"type": "logical_recovery", **details}),
                    phase="intermediate")
        self.last_error = None

    def tool_call(self, name, arguments, call_id, *, parent_call_id=None, provider_call_id=None):
        provider_id = provider_call_id
        metadata = {}
        with self._lock:
            matches = []
            if provider_id is not None:
                matches = [index for index, call in enumerate(self.calls)
                           if call.name == name and call.provider_call_id == provider_id]
            elif parent_call_id is None:
                matches = [index for index, call in enumerate(self.calls)
                           if call.name == name and call.parsed_arguments == arguments]
                if not matches and name in self.local_tool_schemas:
                    matches = [index for index, call in enumerate(self.calls) if call.name == name
                               and _matches_schema_defaults(call.parsed_arguments, arguments,
                                                            self.local_tool_schemas[name])]
            if len(matches) == 1:
                provider_id = self.calls.pop(matches[0]).provider_call_id
                metadata = self._call_history.pop(provider_id, {})
            self.output(ProcessType.TOOL, "", local_call_id=call_id, provider_call_id=provider_id,
                        tool_call_id=call_id, tool_name=name, tool_arguments=arguments,
                        parent_call_id=parent_call_id,
                        **{"raw_arguments": json.dumps(arguments, ensure_ascii=False), **metadata})
        return provider_id

    def tool_result(self, call_id, provider_id, result, is_error=False, error=None, *, parent_call_id=None):
        self.output(ProcessType.TOOL_RESULT, str(result), local_call_id=call_id,
                    tool_call_id=call_id, provider_call_id=provider_id, parent_call_id=parent_call_id,
                    result=str(result), is_error=is_error,
                    **({"error_code": error.category, "retryable": error.retryable} if error else {}))

    def emit(self, chunk):
        kind, payload = getattr(chunk, "type", None), getattr(chunk, "payload", None)
        if isinstance(chunk, dict):
            kind, payload = chunk.get("type", kind), chunk.get("payload", payload)
        if kind == "answer":
            if self.final_answer is not None:
                self.last_error = self.error("JIUWEN_DUPLICATE_TERMINAL")
                raise RuntimeError("Jiuwen emitted multiple terminal answers")
            if not isinstance(payload, dict):
                raise JiuwenExecutionError("runner_invalid_answer")
            if payload.get("result_type") == "error":
                stop_reason = payload.get("stop_reason")
                reason = _RUNNER_STOP_REASONS.get(stop_reason) if isinstance(stop_reason, str) else None
                error = payload.get("error")
                if reason is None and isinstance(error, str):
                    reason = _RUNNER_ERROR_REASONS.get(error)
                if reason is None and payload.get("output") == "Max iterations reached without completion":
                    reason = "runner_round_limit"
                raise JiuwenExecutionError(reason or "runner_error_result")
            output = payload.get("output")
            if not isinstance(output, str):
                raise JiuwenExecutionError("runner_invalid_answer")
            if not output.strip():
                raise JiuwenExecutionError("runner_empty_answer")
            try:
                self.final_answer = output if self.artifact_output else normalize_public_answer(output)
            except AnswerBoundaryError:
                self.last_error = self.error("JIUWEN_FINAL_OUTPUT_INVALID")
                raise
        elif kind == "context.usage" and isinstance(payload, dict):
            self.observer.add_message(self.agent_name, ProcessType.TOKEN_COUNT, json.dumps(payload))
        # ModelService owns ordered content/reasoning; native llm_output would duplicate it.

    def error(self, category, *, reason=None):
        return protocol_error(category, request_id=self.turn_id, lang=getattr(self.observer, "lang", "en"), reason=reason)

    def answer_preview(self, text, step_id):
        self.output(ProcessType.FINAL_ANSWER, text, step_id=step_id, answer_phase="delta", answer_preview=True)

    def finish(self, status="completed", error=None, *, previewed=False):
        if self.result is not None:
            return self.result
        error = error or self.last_error
        if status == "completed" and self.final_answer is None and error is None and not self.waiting_for_input:
            error = self.error("JIUWEN_TERMINAL_MISSING")
        if error is not None and status == "completed":
            status = "failed"
        if status == "failed" and error is None:
            error = self.resource_error
            if error is None:
                error = self.error("JIUWEN_EXECUTION_FAILED", reason="execution_result_missing")
                logger.error(
                    "event=jiuwen_run_failed phase=finalization category=%s reason=%s request_id=%s "
                    "turn_id=%s last_sequence=%s step=%s",
                    error.category, error.diagnostic_code, error.request_id, self.turn_id, self.sequence, self.step_number,
                )
        if error is not None:
            error = public_error(error, getattr(self.observer, "lang", "en"))
        final_ids = []
        if status == "completed" and not self.waiting_for_input and not previewed:
            matching = next((b for b in reversed(self.blocks) if b["text"].strip() == self.final_answer), None)
            if matching is None:
                matching = {"id": uuid.uuid4().hex, "text": self.final_answer}
                self.blocks.append(matching)
                self.output(ProcessType.MODEL_OUTPUT, self.final_answer, block_id=matching["id"], phase="partial")
            final_ids = [matching["id"]]
        result = RunResult(turn_id=self.turn_id, status=status,
            end_reason=("awaiting_input" if self.waiting_for_input else "runner_answer" if status == "completed"
                        else "cancelled" if status == "stopped"
                        else error.category if error else "JIUWEN_EXECUTION_FAILED"),
            final_content=(self.final_answer or "") if status == "completed" and not self.waiting_for_input else "",
            final_block_ids=final_ids,
            error=error if status != "completed" else None)
        self._end_artifact_attempt("commit" if status == "completed" else "rollback")
        if status == "completed" and not self.waiting_for_input and not previewed:
            self.observer.add_message(self.agent_name, ProcessType.FINAL_ANSWER, self.final_answer)
        self.output(ProcessType.RUN_TERMINAL, result.model_dump_json(), **result.model_dump(exclude={"turn_id"}))
        self.result = result
        return result
