# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Request-scoped usage collection, independent of response acceptance or tracing."""

from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock

_FIELDS = ("input_tokens", "output_tokens", "total_tokens", "cached_input_tokens", "uncached_input_tokens")
_current = ContextVar("turn_metrics", default=None)
_role = ContextVar("turn_metrics_role", default="root")
_attempt = ContextVar("turn_metrics_attempt", default=None)


def count(value):
    return value if type(value) is int and 0 <= value <= 2**53 - 1 else None


def chat_usage(raw, *, input_includes_cache=True):
    """Read provider-reported Chat Completions usage without guessing missing values."""
    if not isinstance(raw, Mapping):
        return {}
    inputs = count(raw.get("prompt_tokens"))
    outputs = count(raw.get("completion_tokens"))
    total = count(raw.get("total_tokens"))
    cached = None
    if input_includes_cache:
        details = raw.get("prompt_tokens_details")
        nested_hit = count(details.get("cached_tokens")) if isinstance(details, Mapping) else None
        hit = count(raw.get("prompt_cache_hit_tokens"))
        miss = count(raw.get("prompt_cache_miss_tokens"))
        if nested_hit is None or hit is None or nested_hit == hit:
            cached = nested_hit if nested_hit is not None else hit
            if cached is not None and miss is not None:
                if raw.get("prompt_tokens") is None:
                    inputs = count(cached + miss)
                elif cached + miss != inputs:
                    cached = None
    if inputs is not None and outputs is not None:
        sum_tokens = count(inputs + outputs)
        # A conflicting total cannot certify either split. Keep the documented total.
        if total is not None and total != sum_tokens:
            inputs = outputs = None
        elif total is None:
            total = sum_tokens
    if inputs is None or cached is None or cached > inputs:
        cached = None
    misses = inputs - cached if cached is not None else None
    return dict(zip(_FIELDS, (inputs, outputs, total, cached, misses), strict=True))


class TurnMetrics:
    """Own model attempts and context evidence for one persistent root run."""

    def __init__(self, run_id):
        self.run_id = run_id
        self._attempts = {}
        self._lock = Lock()
        self._closed = False
        self.context = {}
        self.compactions = []
        self.compaction_count = 0

    def start(self, key):
        with self._lock:
            if not self._closed:
                self._attempts.setdefault(key, {})

    def record(self, key, usage):
        if not any(value is not None for value in usage.values()):
            return
        with self._lock:
            if not self._closed:
                self._attempts[key] = usage

    def update_context(self, **values):
        with self._lock:
            if not self._closed:
                self.context.update(values)

    def add_compaction(self, before, after):
        with self._lock:
            if not self._closed:
                self.compaction_count += 1
                if 0 <= after < before:
                    self.compactions.append({"before_tokens": before, "after_tokens": after})

    def finish(self):
        with self._lock:
            self._closed = True
            attempts = tuple(self._attempts.values())
            usage, coverage = {}, {}
            for field in _FIELDS:
                values = []
                for attempt in attempts:
                    if field == "total_tokens" and attempt.get(field) is None:
                        parts = [attempt[key] for key in ("input_tokens", "output_tokens") if attempt.get(key) is not None]
                        if parts:
                            values.append(sum(parts))
                    elif attempt.get(field) is not None:
                        values.append(attempt[field])
                usage[field] = sum(values) if values else None
                reported = sum(attempt.get(field) is not None for attempt in attempts)
                coverage[field] = "complete" if reported and reported == len(attempts) else (
                    "partial" if values else "unknown"
                )
            usage["coverage"] = {
                "total": coverage["total_tokens"], "input": coverage["input_tokens"],
                "output": coverage["output_tokens"], "cache": coverage["cached_input_tokens"],
            }
            return {
                "schema_version": 1,
                "run_id": self.run_id,
                "server_e2e_ms": None,
                "usage": usage,
                "context": dict(self.context),
                "compaction": {
                    "applied_count": self.compaction_count,
                    "latest": self.compactions[-1] if self.compactions else None,
                },
            }


@contextmanager
def turn_usage_scope(collector, role):
    metrics_token = _current.set(collector)
    role_token = _role.set(role)
    try:
        yield
    finally:
        _role.reset(role_token)
        _current.reset(metrics_token)


@contextmanager
def usage_attempt(request_id, attempt):
    token = _attempt.set((request_id, attempt))
    try:
        yield
    finally:
        _attempt.reset(token)


def register_attempt(key=None):
    collector = _current.get()
    key = _attempt.get() if key is None else key
    if collector is not None and key is not None:
        collector.start(key)


def record_chat_usage(raw, *, input_includes_cache=True, key=None):
    collector = _current.get()
    key = _attempt.get() if key is None else key
    if collector is not None and key is not None:
        collector.record(key, chat_usage(raw, input_includes_cache=input_includes_cache))


def register_unreported_delegate(invocation_id):
    register_attempt((invocation_id, "delegate"))


def root_turn_metrics():
    return _current.get() if _role.get() == "root" else None
