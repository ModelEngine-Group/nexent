# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Logical model calls over registered adapters and the shared HTTP sender."""

import asyncio
import inspect
import json
import logging
import math
import random
import time
import uuid
from concurrent.futures import TimeoutError as FutureTimeoutError
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field, replace
from threading import Event

from nexent.core.concurrency.cancellation import RunCancellationScope, RunTerminated
from nexent.core.concurrency.context import get_current_thread_manager, get_default_thread_manager
from nexent.core.concurrency.errors import ThreadCapacityExceeded, ThreadManagerDraining, ThreadManagerNotRunning
from nexent.core.concurrency.helpers import get_fallback_thread_manager
from nexent.core.concurrency.models import ManagedTaskSpec
from nexent.core.model_service.concurrency import ModelConcurrencyExceeded, model_concurrency_limiter
from nexent.core.model_service.contracts import AgentCompletionInput, ModelError, ModelEvent, ModelRequest
from nexent.core.model_service.errors import normalize_model_error
from nexent.core.model_service.http_contracts import ModelTransportError
from nexent.core.model_service.profiles.resolved_profile import ResolvedModelProfile
from nexent.core.model_service.registry import AdapterRegistry
from nexent.core.model_service.turn_usage import register_attempt, usage_attempt
from nexent.monitor import get_monitoring_manager
from nexent.monitor.model_attempt import ModelAttemptSession
from nexent.monitor.model_fact import AttemptObservation


logger = logging.getLogger(__name__)
_single_attempt_deadline = ContextVar("single_model_attempt_deadline", default=None)


@contextmanager
def single_model_attempt(deadline):
    """Run an auxiliary request with one physical attempt and a shared cutoff."""
    token = _single_attempt_deadline.set(deadline)
    try:
        yield
    finally:
        _single_attempt_deadline.reset(token)


@asynccontextmanager
async def _observe_async(call):
    with call.observe_attempt():
        yield


class ModelServiceError(Exception):
    """Only the public normalized error is exposed to callers."""

    def __init__(self, error):
        self.error = error
        super().__init__(error.category)


@dataclass(frozen=True)
class ModelRequestRetryPolicy:
    max_attempts: int = 3

    def __post_init__(self):
        if type(self.max_attempts) is not int or self.max_attempts < 1:
            raise ValueError("Retry attempts must be a positive integer")

    def calculate_backoff(self, attempt: int) -> float:
        return min(2 ** min(attempt - 1, 5), 30) + random.uniform(0, 0.25)


@dataclass
class _Call:
    request: ModelRequest
    profile: ResolvedModelProfile
    adapter: object
    sender: object
    prepared: object
    scope: RunCancellationScope
    deadline: float | None
    policy: object
    attempt: int = 1
    visible: bool = False
    sequence: int = 0
    monitoring: object = None
    token_tracker: object = None
    first_token_received: bool = False
    request_rebuild: object = None
    rebuilds: int = 0
    rebuild_pending: bool = False
    empty_response_retries: int = 0
    speculative_empty_retry: bool = False
    capture: object = None
    agent_context: object = field(default=None, repr=False)
    agent_input: AgentCompletionInput | None = field(default=None, repr=False)
    observation: AttemptObservation | None = None

    @contextmanager
    def observe_attempt(self):
        self.observation = AttemptObservation(self.request, self.profile, self.attempt)
        try:
            with usage_attempt(self.request.request_id, self.attempt):
                yield
        except BaseException as error:
            self.observation.finish(error)
            raise
        finally:
            self.observation.finish()
            self.observation = None

    def check(self):
        if self.scope.cancelled:
            raise RunTerminated()
        if self.deadline is not None and time.monotonic() >= self.deadline:
            error = normalize_model_error(
                ModelTransportError("HTTP_RUN_DEADLINE"),
                request_id=self.request.request_id,
                attempt=self.attempt,
                max_attempts=self.policy.max_attempts,
            )
            raise ModelServiceError(error)

    def timeout(self):
        self.check()
        configured = self.profile.connection.timeout_seconds
        return configured if self.deadline is None else min(configured, self.deadline - time.monotonic())

    def wire_request(self):
        prepared = replace(
            self.prepared,
            headers=dict(self.prepared.headers),
            json_body=json.loads(self.prepared.body_bytes),
            timeout_seconds=self.timeout(),
            on_dispatch=self._dispatch_attempt,
        )
        if self.agent_context is not None:
            body = json.loads(prepared.body_bytes)
            messages = [{key: value for key, value in message.items()
                         if key not in {"reasoning_content", "reasoning", "thinking"}}
                        for message in body.get("messages", [])]
            semantic = {"messages": messages}
            if "tools" in body:
                semantic["tools"] = body["tools"]
            self.agent_input = AgentCompletionInput(str(self.request.request_id), self.attempt,
                json.dumps(semantic, ensure_ascii=False), self.agent_context)
        self.monitoring.record_model_http_request(
            json.loads(prepared.body_bytes), request_id=self.request.request_id,
            attempt=self.attempt, method=prepared.method, url=prepared.url,
        )
        self.monitoring.set_span_attributes(**{
            "llm.invocation_parameters": json.dumps(
                {"stop": prepared.json_body["stop"]} if prepared.json_body.get("stop") is not None else {},
                ensure_ascii=False,
            ),
        })
        tracker = self.capture.begin(
            json.loads(prepared.body_bytes),
            config={
                "identity": self.profile.identity.model_dump(mode="json"),
                "bindings": self.profile.bindings.model_dump(mode="json"),
                "outlet_id": self.profile.outlet_id,
                "config_revision": self.profile.config_revision,
                "parameter_values": self.profile.parameter_values,
                "capabilities": self.profile.capabilities.model_dump(mode="json"),
            },
            provider=self.profile.identity.provider_id,
        )
        self.token_tracker = tracker if tracker is not None else self.monitoring.create_token_tracker(
            self.profile.identity.request_model_id, self.capture.logical_span,
        )
        self.first_token_received = False
        return prepared

    def _dispatch_attempt(self):
        register_attempt((self.request.request_id, self.attempt))
        self.capture.bind_observation(self.observation)
        self.observation.dispatch()

    def decoder_request(self) -> ModelRequest:
        """Only the per-attempt decoder sees this callback, never the wire request."""
        request = self.request.model_copy()
        request._on_stream_output = self.observe_output
        return request

    def observe_output(self, basis: str) -> None:
        if self.observation is not None:
            self.observation.content()
        if self.first_token_received:
            return
        self.first_token_received = True
        try:
            self.token_tracker.record_first_token(basis=basis)
        except Exception:
            # Telemetry errors must not become protocol failures or trigger another request.
            logger.warning("event=model_first_token_recording_failed")

    def event(self, event, *, empty_response_policy):
        self.check()
        basis = None
        if event.type in {"text_delta", "reasoning_delta"} and event.delta:
            basis = "content" if event.type == "text_delta" else "reasoning"
        elif event.type == "tool_call_delta" and event.tool_call_delta.arguments_delta:
            basis = "tool_delta"
        if basis is not None:
            self.observe_output(basis)
        elif event.type == "usage":
            if self.observation is not None:
                self.observation.observe_usage(event.usage)
            self.monitoring.add_span_event("model_usage", {
                "attempt": self.attempt, **event.usage.model_dump(exclude_none=True),
            })
        elif event.type == "message_completed":
            self.observe_completion(event.message, empty_response_policy=empty_response_policy)
        self.sequence += 1
        self.visible |= event.type in {"text_delta", "reasoning_delta", "tool_call_delta", "message_completed"}
        return event.model_copy(update={"sequence": self.sequence, "attempt": self.attempt})

    def observe_completion(self, message, *, empty_response_policy="accept"):
        if (getattr(self.request_rebuild, "bounded_agent_recovery", False) is True and not self.visible
                and message.finish_reason == "length"
                and all(part.get("type") == "text" and part.get("text") in ("", None)
                        for part in (*message.content_parts, *message.reasoning_parts))
                and not message.tool_calls and message.refusal is None
                and message.provider_metadata.get("length_reason") == "context_length_exceeded"):
            raise ModelServiceError(ModelError(category="MODEL_CONTEXT_EXCEEDED", scope="provider",
                retryable=False, safe_message="The model service context limit was exceeded.",
                request_id=self.request.request_id))
        self._check_empty_response(message, empty_response_policy)
        if self.agent_input is not None:
            message._agent_input = self.agent_input
        usage = message.usage
        if self.observation is not None:
            self.observation.complete(usage)
            self.observation.finish()
        if usage.input_tokens is not None and usage.output_tokens is not None:
            self.token_tracker.record_completion(usage.input_tokens, usage.output_tokens, total_tokens=usage.total_tokens)
        self.monitoring.set_span_attributes(**{
            "llm.usage." + key: value for key, value in usage.model_dump().items() if value is not None
        }, **{"llm.response.finish_reason": message.finish_reason, "llm.response.attempt": self.attempt})
        self.monitoring.set_openinference_output("".join(
            part.get("text", "") for part in message.content_parts if part.get("type") == "text"
        ))
        self.capture.complete(message.model_dump(mode="json"))
        self.capture.end()

    def _check_empty_response(self, message, policy):
        if policy == "accept" or message.tool_calls or message.refusal or any(
            part.get("type") == "text" and part.get("text", "").strip() for part in message.content_parts
        ):
            return
        retryable = (
            policy in {"retry", "retry_uncommitted"}
            and message.finish_reason == "stop" and self.empty_response_retries < 1
        )
        if retryable:
            self.empty_response_retries += 1
            self.speculative_empty_retry = policy == "retry_uncommitted"
        raise ModelServiceError(ModelError(
            category="MODEL_EMPTY_RESPONSE", scope="protocol",
            retryable=retryable,
            attempt=self.attempt, max_attempts=self.policy.max_attempts,
            safe_message="The model returned an empty response.", request_id=self.request.request_id,
            finish_reason=message.finish_reason,
        ))

    def failure(self, error):
        response = getattr(error, "response", None)
        observe_error_usage = getattr(self.adapter, "observe_error_usage", None)
        if response is not None and observe_error_usage is not None:
            with usage_attempt(self.request.request_id, self.attempt):
                observe_error_usage(response, self.profile)
        if self.scope.cancelled:
            raise RunTerminated()
        normalized = (
            error.error
            if isinstance(error, ModelServiceError)
            else self.adapter.normalize_error(
                error,
                request_id=self.request.request_id,
                attempt=self.attempt,
                max_attempts=self.policy.max_attempts,
            )
        )
        bounded_recovery = getattr(self.request_rebuild, "bounded_agent_recovery", False) is True
        self.rebuild_pending = (
            normalized.category == "MODEL_CONTEXT_EXCEEDED" and self.request_rebuild is not None
            and not self.visible and self.attempt < self.policy.max_attempts
            and self.rebuilds < (1 if bounded_recovery else 2)
        )
        if self.rebuild_pending:
            normalized = normalized.model_copy(update={"retryable": True})
        delay = None
        replayable = not self.visible or (
            self.speculative_empty_retry and normalized.category == "MODEL_EMPTY_RESPONSE"
        )
        if (normalized.retryable and replayable and self.attempt < self.policy.max_attempts
                and not (bounded_recovery and self.rebuilds)
                and (self.request.purpose != "text_continuation" or self.rebuild_pending)):
            delay = 0 if self.rebuild_pending else self.policy.calculate_backoff(self.attempt)
            if not isinstance(delay, (int, float)) or not math.isfinite(delay) or delay < 0:
                raise ValueError("Retry backoff must be finite and nonnegative")
            response = getattr(error, "response", None)
            if response is not None:
                try:
                    retry_after = float(
                        next(value for key, value in response.headers.items() if key.lower() == "retry-after")
                    )
                    if math.isfinite(retry_after) and retry_after >= 0:
                        delay = max(delay, retry_after)
                except (ValueError, TypeError, StopIteration):
                    pass
            if self.deadline is not None and time.monotonic() + delay >= self.deadline:
                delay = None
        normalized = normalized.model_copy(update={"will_retry": delay is not None})
        response = getattr(error, "response", None)
        if response is not None:
            self.capture.raw_response(response)
        self.capture.fail({
            **normalized.model_dump(mode="json"),
            "http_status": normalized.http_status,
            "parameter_name": normalized.parameter_name,
        })
        self.monitoring.add_span_event("model_attempt_error", {
            "request_id": self.request.request_id, "attempt": self.attempt,
            "category": normalized.category, "will_retry": delay is not None,
        })
        diagnostic = error.diagnostics if isinstance(error, ModelTransportError) else None
        timeout = normalized.category in {"MODEL_TIMEOUT", "MODEL_CONCURRENCY_TIMEOUT", "MODEL_RUN_DEADLINE"}
        if timeout or diagnostic is not None:
            facts = {
                "request_id": self.request.request_id,
                "outlet_id": self.profile.outlet_id,
                "attempt": self.attempt,
                "max_attempts": self.policy.max_attempts,
                "will_retry": delay is not None,
                "category": normalized.category,
                "phase": "after_output" if self.visible else "before_output",
                "timeout_seconds": self.profile.connection.timeout_seconds,
                "exception_type": type(error).__name__,
            }
            if diagnostic is not None:
                facts.update({"transport_" + key: value for key, value in asdict(diagnostic).items()})
            logger.warning(
                "%s %s", "model_request_timeout" if timeout else "model_http_transport_failure",
                json.dumps(facts, sort_keys=True), extra=facts,
            )
        if delay is not None:
            logger.info(
                "model_request_retry",
                extra={
                    "request_id": self.request.request_id,
                    "attempt": self.attempt,
                    "category": normalized.category,
                    "will_retry": True,
                    "retry_delay_seconds": delay,
                },
            )
        return normalized, delay

    def apply_rebuild(self, request):
        recovery_deadline = getattr(self.request_rebuild, "recovery_deadline", None)
        if type(recovery_deadline) in (float, int):
            self.deadline = recovery_deadline if self.deadline is None else min(self.deadline, recovery_deadline)
        self.check()
        if not isinstance(request, ModelRequest):
            raise TypeError("request_rebuild must return a ModelRequest")
        request = ModelRequest.model_validate(request.model_dump())
        if request.model_dump(exclude={"messages"}) != self.request.model_dump(exclude={"messages"}):
            raise ValueError("Context recovery may only replace messages")
        prepared = self.adapter.prepare_http_request(request, self.profile)
        if (getattr(self.request_rebuild, "bounded_agent_recovery", False) is True
                and len(prepared.body_bytes) >= len(self.prepared.body_bytes)):
            raise ModelServiceError(ModelError(category="MODEL_CONTEXT_EXCEEDED", scope="provider",
                retryable=False, safe_message="The model service context limit was exceeded.",
                request_id=request.request_id))
        self.request, self.prepared = request, prepared
        self.rebuilds += 1
        self.rebuild_pending = False
        self.monitoring.add_span_event("model_context_rebuild", {
            "request_id": request.request_id, "attempt": self.attempt,
            "recovery_dispatch": self.rebuilds, "message_count": len(request.messages),
        })
        self.check()

    def wait(self, delay):
        end = time.monotonic() + delay
        while time.monotonic() < end:
            self.check()
            self.scope.stop_event.wait(min(0.05, end - time.monotonic()))
        self.check()
        self.begin_retry()

    def begin_retry(self):
        if self.speculative_empty_retry:
            # Only the Legacy observer can roll back these uncommitted deltas.
            self.visible = False
            self.speculative_empty_retry = False
        self.attempt += 1

    async def await_retry(self, delay):
        end = time.monotonic() + delay
        while time.monotonic() < end:
            self.check()
            await asyncio.sleep(min(0.05, end - time.monotonic()))
        self.check()
        self.begin_retry()


class ModelService:
    """No environment reads, resource execution, AgentMode selection or semantic repair."""

    def __init__(self, sender_factory, *, registry=None, limiter=None, retry_policy=None, monitoring=None, outlet_reader=None):
        if outlet_reader is not None and (
            not callable(outlet_reader) or inspect.iscoroutinefunction(outlet_reader)
            or inspect.iscoroutinefunction(getattr(outlet_reader, "__call__", None))
        ):
            raise TypeError("Outlet reader must be a synchronous snapshot reader")
        self._outlet_reader = outlet_reader
        self._sender_factory = sender_factory
        self._registry = registry if registry is not None else AdapterRegistry()
        self._limiter = limiter if limiter is not None else model_concurrency_limiter
        self._policy = retry_policy if retry_policy is not None else ModelRequestRetryPolicy()
        self._monitoring = monitoring if monitoring is not None else get_monitoring_manager()
        if type(self._policy.max_attempts) is not int or self._policy.max_attempts < 1:
            raise ValueError("Retry attempts must be a positive integer")

    def bind_outlet(self, model_id, run_context):
        """Select one tenant-owned saved snapshot without storing active run state on the service."""
        tenant_id = getattr(run_context, "tenant_id", None)
        if (type(model_id) is not int or not 0 < model_id < 2**31
                or not isinstance(tenant_id, str) or not tenant_id.strip()):
            raise ValueError("MODEL_OUTLET_SELECTION_INVALID")
        if self._outlet_reader is None:
            raise ValueError("MODEL_OUTLET_READER_UNCONFIGURED")
        try:
            profile = self._outlet_reader(model_id, run_context)
        except Exception:
            raise ValueError("MODEL_OUTLET_RESOLUTION_FAILED") from None
        if profile is None:
            raise ValueError("MODEL_OUTLET_NOT_FOUND")
        try:
            if not isinstance(profile, ResolvedModelProfile):
                raise TypeError("Invalid snapshot")
            profile = ResolvedModelProfile.model_validate(profile.model_dump())
        except Exception:
            raise ValueError("MODEL_OUTLET_SNAPSHOT_INVALID") from None
        if profile.outlet_id != model_id or profile.identity.tenant_id != tenant_id:
            raise ValueError("MODEL_OUTLET_SNAPSHOT_MISMATCH")
        self._registry.resolve(profile.bindings.adapter)
        return profile

    def _call(self, request, profile, scope, deadline, request_rebuild=None, agent_context=None):
        if deadline is not None and (type(deadline) not in (int, float) or not math.isfinite(deadline)):
            raise ValueError("Run deadline must be a finite monotonic timestamp")
        policy = self._policy
        if request.purpose == "text_continuation":
            policy = ModelRequestRetryPolicy(max_attempts=2 if request_rebuild is not None else 1)
        cutoff = _single_attempt_deadline.get()
        if cutoff is not None:
            policy = ModelRequestRetryPolicy(max_attempts=1)
            deadline = cutoff if deadline is None else min(cutoff, deadline)
        request = ModelRequest.model_validate(request.model_dump())
        profile = ResolvedModelProfile.model_validate(profile.model_dump())
        scope = scope if scope is not None else RunCancellationScope()
        if scope.cancelled:
            raise RunTerminated()
        try:
            adapter = self._registry.resolve(profile.bindings.adapter)
            prepared = adapter.prepare_http_request(request, profile)
            sender = self._sender_factory(profile).freeze_credentials(prepared)
        except Exception as error:
            raise ModelServiceError(
                normalize_model_error(
                    error,
                    request_id=request.request_id,
                    max_attempts=policy.max_attempts,
                )
            ) from None
        call = _Call(request, profile, adapter, sender, prepared, scope, deadline, policy,
                     monitoring=self._monitoring, request_rebuild=request_rebuild, agent_context=agent_context)
        call.check()
        return call

    @staticmethod
    def _validate_rebuild(callback, *, asynchronous=False):
        if callback is None:
            return
        is_async = inspect.iscoroutinefunction(callback) or inspect.iscoroutinefunction(getattr(callback, "__call__", None))
        if not callable(callback) or is_async != asynchronous:
            raise TypeError("Request rebuild callback must match the synchronous or asynchronous API")

    @staticmethod
    async def _arebuild(call, error):
        call.check()
        budget = asyncio.timeout_at(call.deadline)
        loop, task = asyncio.get_running_loop(), asyncio.current_task()
        active = True

        def cancel_if_active():
            if active:
                task.cancel()

        token = call.scope.register_closer(lambda: loop.call_soon_threadsafe(cancel_if_active))
        try:
            async with budget:
                request = await call.request_rebuild(error)
        except asyncio.CancelledError:
            call.check()
            raise
        except TimeoutError:
            if budget.expired():
                call.check()
            raise
        finally:
            active = False
            call.scope.unregister_closer(token)
        call.apply_rebuild(request)

    @contextmanager
    def _trace(self, call):
        with self._monitoring.trace_llm_request(
            f"{call.profile.identity.display_name or call.profile.identity.request_model_id}.generate",
            call.profile.identity.request_model_id,
            **{
                "model.request_id": call.request.request_id,
                **({"model.outlet_id": call.profile.outlet_id} if call.profile.outlet_id is not None else {}),
                "model.config_revision": call.profile.config_revision,
                "model.provider": call.profile.identity.provider_id,
            },
        ) as span:
            call.capture = ModelAttemptSession(
                self._monitoring, call.profile.identity.request_model_id, span,
                call.request.request_id, call.policy.max_attempts,
            )
            try:
                yield
            finally:
                call.capture.end(cancelled=call.scope.cancelled)

    def _admission_args(self, call):
        profile = call.profile
        return {
            "key": (profile.identity.tenant_id, profile.identity.provider_id, profile.identity.request_model_id),
            "limit": profile.connection.concurrency_limit,
            "timeout_seconds": call.timeout(),
            "stop_event": call.scope.stop_event,
        }

    @contextmanager
    def _sync_deadline(self, call):
        """Abort only this HTTP attempt at the absolute deadline, using a bounded managed lane."""
        if call.deadline is None:
            yield call.scope
            return
        scope = RunCancellationScope(parent_stop_event=call.scope.stop_event)
        ready, finished = Event(), Event()
        manager = get_current_thread_manager() or get_default_thread_manager() or get_fallback_thread_manager()
        execution = None

        def stop():
            scope.cancel()
            finished.set()

        token = call.scope.register_closer(stop)

        def watch():
            ready.set()
            if not finished.wait(max(0, call.deadline - time.monotonic())):
                scope.cancel()

        try:
            try:
                execution = manager.submit(
                    "control-io",
                    ManagedTaskSpec(task_name="model-request-deadline", owner="model-service",
                                    run_id=call.request.request_id, attempt_id=str(call.attempt),
                                    deadline_monotonic=call.deadline, close_hook=stop),
                    watch,
                )
            except (ThreadCapacityExceeded, ThreadManagerDraining, ThreadManagerNotRunning):
                raise ModelTransportError("HTTP_CONCURRENCY_TIMEOUT") from None
            while not ready.wait(min(0.05, max(0, call.deadline - time.monotonic()))):
                call.check()
            call.check()
            yield scope
            call.check()
        except (Exception, RunTerminated):
            # A deadline abort must not cancel the caller's run or become RunTerminated.
            call.check()
            raise
        finally:
            finished.set()
            call.scope.unregister_closer(token)
            if execution is not None:
                if not execution.future.cancel():
                    try:
                        execution.future.result(timeout=1)
                    except FutureTimeoutError:
                        manager.cancel(execution.execution_id, reason="model deadline watcher did not exit", wait_timeout=0)

    @contextmanager
    def _permit(self, call):
        call.check()
        permit = None
        try:
            if call.profile.connection.concurrency_limit is not None:
                try:
                    permit = self._limiter.acquire(**self._admission_args(call))
                except ModelConcurrencyExceeded:
                    raise ModelTransportError("HTTP_CONCURRENCY_TIMEOUT") from None
            call.check()
            with self._sync_deadline(call) as scope:
                yield scope
        finally:
            if permit is not None:
                permit.release()

    @asynccontextmanager
    async def _apermit(self, call):
        call.check()
        permit = None
        try:
            if call.profile.connection.concurrency_limit is not None:
                try:
                    permit = await self._limiter.acquire_async(**self._admission_args(call))
                except ModelConcurrencyExceeded:
                    raise ModelTransportError("HTTP_CONCURRENCY_TIMEOUT") from None
            call.check()
            budget = asyncio.timeout_at(call.deadline)
            try:
                async with budget:
                    yield
            except TimeoutError:
                if budget.expired():
                    raise ModelTransportError("HTTP_RUN_DEADLINE") from None
                raise
        finally:
            if permit is not None:
                permit.release()

    def invoke(self, request, profile, *, scope=None, deadline=None, request_rebuild=None, agent_context=None):
        self._validate_rebuild(request_rebuild, asynchronous=False)
        if request.stream:
            raise ValueError("Invoke requires a non-streaming request")
        call = self._call(request, profile, scope, deadline, request_rebuild, agent_context)
        with self._trace(call):
            while True:
                try:
                    with self._permit(call) as scope, call.observe_attempt():
                        raw = call.sender.invoke(call.wire_request(), scope=scope)
                        call.capture.raw_response(raw)
                        result = call.adapter.decode_response(raw, call.request, call.profile)
                        call.check()
                        call.observe_completion(result)
                    return result
                except Exception as error:
                    normalized, delay = call.failure(error)
                    if delay is None:
                        raise ModelServiceError(normalized) from None
                if call.rebuild_pending:
                    call.check()
                    call.apply_rebuild(call.request_rebuild(normalized))
                call.wait(delay)

    def request_wire_size(self, request, profile):
        """Measure the same serialized body the model transport would send."""
        adapter = self._registry.resolve(profile.bindings.adapter)
        return len(adapter.prepare_http_request(request, profile).body_bytes)

    async def ainvoke(self, request, profile, *, scope=None, deadline=None, request_rebuild=None, agent_context=None):
        self._validate_rebuild(request_rebuild, asynchronous=True)
        if request.stream:
            raise ValueError("Invoke requires a non-streaming request")
        call = self._call(request, profile, scope, deadline, request_rebuild, agent_context)
        with self._trace(call):
            while True:
                try:
                    async with self._apermit(call), _observe_async(call):
                        raw = await call.sender.ainvoke(call.wire_request(), scope=call.scope)
                        call.capture.raw_response(raw)
                        result = call.adapter.decode_response(raw, call.request, call.profile)
                        call.check()
                        call.observe_completion(result)
                    return result
                except Exception as error:
                    normalized, delay = call.failure(error)
                    if delay is None:
                        raise ModelServiceError(normalized) from None
                if call.rebuild_pending:
                    call.check()
                    await self._arebuild(call, normalized)
                await call.await_retry(delay)

    @staticmethod
    def _error_event(call, error, message_id):
        call.sequence += 1
        return ModelEvent(
            request_id=call.request.request_id,
            message_id=message_id,
            sequence=call.sequence,
            attempt=call.attempt,
            type="error",
            error=error,
        )

    @staticmethod
    def _validate_empty_policy(policy):
        if policy not in ("accept", "fail", "retry", "retry_uncommitted"):
            raise ValueError("Unknown empty response policy")

    def _events(self, call, empty_response_policy):
        message_id = uuid.uuid4()
        pending_delay = None
        while True:
            try:
                if pending_delay is not None:
                    call.wait(pending_delay)
                terminal = None
                with (self._permit(call) as scope, call.observe_attempt(),
                      call.sender.stream(call.wire_request(), scope=scope) as frames):
                    for event in call.adapter.decode_stream(
                        call.capture.frames(frames), call.decoder_request(), call.profile,
                    ):
                        message_id = event.message_id
                        call.capture.event(event)
                        accepted = call.event(event, empty_response_policy=empty_response_policy)
                        if event.type == "message_completed":
                            terminal = accepted
                            break
                        yield accepted
                if terminal is not None:
                    yield terminal
                return
            except Exception as error:
                normalized, delay = call.failure(error)
                if delay is None:
                    yield self._error_event(call, normalized, message_id)
                    return
            if call.rebuild_pending:
                call.check()
                call.apply_rebuild(call.request_rebuild(normalized))
            pending_delay = delay

    async def _aevents(self, call, empty_response_policy):
        message_id = uuid.uuid4()
        pending_delay = None
        while True:
            try:
                if pending_delay is not None:
                    await call.await_retry(pending_delay)
                terminal = None
                async with (self._apermit(call), _observe_async(call),
                            call.sender.astream(call.wire_request(), scope=call.scope) as frames):
                    async for event in call.adapter.adecode_stream(
                        call.capture.aframes(frames), call.decoder_request(), call.profile,
                    ):
                        message_id = event.message_id
                        call.capture.event(event)
                        accepted = call.event(event, empty_response_policy=empty_response_policy)
                        if event.type == "message_completed":
                            terminal = accepted
                            break
                        yield accepted
                if terminal is not None:
                    yield terminal
                return
            except Exception as error:
                normalized, delay = call.failure(error)
                if delay is None:
                    yield self._error_event(call, normalized, message_id)
                    return
            if call.rebuild_pending:
                call.check()
                await self._arebuild(call, normalized)
            pending_delay = delay

    @contextmanager
    def stream(
        self, request, profile, *, scope=None, deadline=None, empty_response_policy="accept", request_rebuild=None, agent_context=None,
    ):
        """Stream events; retry_uncommitted requires a caller that rolls back speculative deltas."""
        self._validate_rebuild(request_rebuild, asynchronous=False)
        self._validate_empty_policy(empty_response_policy)
        if not request.stream:
            raise ValueError("Stream requires a streaming request")
        call = self._call(request, profile, scope, deadline, request_rebuild, agent_context)
        events = self._events(call, empty_response_policy)
        with self._trace(call):
            try:
                yield events
            finally:
                events.close()

    @asynccontextmanager
    async def astream(
        self, request, profile, *, scope=None, deadline=None, empty_response_policy="accept", request_rebuild=None, agent_context=None,
    ):
        """Async stream with the same explicit speculative-rollback contract as stream."""
        self._validate_rebuild(request_rebuild, asynchronous=True)
        self._validate_empty_policy(empty_response_policy)
        if not request.stream:
            raise ValueError("Stream requires a streaming request")
        call = self._call(request, profile, scope, deadline, request_rebuild, agent_context)
        events = self._aevents(call, empty_response_policy)
        with self._trace(call):
            try:
                yield events
            finally:
                await events.aclose()
