# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Bind trusted local plan calls without model-provided execution identities."""

from contextlib import contextmanager
from contextvars import ContextVar

_planning_context = ContextVar("planning_tool_context", default=None)
PLAN_RECEIPT_KEY = "nexent.plan.receipt"


def require_planning_context():
    context = _planning_context.get()
    if context is None:
        raise RuntimeError("Planning tools require a trusted active Runtime binding")
    return context


@contextmanager
def bind_planning_context(context):
    token = _planning_context.set(context)
    try:
        yield
    finally:
        _planning_context.reset(token)
