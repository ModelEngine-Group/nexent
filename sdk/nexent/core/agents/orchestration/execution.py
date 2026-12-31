# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Common run context helpers and Adapter lifetime; no engine loop."""
import json
import logging
from contextlib import nullcontext
from copy import deepcopy
from typing import Any, Dict

from nexent.core.agents.contracts.run import AgentRunInfo
from nexent.core.concurrency import ThreadManager
from nexent.core.concurrency.helpers import get_fallback_thread_manager, shutdown_fallback_thread_manager
from nexent.core.utils.observer import ProcessType
from nexent.monitor.phase_capture import runtime_detail


logger = logging.getLogger("run_agent")

def _get_default_agent_thread_manager() -> ThreadManager:
    """Return a bounded fallback for direct SDK callers.

    Backend services must inject their process-local manager. The fallback keeps
    the public SDK call compatible and can be closed explicitly with
    ``shutdown_default_agent_thread_manager``.
    """
    return get_fallback_thread_manager()


async def shutdown_default_agent_thread_manager(timeout: float = 15.0):
    """Close the direct-SDK fallback manager when an embedding process exits."""
    return await shutdown_fallback_thread_manager(timeout=timeout)


def build_run_additional_args(agent_run_info: AgentRunInfo) -> Dict[str, Any]:
    """Build isolated variables for one agent run, including empty metadata."""

    return {"metadata": deepcopy(agent_run_info.runtime_metadata)}


def _get_authorized_context_items(agent_run_info: AgentRunInfo):
    """Return the run snapshot, falling back for direct SDK callers."""
    context_input = getattr(agent_run_info, "context_input", None)
    if context_input is not None:
        return tuple(context_input.items)
    return getattr(agent_run_info.agent_config, "context_items", None)


def _get_authorized_history(agent_run_info: AgentRunInfo):
    """Return the run snapshot, falling back for direct SDK callers."""
    context_input = getattr(agent_run_info, "context_input", None)
    if context_input is not None:
        # Historical runs are ContextItems. AgentMemory is reserved for this run.
        return []
    return agent_run_info.history


def _emit_uncertainty_reserve_warning(agent_run_info: AgentRunInfo) -> None:
    snapshot = getattr(agent_run_info, "context_budget_snapshot", None)
    if snapshot is None:
        return
    warnings = snapshot.warnings
    if "uncertainty_reserve_active" not in warnings:
        return

    payload = {
        "code": "uncertainty_reserve_active",
        "message": (
            "W2 applied the unified 10% uncertainty reserve because selected "
            "model capability behavior is not fully verified."
        ),
        "budget_fingerprint": snapshot.fingerprint,
        "w1_fingerprint": snapshot.w1_fingerprint,
        "uncertainty_reserve_tokens": snapshot.uncertainty_reserve_tokens,
        "effective_input_limit_tokens": snapshot.effective_input_limit_tokens,
    }
    logger.warning(
        "W2 uncertainty reserve active: budget_fingerprint=%s w1_fingerprint=%s "
        "uncertainty_reserve_tokens=%s effective_input_limit_tokens=%s",
        payload["budget_fingerprint"],
        payload["w1_fingerprint"],
        payload["uncertainty_reserve_tokens"],
        payload["effective_input_limit_tokens"],
    )
    try:
        agent_run_info.observer.add_message(
            "",
            ProcessType.OTHER,
            json.dumps(payload, ensure_ascii=False),
        )
    except Exception:
        logger.debug("Failed to emit W2 uncertainty reserve observer warning", exc_info=True)


def execute_adapter(info, *, run_scope=None):
    """Apply Core-neutral identity before constructing any Core resources."""
    from nexent.core.agents.contracts.identity import run_identity_scope
    from nexent.core.model_service.turn_usage import turn_usage_scope

    role = getattr(info, "run_role", "root")
    with run_identity_scope(role), turn_usage_scope(getattr(info, "turn_metrics", None), role):
        return _execute_adapter(info, run_scope=run_scope)


def _execute_adapter(info, *, run_scope=None):
    """Release an Adapter even when validation or preparation raises."""
    from nexent.core.agents.factory import AgentCoreFactory
    adapter = None
    phase = "configuration"
    try:
        with runtime_detail("agent.execution.initialize"):
            adapter = AgentCoreFactory.create(info)
            adapter.validate()
        phase = "preparation"
        adapter.prepare()
        phase = "execution"
        with run_scope if run_scope is not None else nullcontext():
            return adapter.run()
    except Exception as error:
        record = getattr(adapter, "record_failure", None)
        if callable(record):
            try:
                record(error, phase=phase)
            except Exception:
                logger.error("event=adapter_failure_reporting_failed phase=%s", phase)
        raise
    finally:
        try:
            if adapter is not None:
                adapter.close()
        finally:
            context = getattr(info, "local_tool_context", None)
            if context is not None:
                context.close()
