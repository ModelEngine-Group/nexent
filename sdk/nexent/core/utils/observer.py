# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
import re
import threading
import uuid
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from enum import Enum
from typing import Any

from nexent.core.agents.contracts.identity import root_clarification_allowed
from nexent.core.agents.output.answer import EXECUTION_RECORD_TAGS, PublicTextFilter


_NL2A_WRAPPER_PATTERN = re.compile(r"<nl2a>\s*(.*?)\s*</nl2a>", re.DOTALL)
_NL2A_STATE_PATTERN = re.compile(
    r"<nl2a_state>\s*(.*?)\s*</nl2a_state>",
    re.DOTALL,
)
# Terminal/Jupyter tracebacks contain ANSI SGR and other control sequences for
# console colouring. They have no meaning in JSON/SSE clients and otherwise
# surface as visible ``[31m`` garbage in the web UI.
_ANSI_ESCAPE_PATTERN = re.compile(
    r"(?:\x1b\[[0-?]*[ -/]*[@-~]"
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x1b[@-_]"
    r"|\x9b[0-?]*[ -/]*[@-~])"
)
_NL2AGENT_DRAFT_SYNC_FIELDS = frozenset(
    {
        "name",
        "display_name",
        "description",
        "enable_protocol_repair_retry",
        "prompt",
        "greeting_message",
        "example_questions",
    }
)


class ProcessType(Enum):
    MODEL_OUTPUT_THINKING = "model_output_thinking"  # model streaming output, thinking content
    MODEL_OUTPUT_DEEP_THINKING = "model_output_deep_thinking"  # model streaming output, deep thinking content
    MODEL_OUTPUT_CODE = "model_output_code"  # model streaming output, code content
    MODEL_ATTEMPT_CONTROL = "model_attempt_control"  # hidden begin/rollback/commit boundary

    MODEL_OUTPUT = "model_output"  # Ordered normal body from a native runtime
    TOOL_RESULT = "tool_result"  # Exact resource observation, including errors
    STEP_OBSERVATION = "step_observation"  # Public model-step metrics
    RUN_TERMINAL = "run_terminal"  # Explicit public Agent result

    STEP_COUNT = "step_count"  # current step of agent
    PARSE = "parse"  # code parsing result
    EXECUTION_RESULT = "execution_result"  # internal canonical execution record
    SANDBOX_EXECUTION = "sandbox_execution"
    EXECUTION_LOGS = "execution_logs"  # code execution result
    AGENT_NEW_RUN = "agent_new_run"  # Agent basic information
    AGENT_FINISH = "agent_finish"  # sub-agent end of run mark, mainly used for front-end display
    HUMAN_INTERACTION = "human_interaction"  # terminal question form in an ordinary assistant message
    FINAL_ANSWER = "final_answer"  # final summary
    ERROR = "error"  # error field
    WARNING = "warning"  # recoverable issue; execution can continue
    OTHER = "other"  # temporary other fields
    TOKEN_COUNT = "token_count"  # record the number of tokens used in each step
    HISTORY_SUMMARY = "history_summary"  # newly-created context compression checkpoint

    AIDP_TRACE_GRAPH = "aidp_trace_graph"
    SEARCH_CONTENT = "search_content"  # search content in tool
    PICTURE_WEB = "picture_web"  # record the image after联网搜索

    CARD = "card"  # content that needs to be rendered by the front end using cards
    TOOL = "tool"  # tool name
    NL2A = "nl2a"  # structured NL2Agent runtime output
    NL2A_STATE = "nl2a_state"  # trusted NL2Agent workflow state update
    SKILL_ARTIFACT = "skill_artifact"  # structured file output from a skill script
    FILE_ARTIFACT = "file_artifact"  # files already uploaded from the run workspace
    MEMORY_SEARCH = "memory_search"  # memory search status
    MAX_STEPS_REACHED = "max_steps_reached"  # agent reached maximum steps limit
    VERIFICATION = "verification"  # layered ReAct self-verification status
    PLAN = "plan"  # structured plan JSON for planning feature
    PLAN_STEP_UPDATE = "plan_step_update"  # single plan step status update
    AUTOMATION_PROPOSAL = "automation_proposal"  # scheduled-task proposal card payload

    SUBAGENT_START = "subagent_start"  # sub-agent invocation boundary, opens a nested group on the frontend
    SUBAGENT_END = "subagent_end"  # sub-agent invocation boundary, closes the nested group


# message transformer base class
class MessageTransformer:
    def transform(self, **kwargs: Any) -> str:
        """convert the content to a specific format"""
        raise NotImplementedError("subclasses must implement the transform method")


# specific implementation class of message transformer
class DefaultTransformer(MessageTransformer):
    def transform(self, **kwargs: Any) -> str:
        """return any message, no processing"""
        content = kwargs.get("content", "")
        return content


class StepCountTransformer(MessageTransformer):
    # step template
    TEMPLATES = {"zh": "\n**步骤 {0}** \n", "en": "\n**Step {0}** \n"}

    def transform(self, **kwargs: Any) -> str:
        """convert the message of step count"""
        content = kwargs.get("content", "")
        lang = kwargs.get("lang", "en")

        template = self.TEMPLATES.get(lang, self.TEMPLATES["en"])
        return template.format(content)


class ParseTransformer(MessageTransformer):
    def transform(self, **kwargs: Any) -> str:
        """convert the message of parse result"""
        return kwargs.get("content", "")


class ExecutionLogsTransformer(MessageTransformer):
    def transform(self, **kwargs: Any) -> str:
        """convert the message of execution log"""
        return kwargs.get("content", "")


class FinalAnswerTransformer(MessageTransformer):
    def transform(self, **kwargs: Any) -> str:
        """convert the message of final answer"""
        content = kwargs.get("content", "")

        return f"{content}"


class TokenCountTransformer(MessageTransformer):
    def transform(self, **kwargs: Any) -> str:
        """Pass through token stats JSON content unchanged for frontend consumption."""
        return kwargs.get("content", "")


class MessageObserver:
    # Retained for callers that inspect the legacy buffer limit.
    MAX_TOKEN_BUFFER_SIZE = 10
    MAX_PROTOCOL_LOOKAHEAD_CHARS = 32

    @property
    def turn_complete(self) -> bool:
        """Whether a trusted interaction boundary gracefully ends this turn."""
        return False

    def __init__(self, lang="zh", enable_nl2a_wrapper=False):
        # Unified output queue consumed by the agent streaming bridge.
        self.message_query = []
        self._message_query_lock = threading.Lock()
        self._citation_indexes: dict[str, int] = {}

        # Control output language
        self.lang = lang
        self.enable_nl2a_wrapper = enable_nl2a_wrapper
        self._nl2a_state_events: set[str] = set()
        self._nl2a_state_lock = threading.Lock()

        # Thread-local state for stream parsing. Must be created before
        # ``_init_message_transformers()`` because that call triggers setters
        # on ``current_mode`` and ``token_buffer``.
        self._stream_state = threading.local()

        # initialize message transformer
        self._init_message_transformers()

        # Code block marker mode
        self.code_pattern = re.compile(r"(代码|Code)([：:])\s*```")

        # Think tag state management for real-time processing.
        self.think_start_pattern = re.compile(r"<think>")
        self.think_end_pattern = re.compile(r"</think>")

        # Sub-agent nesting depth. 0 = main agent, +1 per entered sub-agent.
        # Context-local storage prevents concurrently executing tools from
        # affecting each other's frontend nesting hierarchy.
        self._current_depth: ContextVar[int] = ContextVar("current_depth", default=0)
        self._tool_call_id: ContextVar[str | None] = ContextVar(
            "tool_call_id", default=None
        )
        # Stack of currently-open sub-agent invocations. Each tuple records
        # ``(invocation_id, agent_id, agent_name)`` so every emitted ``Message``
        # can auto-attribute itself to the active sub-agent — including the
        # parallel case where two siblings are open at the same depth and a
        # stack-top heuristic would otherwise mis-route their events.
        # ``default=()`` is an immutable empty tuple; ``set`` always replaces
        # it with a fresh tuple so we never share mutable state across threads.
        self._subagent_stack: ContextVar[tuple] = ContextVar(
            "subagent_stack", default=()
        )
        self._current_invocation_id: ContextVar[str | None] = ContextVar(
            "current_invocation_id", default=None
        )
        self._model_attempt_id: ContextVar[str | None] = ContextVar(
            "model_attempt_id", default=None
        )
        self._step_outputs: dict[str | None, dict[str, Any]] = {}

    def reserve_citations(self, tool_sign: str, count: int) -> int:
        """Reserve unique citation indexes across tools sharing this run observer."""
        with self._message_query_lock:
            start = self._citation_indexes.get(tool_sign, 1)
            self._citation_indexes[tool_sign] = start + count
            return start

    def _step_output(self) -> dict[str, Any]:
        active = self._active_subagent()
        key = active[0] if active else None
        return self._step_outputs.setdefault(key, {})

    def mark_direct_final_answer(self) -> None:
        """Identify an untagged body as final after runtime classification."""
        self._step_output()["reclassify_step"] = True

    def mark_answer_fallback(self) -> None:
        """Keep an empty-answer placeholder outside measured answer output."""
        self._step_output()["answer_fallback"] = True

    def complete_final_answer(self, agent_name: str, answer: str) -> None:
        """Finalize the existing answer slot without appending its body twice."""
        state = self._step_output()
        streamed = "".join(state.get("answer", []))
        if state.get("reclassify_step"):
            streamed = "".join(state.get("body", []))
        state["accepted_answer"] = answer
        self._emit(
            ProcessType.FINAL_ANSWER,
            "" if streamed and streamed.strip() == answer.strip() else answer,
            agent_name=agent_name,
            metadata={
                "answer_phase": "complete",
                "reclassify_step": state.get("reclassify_step", False),
                # Authoritative answer carried alongside the phase marker so
                # consumers (evaluation, exports) never have to guess whether
                # the content field holds the answer or an empty trailer.
                "accepted_answer": answer,
            },
        )

    def add_answer_preview(self, content: str, *, step_id: str) -> None:
        """Append a sub-agent answer preview, resetting its slot on replacement."""
        state = self._step_output()
        if state.get("step_id") != step_id:
            state["answer"] = []
            state["step_id"] = step_id
        state.setdefault("answer", []).append(content)
        self._emit(ProcessType.FINAL_ANSWER, content, metadata={"answer_phase": "delta", "answer_preview": True})

    @property
    def token_buffer(self) -> deque:
        if not hasattr(self._stream_state, "token_buffer"):
            self._stream_state.token_buffer = deque()
        return self._stream_state.token_buffer

    @token_buffer.setter
    def token_buffer(self, value: deque) -> None:
        self._stream_state.token_buffer = value

    @property
    def think_buffer(self) -> deque:
        if not hasattr(self._stream_state, "think_buffer"):
            self._stream_state.think_buffer = deque()
        return self._stream_state.think_buffer

    @think_buffer.setter
    def think_buffer(self, value: deque) -> None:
        self._stream_state.think_buffer = value

    @property
    def current_mode(self) -> ProcessType:
        return getattr(
            self._stream_state,
            "current_mode",
            ProcessType.MODEL_OUTPUT_THINKING,
        )

    @current_mode.setter
    def current_mode(self, value: ProcessType) -> None:
        self._stream_state.current_mode = value

    @property
    def in_think_mode(self) -> bool:
        return getattr(self._stream_state, "in_think_mode", False)

    @in_think_mode.setter
    def in_think_mode(self, value: bool) -> None:
        self._stream_state.in_think_mode = value

    @property
    def legacy_code_fence_pending(self) -> bool:
        return getattr(self._stream_state, "legacy_code_fence_pending", False)

    @legacy_code_fence_pending.setter
    def legacy_code_fence_pending(self, value: bool) -> None:
        self._stream_state.legacy_code_fence_pending = value

    def _init_message_transformers(self):
        """initialize the mapping of message type to transformer"""
        default_transformer = DefaultTransformer()

        self.transformers = {
            ProcessType.AGENT_NEW_RUN: default_transformer,
            ProcessType.STEP_COUNT: StepCountTransformer(),
            ProcessType.PARSE: ParseTransformer(),
            ProcessType.EXECUTION_LOGS: ExecutionLogsTransformer(),
            ProcessType.FINAL_ANSWER: FinalAnswerTransformer(),
            ProcessType.ERROR: default_transformer,
            ProcessType.WARNING: default_transformer,
            ProcessType.OTHER: default_transformer,
            ProcessType.AIDP_TRACE_GRAPH: default_transformer,
            ProcessType.SEARCH_CONTENT: default_transformer,
            ProcessType.TOKEN_COUNT: TokenCountTransformer(),
            ProcessType.HISTORY_SUMMARY: default_transformer,
            ProcessType.PICTURE_WEB: default_transformer,
            ProcessType.AGENT_FINISH: default_transformer,
            ProcessType.CARD: default_transformer,
            ProcessType.HUMAN_INTERACTION: default_transformer,
            ProcessType.TOOL: default_transformer,
            ProcessType.NL2A: default_transformer,
            ProcessType.NL2A_STATE: default_transformer,
            ProcessType.SKILL_ARTIFACT: default_transformer,
            ProcessType.FILE_ARTIFACT: default_transformer,
            ProcessType.MEMORY_SEARCH: default_transformer,
            ProcessType.VERIFICATION: default_transformer,
            ProcessType.MAX_STEPS_REACHED: default_transformer,
            ProcessType.PLAN: default_transformer,
            ProcessType.PLAN_STEP_UPDATE: default_transformer,
            ProcessType.AUTOMATION_PROPOSAL: default_transformer,
            ProcessType.MODEL_ATTEMPT_CONTROL: default_transformer,
        }

    def _active_subagent(self) -> tuple | None:
        """Return ``(invocation_id, agent_id, agent_name)`` for the current
        sub-agent scope, or ``None`` when running at the parent level."""
        stack = self._subagent_stack.get()
        return stack[-1] if stack else None

    def _append_message(self, message: str) -> None:
        with self._message_query_lock:
            self.message_query.append(message)

    def _emit(
        self,
        process_type: ProcessType,
        content: Any,
        *,
        tool_name: str | None = None,
        tool_arguments: Any = None,
        tool_call_id: str | None = None,
        agent_id: str | None = None,
        agent_name: str | None = None,
        depth: int | None = None,
        invocation_id: str | None = None,
        explicit_agent_id: bool = False,
        explicit_invocation_id: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Append a ``Message`` with the current sub-agent context auto-stamped.

        ``explicit_*`` flags let callers override the auto-stamped values
        without losing the active scope; ``add_message`` uses them so an
        explicit ``agent_id`` from the tool still wins.
        """
        active = self._active_subagent()
        if process_type == ProcessType.HUMAN_INTERACTION and (
            not root_clarification_allowed() or active is not None
        ):
            # Legacy Core paths can return missing inputs as child-task text,
            # but must not publish a child form to the user-facing channel.
            return
        if active is not None:
            active_invocation, active_agent_id, _active_agent_name = active
        else:
            active_invocation = None
            active_agent_id = None
        resolved_invocation = (
            invocation_id if explicit_invocation_id else (invocation_id or active_invocation)
        )
        resolved_agent_id = (
            agent_id if explicit_agent_id else (agent_id or active_agent_id)
        )
        resolved_depth = depth if depth is not None else self._current_depth.get()
        if process_type in {ProcessType.MODEL_OUTPUT_THINKING, ProcessType.MODEL_OUTPUT_CODE}:
            state = self._step_output()
            state.setdefault("body", []).append(str(content))
        metadata = dict(metadata or {})
        step_id = self._step_output().get("step_id")
        if step_id:
            metadata.setdefault("step_id", step_id)
        if process_type in {ProcessType.FINAL_ANSWER, ProcessType.MODEL_OUTPUT}:
            from nexent.monitor.agent_fact import record_agent_answer

            state = self._step_output()
            if not state.get("answer_fallback"):
                answer = (
                    state.get("accepted_answer", content) if metadata.get("answer_phase") == "complete" else content
                )
                record_agent_answer(answer, agent_id=resolved_agent_id, invocation_id=resolved_invocation)
        self._append_message(
            Message(
                process_type,
                content,
                tool_name=tool_name,
                tool_arguments=tool_arguments,
                agent_id=resolved_agent_id,
                agent_name=agent_name,
                depth=resolved_depth,
                tool_call_id=tool_call_id,
                invocation_id=resolved_invocation,
                attempt_id=(
                    self._model_attempt_id.get()
                    if process_type in {
                        ProcessType.MODEL_OUTPUT_THINKING,
                        ProcessType.MODEL_OUTPUT_DEEP_THINKING,
                        ProcessType.MODEL_OUTPUT_CODE,
                        ProcessType.FINAL_ANSWER,
                    }
                    else None
                ),
                metadata=metadata,
            ).to_json()
        )

    def _reset_model_stream_state(self) -> None:
        self.token_buffer.clear()
        self.think_buffer.clear()
        self._stream_state.public_model_filters = {}
        self.current_mode = ProcessType.MODEL_OUTPUT_THINKING
        self.in_think_mode = False
        self.legacy_code_fence_pending = False
        self._stream_state.in_final_answer = False
        self._step_output().pop("answer", None)
        self._step_output().pop("body", None)
        self._step_output().pop("accepted_answer", None)
        self._step_output().pop("reclassify_step", None)

    def begin_model_attempt(self, attempt_id: str, attempt: int) -> None:
        self._reset_model_stream_state()
        self._model_attempt_id.set(attempt_id)
        self._emit(
            ProcessType.MODEL_ATTEMPT_CONTROL,
            "",
            metadata={"phase": "begin", "attempt_id": attempt_id, "attempt": attempt},
        )

    def rollback_model_attempt(self, attempt_id: str, attempt: int) -> None:
        self._reset_model_stream_state()
        self._emit(
            ProcessType.MODEL_ATTEMPT_CONTROL,
            "",
            metadata={"phase": "rollback", "attempt_id": attempt_id, "attempt": attempt},
        )
        self._model_attempt_id.set(None)

    def commit_model_attempt(self, attempt_id: str, attempt: int) -> None:
        self._emit(
            ProcessType.MODEL_ATTEMPT_CONTROL,
            "",
            metadata={"phase": "commit", "attempt_id": attempt_id, "attempt": attempt},
        )
        self._model_attempt_id.set(None)

    def _filter_model_text(self, channel, text):
        filters = getattr(self._stream_state, "public_model_filters", None)
        if filters is None:
            filters = self._stream_state.public_model_filters = {}
        if channel not in filters:
            filters[channel] = PublicTextFilter(preserve_final=True, hidden_tags=EXECUTION_RECORD_TAGS)
        return filters[channel].push(str(text))

    def add_model_new_token(self, new_token):
        """Remove internal records before the token can enter any public event."""
        if new_token:
            self._add_public_model_token(self._filter_model_text("body", new_token))

    def _add_public_model_token(self, new_token):
        """Stream visible text while retaining incomplete output protocol tags."""
        if not new_token:
            return
        pending = "".join(self.think_buffer) + str(new_token)
        self.think_buffer.clear()
        while pending:
            think_marker = "</think>" if self.in_think_mode else "<think>"
            markers = ("<final_answer>", "</final_answer>")
            if not getattr(self._stream_state, "in_final_answer", False):
                markers += (think_marker,)
            lower = pending.lower()
            found = [(lower.find(marker), marker) for marker in markers if lower.find(marker) >= 0]
            marker_index, marker = min(found) if found else (-1, "")
            if marker_index >= 0:
                before, pending = pending[:marker_index], pending[marker_index + len(marker):]
                if before:
                    if getattr(self._stream_state, "in_final_answer", False):
                        self._emit_answer_delta(before)
                    elif self.in_think_mode:
                        self._emit(ProcessType.MODEL_OUTPUT_DEEP_THINKING, before)
                    else:
                        self._process_normal_content(before)
                if marker == "<final_answer>":
                    if self.token_buffer:
                        self._emit(self.current_mode, "".join(self.token_buffer))
                        self.token_buffer.clear()
                    self._stream_state.in_final_answer = True
                elif marker != "</final_answer>":
                    self.in_think_mode = not self.in_think_mode
                continue

            suffix_length = max(self._marker_suffix_length(lower, item) for item in markers)
            safe_text = pending[:-suffix_length] if suffix_length else pending
            if safe_text:
                if getattr(self._stream_state, "in_final_answer", False):
                    self._emit_answer_delta(safe_text)
                elif self.in_think_mode:
                    self._emit(ProcessType.MODEL_OUTPUT_DEEP_THINKING, safe_text)
                else:
                    self._process_normal_content(safe_text)
            if suffix_length:
                self.think_buffer.append(pending[-suffix_length:])
            break

    def _emit_answer_delta(self, content: str) -> None:
        """Publish answer fragments in the same invocation and model attempt."""
        state = self._step_output()
        state.setdefault("answer", []).append(content)
        self._emit(ProcessType.FINAL_ANSWER, content, metadata={"answer_phase": "delta"})

    @staticmethod
    def _marker_suffix_length(content: str, marker: str) -> int:
        """Length of the suffix that may complete a split protocol marker."""
        for length in range(min(len(content), len(marker) - 1), 0, -1):
            if content.endswith(marker[:length]):
                return length
        return 0

    @staticmethod
    def _legacy_code_suffix_length(content: str) -> int:
        candidate = re.search(r"(?:代码|Code)[：:]\s*`{0,2}$", content)
        if candidate:
            return len(content) - candidate.start()
        for marker in ("代码", "Code"):
            for length in range(min(len(content), len(marker)), 0, -1):
                if content.endswith(marker[:length]):
                    return length
        return 0

    def _process_normal_content(self, content):
        """Classify legacy code fences without delaying unrelated model content."""
        if not content:
            return
        pending = "".join(self.token_buffer) + content
        self.token_buffer.clear()
        if self.current_mode == ProcessType.MODEL_OUTPUT_CODE:
            self._emit(ProcessType.MODEL_OUTPUT_CODE, pending)
            return

        if self.legacy_code_fence_pending:
            fence = re.match(r"\s*```", pending)
            if fence:
                self.legacy_code_fence_pending = False
                self.current_mode = ProcessType.MODEL_OUTPUT_CODE
                self._emit(ProcessType.MODEL_OUTPUT_CODE, pending)
                return
            whitespace = re.match(r"\s*", pending).end()
            if whitespace == len(pending):
                self._emit(ProcessType.MODEL_OUTPUT_THINKING, pending)
                return
            if pending[whitespace:] in ("`", "``"):
                if whitespace:
                    self._emit(ProcessType.MODEL_OUTPUT_THINKING, pending[:whitespace])
                self.token_buffer.append(pending[whitespace:])
                return
            self.legacy_code_fence_pending = False

        match = self.code_pattern.search(pending)
        if match:
            if match.start():
                self._emit(ProcessType.MODEL_OUTPUT_THINKING, pending[:match.start()])
            self.current_mode = ProcessType.MODEL_OUTPUT_CODE
            self._emit(ProcessType.MODEL_OUTPUT_CODE, pending[match.start():])
            return

        suffix_length = self._legacy_code_suffix_length(pending)
        if suffix_length > self.MAX_PROTOCOL_LOOKAHEAD_CHARS:
            safe_text = pending
            self.legacy_code_fence_pending = True
            suffix_length = 0
        else:
            safe_text = pending[:-suffix_length] if suffix_length else pending
        if safe_text:
            self._emit(ProcessType.MODEL_OUTPUT_THINKING, safe_text)
        if suffix_length:
            self.token_buffer.append(pending[-suffix_length:])

    def flush_remaining_tokens(self):
        """
        send the remaining tokens in the double-ended queue
        """
        filters = getattr(self._stream_state, "public_model_filters", {})
        if "reasoning" in filters:
            tail = filters["reasoning"].flush_visible_tail()
            if tail:
                self._emit(ProcessType.MODEL_OUTPUT_DEEP_THINKING, tail)
        if "body" in filters:
            self._add_public_model_token(filters["body"].flush_visible_tail())

        # Process the incomplete think marker as literal content at EOF.
        if self.think_buffer:
            think_buffer_text = ''.join(self.think_buffer)
            if getattr(self._stream_state, "in_final_answer", False):
                self._emit_answer_delta(think_buffer_text)
            elif self.in_think_mode:
                self._emit(ProcessType.MODEL_OUTPUT_DEEP_THINKING, think_buffer_text)
            else:
                self._process_normal_content(think_buffer_text)
            self.think_buffer.clear()

        # Process remaining normal buffer content
        if self.token_buffer:
            buffer_text = ''.join(self.token_buffer)
            self._emit(self.current_mode, buffer_text)
            self.token_buffer.clear()
        self.legacy_code_fence_pending = False

    @staticmethod
    def _extract_nl2a_wrapper(content):
        """Extract one valid NL2Agent JSON wrapper from tool execution logs."""
        if not isinstance(content, str):
            return None, content

        match = _NL2A_WRAPPER_PATTERN.search(content)
        if match is None:
            return None, content

        visible_content = (
            content[:match.start()] + content[match.end():]
        ).strip()
        try:
            payload = json.loads(match.group(1))
        except (json.JSONDecodeError, TypeError):
            return None, visible_content

        if not isinstance(payload, dict):
            return None, visible_content
        return json.dumps(payload, ensure_ascii=False), visible_content

    @staticmethod
    def _extract_nl2a_state(content):
        """Extract one strict state event and always remove its private marker."""
        if not isinstance(content, str):
            return None, content

        match = _NL2A_STATE_PATTERN.search(content)
        if match is None:
            return None, content

        visible_content = (content[:match.start()] + content[match.end():]).strip()
        try:
            payload = json.loads(match.group(1))
        except (json.JSONDecodeError, TypeError):
            return None, visible_content

        if not isinstance(payload, dict):
            return None, visible_content
        agent_id = payload.get("agent_id")
        if (
            not isinstance(agent_id, int)
            or isinstance(agent_id, bool)
            or agent_id <= 0
        ):
            return None, visible_content
        event = payload.get("event")
        if event in {"agent_draft_created", "agent_generation_completed"}:
            valid = set(payload) == {"event", "agent_id"}
        elif event == "agent_draft_fields_saved":
            updated_fields = payload.get("updated_fields")
            valid = (
                set(payload) == {"event", "agent_id", "updated_fields"}
                and isinstance(updated_fields, list)
                and bool(updated_fields)
                and all(
                    isinstance(field_name, str)
                    and field_name in _NL2AGENT_DRAFT_SYNC_FIELDS
                    for field_name in updated_fields
                )
                and len(updated_fields) == len(set(updated_fields))
            )
        elif event == "prompt_generation_failed":
            failed_fields = payload.get("failed_fields")
            valid = (
                set(payload) == {"event", "agent_id", "failed_fields"}
                and isinstance(failed_fields, list)
                and bool(failed_fields)
                and all(
                    isinstance(field_name, str)
                    and field_name
                    in {
                        "prompt",
                        "greeting_message",
                        "example_questions",
                    }
                    for field_name in failed_fields
                )
                and len(failed_fields) == len(set(failed_fields))
            )
        else:
            valid = False
        if not valid:
            return None, visible_content
        return json.dumps(payload, ensure_ascii=False), visible_content

    def add_message(self, agent_name, process_type, content, **kwargs):
        """Add a typed message to the queue."""
        if process_type == ProcessType.STEP_COUNT:
            state = self._step_output()
            state.clear()
            state["step_id"] = uuid.uuid4().hex
            self._reset_model_stream_state()
        transformer = self.transformers.get(
            process_type, self.transformers[ProcessType.OTHER])
        formatted_content = transformer.transform(
            content=content, lang=self.lang, agent_name=agent_name, **kwargs)
        if isinstance(formatted_content, str):
            formatted_content = _ANSI_ESCAPE_PATTERN.sub("", formatted_content)
        nl2a_content = None
        nl2a_state_content = None

        if (
            self.enable_nl2a_wrapper
            and process_type == ProcessType.EXECUTION_LOGS
        ):
            nl2a_state_content, formatted_content = self._extract_nl2a_state(
                formatted_content
            )
            nl2a_content, formatted_content = self._extract_nl2a_wrapper(
                formatted_content
            )

        tool_name = kwargs.get("tool_name")
        tool_arguments = kwargs.get("tool_arguments")
        tool_call_id = kwargs.get("tool_call_id") or self._tool_call_id.get()
        explicit_agent_id = "agent_id" in kwargs
        active = self._active_subagent()
        active_invocation_id = active[0] if active is not None else None

        if nl2a_state_content is not None:
            state_key = nl2a_state_content
            state_event = json.loads(nl2a_state_content).get("event")
            should_emit_state = state_event == "agent_draft_fields_saved"
            if not should_emit_state:
                with self._nl2a_state_lock:
                    should_emit_state = state_key not in self._nl2a_state_events
                    if should_emit_state:
                        self._nl2a_state_events.add(state_key)
            if should_emit_state:
                self._append_message(
                    Message(
                        ProcessType.NL2A_STATE,
                        nl2a_state_content,
                        agent_id=active[1] if active is not None else None,
                        agent_name=agent_name,
                        depth=self._current_depth.get(),
                        invocation_id=active_invocation_id,
                    ).to_json()
                )

        # NL2A side-channel units are emitted alongside execution logs. Preserve
        # the active invocation identity so parallel sub-agent output remains
        # attributable to the same nested card.
        if nl2a_content is not None:
            self._append_message(
                Message(
                    ProcessType.NL2A,
                    nl2a_content,
                    agent_id=active[1] if active is not None else None,
                    agent_name=agent_name,
                    depth=self._current_depth.get(),
                    invocation_id=active_invocation_id,
                ).to_json()
            )

        # explicit_agent_id=True preserves backward compatibility: when callers
        # pass agent_id explicitly it always wins over the active sub-agent scope.
        self._emit(
            process_type,
            formatted_content,
            tool_name=tool_name,
            tool_arguments=tool_arguments,
            tool_call_id=tool_call_id,
            agent_id=kwargs.get("agent_id"),
            agent_name=kwargs.get("agent_name"),
            explicit_agent_id=explicit_agent_id,
            metadata={
                **{key: kwargs[key] for key in ("error_code", "retryable") if key in kwargs},
                **{key: value for key, value in (kwargs.get("runtime_envelope") or {}).items()
                   if key in {"schema_version", "runtime_mode", "agent_core", "turn_id", "block_id", "sequence", "attempt_id",
                              "phase", "local_call_id", "provider_call_id", "tool_call_id", "tool_name",
                              "tool_arguments", "raw_arguments", "result", "is_error", "usage", "finish_reason",
                              "source_protocol", "call_group_id", "call_index", "call_count", "parent_call_id",
                              "step_number", "duration", "step_error", "status", "end_reason", "final_content",
                              "final_block_ids", "error", "context_capacity", "step_id", "answer_phase",
                              "answer_preview"}}
            },
        )

    @property
    def current_tool_call_id(self) -> str | None:
        """Return the actual invocation in this execution context."""
        return self._tool_call_id.get()

    @contextmanager
    def tool_call_context(self, tool_call_id: str):
        """Associate observer output with one executing tool invocation."""
        token = self._tool_call_id.set(tool_call_id)
        try:
            yield
        finally:
            self._tool_call_id.reset(token)

    def add_subagent_start(self, agent_id, agent_name, task=None,
                           invocation_id=None, invocation_name=None,
                           runtime_ref=None, version_no=None, display_name=None, origin=None):
        """Emit a subagent_start boundary and push the nesting depth.

        A unique ``invocation_id`` is generated (or used when supplied) so that
        downstream consumers can group every chunk produced while this sub-agent
        is running, even when multiple sub-agents execute in parallel.

        The chunk's ``content`` is a JSON blob so the downstream persistence
        layer (which only stores ``content`` for each unit) keeps enough
        information to reconstruct the sub-agent card on history replay.

        Args:
            agent_id: Stable identifier of the sub-agent.
            agent_name: Display name surfaced on the frontend sub-agent card.
            task: Optional task text forwarded from the parent's call (e.g.
                ``task="search the weather"``).
            invocation_id: Optional caller-supplied identifier. When ``None``
                a UUID4 string is generated.
        """
        depth = self._current_depth.get() + 1
        self._current_depth.set(depth)
        if not invocation_id:
            invocation_id = uuid.uuid4().hex
        stack = self._subagent_stack.get()
        self._subagent_stack.set(stack + ((invocation_id, agent_id, agent_name),))
        self._current_invocation_id.set(invocation_id)
        payload_data = {
            "agent_id": agent_id,
            "agent_name": agent_name,
            "task": task if task is not None else "",
            "invocation_id": invocation_id,
        }
        if stack:
            payload_data["parent_invocation_id"] = stack[-1][0]
        if invocation_name is not None:
            payload_data["invocation_name"] = invocation_name
        payload_data.update({key: value for key, value in {
            "runtime_ref": runtime_ref, "version_no": version_no,
            "display_name": display_name, "origin": origin,
        }.items() if value is not None})
        payload = json.dumps(payload_data, ensure_ascii=False)
        self._append_message(
            Message(
                ProcessType.SUBAGENT_START,
                payload,
                agent_id=agent_id,
                agent_name=agent_name,
                depth=depth,
                invocation_id=invocation_id,
            ).to_json()
        )

    def add_subagent_end(self, agent_id, agent_name, invocation_id=None,
                         invocation_name=None,
                         runtime_ref=None, version_no=None, display_name=None, origin=None):
        """Emit a subagent_end boundary and pop the nesting depth.

        When ``invocation_id`` is supplied it is used to pop the matching entry
        from the sub-agent stack. Falls back to popping by ``agent_id`` for
        backward compatibility when the caller doesn't track the id.

        Depth is clamped at 0 to stay resilient against unbalanced starts/ends
        from upstream tooling.
        """
        depth = self._current_depth.get()
        stack = self._subagent_stack.get()
        new_stack = stack
        resolved_invocation = invocation_id
        if stack:
            top_invocation, _top_agent_id, _top_agent_name = stack[-1]
            if invocation_id and invocation_id != top_invocation:
                # Find the matching nested entry by invocation_id first
                for entry in reversed(stack):
                    if entry[0] == invocation_id:
                        resolved_invocation = entry[0]
                        break
            elif not invocation_id:
                # No explicit id supplied: pop the most recent match by agent_id
                for entry in reversed(stack):
                    if entry[1] == agent_id:
                        resolved_invocation = entry[0]
                        break
            new_stack = tuple(
                entry for entry in stack if entry[0] != resolved_invocation
            ) if resolved_invocation else stack[:-1]
        self._subagent_stack.set(new_stack)
        # Update invocation id to the new top (or None)
        self._current_invocation_id.set(new_stack[-1][0] if new_stack else None)
        payload_data = {
            "agent_id": agent_id,
            "agent_name": agent_name,
            "invocation_id": resolved_invocation,
        }
        if invocation_name is not None:
            payload_data["invocation_name"] = invocation_name
        payload_data.update({key: value for key, value in {
            "runtime_ref": runtime_ref, "version_no": version_no,
            "display_name": display_name, "origin": origin,
        }.items() if value is not None})
        payload = json.dumps(payload_data, ensure_ascii=False)
        self._append_message(
            Message(
                ProcessType.SUBAGENT_END,
                payload,
                agent_id=agent_id,
                agent_name=agent_name,
                depth=max(depth, 1),
                invocation_id=resolved_invocation,
            ).to_json()
        )
        self._current_depth.set(max(0, depth - 1))

    def add_model_reasoning_content(self, reasoning_content):
        """
        Handle reasoning content from the model with type MODEL_OUTPUT_DEEP_THINKING
        """
        if reasoning_content:
            text = self._filter_model_text("reasoning", reasoning_content)
            if text:
                self._emit(ProcessType.MODEL_OUTPUT_DEEP_THINKING, text)

    def get_cached_message(self):
        with self._message_query_lock:
            cached_message = self.message_query
            self.message_query = []
        return cached_message

    def get_final_answer(self):
        for item in self.message_query:
            if isinstance(item, str):
                try:
                    data = json.loads(item)
                except json.JSONDecodeError:
                    continue
                if data.get("type") == ProcessType.FINAL_ANSWER.value:
                    if data.get("answer_phase"):
                        state = self._step_outputs.get(data.get("invocation_id"), {})
                        return state.get("accepted_answer") or "".join(state.get("answer", [])) or data.get("content")
                    return data.get("content")

        return None

# fixed MessageObserver output format
class Message:
    def __init__(self, message_type: ProcessType, content, tool_name: str = None,
                 tool_arguments: dict = None, agent_id=None, agent_name: str = None,
                 depth: int = 0, tool_call_id: str | None = None,
                 invocation_id: str | None = None, attempt_id: str | None = None,
                 metadata: dict[str, Any] | None = None):
        self.message_type = message_type
        self.content = content
        self.tool_name = tool_name
        self.tool_arguments = tool_arguments
        self.agent_id = agent_id
        self.agent_name = agent_name
        self.depth = depth
        self.tool_call_id = tool_call_id
        self.invocation_id = invocation_id
        self.attempt_id = attempt_id
        self.metadata = metadata or {}

    # generate json format and convert to string
    def to_json(self):
        result = {"type": self.message_type.value}
        # Always include content (running prompt text)
        if isinstance(self.content, dict):
            result["content"] = self.content
        else:
            result["content"] = self.content
        # Add tool metadata if available
        if self.tool_name is not None:
            result["tool_name"] = self.tool_name
        if self.tool_arguments is not None:
            result["tool_arguments"] = self.tool_arguments
        if self.tool_call_id is not None:
            result["tool_call_id"] = self.tool_call_id
        # Sub-agent metadata. Only emitted when populated so legacy consumers
        # see byte-for-byte identical payloads for non-subagent chunks.
        if self.agent_id is not None:
            result["agent_id"] = self.agent_id
        if self.agent_name is not None:
            result["agent_name"] = self.agent_name
        if self.depth:
            result["depth"] = self.depth
        if self.invocation_id is not None:
            result["invocation_id"] = self.invocation_id
        if self.attempt_id is not None:
            result["attempt_id"] = self.attempt_id
        result.update(self.metadata)
        return json.dumps(result, ensure_ascii=False)
