# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Core-neutral accepted-response maintenance with transactional candidates."""
import json
import logging
from dataclasses import dataclass, field

from nexent.core.model_service.turn_usage import root_turn_metrics
from .bounded_summary import summarize_messages


logger = logging.getLogger("agent_context.runtime")


@dataclass(frozen=True)
class AgentHistoryBoundary:
    """Selected old CM history, independent of the actual model input material."""

    epoch: str
    items: tuple[tuple[str, str], ...]
    executions: tuple[str, ...] = field(default=(), repr=False)
    current: tuple[tuple[str, str], ...] = field(default=(), repr=False)


def summarize_history(manager, messages, model, cancelled, *, deadline=None):
    attempts = 0

    def generate(source_messages):
        nonlocal attempts
        attempts += 1
        return manager._llm.generate_summary(
            "", model, call_type="history_summary", retry_context_error=False, source_messages=source_messages,
        )

    return summarize_messages(messages, generate, cancelled=cancelled, deadline=deadline), attempts


def history_token_estimates(before, after):
    """Expose comparable token estimates for a history reduction."""
    if 0 <= after < before:
        return {"history_tokens_before": before, "history_tokens_after": after}
    return {}


def complete_agent_context(*, manager, response, model, cancelled, display=False, defer_to_next_turn=False,
                           completed_tool_results=()):
    """Summarize one accepted physical completion, only into a run-local view."""
    from nexent.core.model_service.contracts import AgentCompletionInput

    snapshot = getattr(response, "_agent_input", None)
    if cancelled():
        return None
    reason = None
    if not isinstance(snapshot, AgentCompletionInput):
        reason = "no_physical_input"
    else:
        boundary = snapshot.binding
        if not isinstance(boundary, AgentHistoryBoundary) or boundary.epoch != manager._agent_epoch:
            reason = "foreign_run"
        elif boundary.items != manager._selected_agent_history:
            reason = "history_boundary_changed"
    if reason:
        logger.info("event=context_run_local_skipped reason=%s", reason)
        return None
    key = (snapshot.request_id, snapshot.attempt)
    if key in manager._agent_completions:
        return None
    manager._agent_completions.add(key)
    usage = response.usage
    counts = (usage.input_tokens, usage.output_tokens)
    if usage.origin != "provider" or any(type(value) is not int or value < 0 for value in counts):
        logger.info("event=context_run_local_skipped reason=unknown_provider_usage")
        return None
    total = sum(counts)
    if manager.processing_mode != "adaptive_compact" or total < manager._compaction_trigger_threshold_tokens():
        return None
    if defer_to_next_turn:
        manager._defer_next_turn_summary = True
        return None
    manager._agent_triggered = True
    if not boundary.items:
        return None
    output = {"role": "assistant", "content": response.content_parts, "finish_reason": response.finish_reason,
              "tool_calls": [{"id": call.provider_call_id, "type": "function", "function": {
                  "name": call.name, "arguments": call.raw_arguments}} for call in response.tool_calls]}
    if response.refusal is not None:
        output["refusal"] = response.refusal
    source = json.loads(snapshot.semantic_json)

    display_fields = {"display_id": f"maintenance:{snapshot.request_id}:{snapshot.attempt}", "display_scope": "run"}
    adopted = False
    if display:
        manager._emit_history_summary_status("compacting", **display_fields)
    try:
        text, attempts = summarize_history(
            manager, [*source["messages"], output, *completed_tool_results], model, cancelled,
        )
        if cancelled() or not text:
            return None
        adopted = manager.adopt_agent_summary(boundary, text, snapshot.request_id)
        if not adopted:
            return None
    finally:
        if display and not adopted:
            manager._emit_history_summary_status("idle", **display_fields)
    manager._agent_summary_current = boundary.current
    metrics = root_turn_metrics()
    if metrics is not None or display:
        before = manager.estimate_reusable_context(manager._selected_recovery_items)
        after = manager.estimate_reusable_context([manager._agent_history])
        if metrics is not None:
            metrics.add_compaction(before, after)
        if display:
            manager._emit_history_summary_status("accepted", summary={"markdown": text}, **display_fields,
                                                 **history_token_estimates(before, after))
    logger.info("event=context_run_local_summary input=%s output=%s total=%s threshold=%s target=%s persist=disabled",
                counts[0], counts[1], total, manager._compaction_trigger_threshold_tokens(),
                manager._compaction_target_tokens())
    return {"phase": "run_local", "input_tokens": counts[0], "output_tokens": counts[1],
            "total_tokens": total, "attempts": attempts, "request_id": snapshot.request_id,
            "attempt": snapshot.attempt, "target_tokens": manager._compaction_target_tokens()}


def finish_agent_context(*, manager, run_context, current_items, final_output, model, cancelled):
    """Propose a whole completed turn; Management supplies its authoritative DB boundary."""
    from nexent.core.agents.context.models import ContextItemType, HistorySummaryContextItem

    metrics = root_turn_metrics()
    if metrics is not None and not cancelled():
        durable = tuple(run_context.items)
        tools = getattr(manager, "_metrics_tools", ())
        durable_ids = {item.id for item in durable}
        next_items = [*durable, *(item for item in current_items if item.id not in durable_ids and (
            item.type == ContextItemType.CURRENT_TASK or (
                item.type == ContextItemType.CURRENT_ACTION and (
                    item.content.get("execution_key") or any(
                        message.get("role") == "tool" or message.get("tool_calls")
                        for message in item.content.get("messages", ())
                    )
                )
            )
        ))]
        answer = {"role": "assistant", "content": final_output}
        metrics.update_context(used_tokens=manager.estimate_reusable_context(next_items, messages=[answer], tools=tools))

    if cancelled() or not manager._agent_triggered or manager._agent_checkpoint_finished:
        return None
    manager._agent_checkpoint_finished = True
    epoch = manager._agent_epoch
    history = [item for item in run_context.items if item.type in {
        ContextItemType.HISTORY_SUMMARY, ContextItemType.CONVERSATION_TURN}]
    base = manager._agent_history
    if any(type(item.content.get("assistant_message_id")) is not int
           or item.content["assistant_message_id"] <= 0 for item in history
           if item.type == ContextItemType.CONVERSATION_TURN):
        return None
    # A failed run-local summary cannot silently discard any old history.
    if history and (base is None or any(
            (item.id, manager._fingerprint(item.content)) not in manager._agent_covered for item in history)):
        return None
    covered = set(manager._agent_summary_current) if base is not None else set()
    tail_items = [item for item in current_items
                  if item.type not in {ContextItemType.SYSTEM, ContextItemType.HISTORY_SUMMARY,
                                       ContextItemType.CONVERSATION_TURN}
                  and (item.id, manager._fingerprint(item.content)) not in covered]
    messages = manager.build_context_messages(([base] if base is not None else []) + tail_items)
    final_message = {"role": "assistant", "content": final_output}
    if not messages or messages[-1] != final_message:
        messages.append(final_message)
    text, _ = summarize_history(manager, messages, model, cancelled)
    if (cancelled() or epoch != manager._agent_epoch or base is not manager._agent_history
            or not isinstance(text, str) or not text.strip()):
        return None
    checkpoint = next((item for item in history if item.type == ContextItemType.HISTORY_SUMMARY), None)
    tail_id = max((item.content.get("assistant_message_id", 0) for item in history
                   if item.type == ContextItemType.CONVERSATION_TURN), default=0)
    if checkpoint is not None:
        tail_id = max(tail_id, checkpoint.content.get("covered_through_message_id", 0))
    # Unsaved SDK history is not a Management persistence boundary.
    if history and tail_id <= 0:
        return None
    event = {"status": "accepted", "persist_status": "not_configured",
             "coverage_scope": "current_completed_turn", "summary": {"markdown": text.strip()},
             "display_in_next_turn": True,
             "history_tail_message_id": tail_id or None,
             "previous_summary_unit_id": checkpoint.content.get("unit_id") if checkpoint else None,
             "trigger": "completed_turn"}
    if metrics is not None:
        replacement = HistorySummaryContextItem(
            id="metrics:completed-turn", type=ContextItemType.HISTORY_SUMMARY, content={"summary": event["summary"]},
        )
        retained = [item for item in durable if item.type not in {
            ContextItemType.HISTORY_SUMMARY, ContextItemType.CONVERSATION_TURN,
        }]
        before = manager.estimate_reusable_context(next_items, messages=[answer], tools=tools)
        after = manager.estimate_reusable_context([*retained, replacement], tools=tools)
        metrics.update_context(checkpoint_used_tokens=after, checkpoint_before_tokens=before)
        event.update(history_token_estimates(before, after))
    logger.info("event=context_completed_turn_checkpoint tail_items=%s", len(tail_items))
    return event


def deferred_history_receipt(manager, cancelled):
    if manager._defer_next_turn_summary and not cancelled():
        return {"status": "deferred"}
    return None


def compact_deferred_history(manager, run_context, model):
    """Summarize the authorized history before the new turn's first model call."""
    from .models import ContextItemType

    boundary_id = manager.config.pending_history_summary_message_id
    if manager.processing_mode != "adaptive_compact":
        return
    turns = [item for item in run_context.items if item.type == ContextItemType.CONVERSATION_TURN]
    if (not turns or turns[-1].content.get("assistant_message_id") != boundary_id
            or any(type(item.content.get("assistant_message_id")) is not int
                   or item.content["assistant_message_id"] <= 0 for item in turns)):
        return
    checkpoint = next((item for item in run_context.items if item.type == ContextItemType.HISTORY_SUMMARY), None)
    items = ([checkpoint] if checkpoint is not None else []) + turns
    original = manager.build_context_messages(items)
    display = {"display_id": f"deferred:{boundary_id}", "display_scope": "turn_start"}
    stop = getattr(model, "stop_event", None)
    scope = getattr(getattr(model, "model", model), "scope", None)

    def cancelled():
        return bool((stop is not None and stop.is_set()) or (scope is not None and scope.cancelled))

    if cancelled():
        return
    manager._emit_history_summary_status("compacting", **display)
    adopted = False
    try:
        text, attempts = summarize_history(manager, original, model, cancelled)
        if not text or cancelled():
            return
        identity = tuple((item.id, manager._fingerprint(item.content)) for item in items)
        manager._selected_agent_history = identity
        adopted = manager.adopt_agent_summary(AgentHistoryBoundary(manager._agent_epoch, identity),
                                             text, f"deferred:{boundary_id}")
        if adopted:
            before = manager.estimate_reusable_context(items)
            after = manager.estimate_reusable_context([manager._agent_history])
            manager._emit_history_summary_status("accepted", **display, persist_status="not_configured",
                summary={"markdown": text}, covered_through_message_id=boundary_id,
                previous_summary_unit_id=checkpoint.content.get("unit_id") if checkpoint else None,
                compaction_attempts=attempts, trigger="deferred_completed_turn",
                **history_token_estimates(before, after))
    except Exception:
        logger.warning("event=context_deferred_history_failed", exc_info=True)
    finally:
        if not adopted:
            manager._emit_history_summary_status("idle", **display)
