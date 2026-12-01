# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Jiuwen's native compactor for a run-local view of authorized history."""

import asyncio
import logging
import re
from dataclasses import replace
from itertools import groupby
from types import SimpleNamespace

from opentelemetry import trace

from nexent.core.agents.context.models import ContextItem, ContextItemType
from nexent.core.agents.contracts.context import ContextItemInput
from nexent.core.concurrency.cancellation import RunTerminated


logger = logging.getLogger(__name__)
_EVIDENCE_MARK = re.compile(r"\[\[[a-z]+\d+\]\]|(?:https?|s3)://|^1\. Quote:", re.IGNORECASE)


class NativeHistoryWindow:
    """Compact one historical block without changing facts, checkpoints, or live actions."""

    def __init__(self, bridge):
        self.bridge = bridge
        self.attempted = False
        self.selected = None
        self.outcome = "not_triggered"

    def assemble(self, original, current, tools, raw_context, estimate):
        bridge = self.bridge
        manager = bridge.context_manager
        limit = manager.effective_input_limit_tokens
        raw_estimate = estimate
        if self.selected is None and not self.attempted and manager.processing_mode == "adaptive_compact":
            if estimate >= manager._compaction_trigger_threshold_tokens():
                self.attempted = True
                self.selected = self._compact(original)
        if self.selected is not None:
            candidate = manager.assemble_context_items(
                model=bridge.summary_model, current_items=current, tools=tools, run_context=self.selected,
            )
            candidate_estimate = bridge._estimate(candidate.messages, tools)
            if candidate_estimate < estimate:
                raw_context, estimate = candidate, candidate_estimate
                self.outcome = "compacted"
            else:
                self.outcome = "candidate_not_smaller"

        exceeded_limit = bool(limit and estimate > limit)
        self._observe("limit_exceeded" if exceeded_limit else self.outcome, raw_estimate, estimate)
        if exceeded_limit:
            from nexent.core.model_service.service import ModelServiceError

            from .errors import protocol_error

            raise ModelServiceError(protocol_error(
                "JIUWEN_CONTEXT_LIMIT", request_id=str(bridge.summary_model.model.run_id), lang=bridge.info.observer.lang,
            ))
        evidence = replace(
            raw_context.evidence, compaction_stop_reason=self.outcome, raw_token_estimate=raw_estimate,
            final_token_estimate=estimate, compression_attempted=self.attempted,
            compaction_attempts=int(self.attempted), history_compression_triggered=self.outcome == "compacted",
        )
        return replace(raw_context, evidence=evidence), estimate

    def _observe(self, outcome, raw_estimate, estimate):
        logger.info("event=jiuwen_native_context_view run_id=%s outcome=%s input_before=%s input_after=%s",
                    self.bridge.summary_model.model.run_id, outcome, raw_estimate, estimate)
        trace.get_current_span().add_event("nexent.context.native_view", {
            "nexent.context.outcome": outcome,
            "nexent.context.estimated_input_before": raw_estimate,
            "nexent.context.estimated_input_after": estimate,
        })

    def _compact(self, run_context):
        items = run_context.items
        turns = [item for item in items if item.type == ContextItemType.CONVERSATION_TURN]
        blocks = (
            list(group) for eligible, group in groupby(turns[:-1], key=self._can_compact) if eligible
        )
        block = max(blocks, default=[], key=lambda eligible: sum(item.token_estimate for item in eligible))
        if not block:
            self.outcome = "no_eligible_history"
            return None
        try:
            summary = asyncio.run(self._summarize(block))
        except RunTerminated:
            raise
        except Exception as exc:
            self.outcome = "summary_failed"
            logger.warning("event=jiuwen_native_context_failed reason=%s", type(exc).__name__)
            return None
        if self.bridge.scope.cancelled:
            raise RunTerminated()
        if not summary:
            self.outcome = "summary_unavailable"
            return None
        first, last = block[0], block[-1]
        replacement = ContextItem.from_input(ContextItemInput(
            id=f"jiuwen-native:{first.id}:{last.id}", type="conversation_turn",
            content={
                "user_message": "Earlier conversation turns (compressed history)",
                "assistant_final_answer": summary,
                "user_message_id": first.content["user_message_id"],
                "assistant_message_id": last.content["assistant_message_id"],
            },
            source=("jiuwen_native_context",),
            metadata={**first.metadata, "representation": "compact"},
        ))
        covered = {item.id for item in block}
        return replace(run_context, items=tuple(
            replacement if item is first else item for item in items
            if item is first or item.id not in covered
        ))

    @staticmethod
    def _can_compact(item):
        content = item.content
        return (
            item.source == ("conversation_history",) and content["assistant_message_id"] > 0
            and not content.get("attachments") and not content.get("execution_records")
            and not _EVIDENCE_MARK.search(content["user_message"])
            and not _EVIDENCE_MARK.search(content["assistant_final_answer"])
        )

    async def _summarize(self, block):
        from openjiuwen.core.context_engine import ContextEngine
        from openjiuwen.core.context_engine.processor.compressor.full_compact_processor import (
            FullCompactProcessor,
            FullCompactProcessorConfig,
        )
        from openjiuwen.core.context_engine.schema.config import ContextEngineConfig
        from openjiuwen.core.foundation.llm import AssistantMessage, UserMessage
        from openjiuwen.core.session.agent import Session

        bridge = self.bridge
        config = bridge.context_manager.config
        transport = _SummaryTransport(bridge)
        engine_config = ContextEngineConfig()
        engine = ContextEngine(engine_config)
        processor = FullCompactProcessorConfig(
            trigger_total_tokens=1, compression_call_max_tokens=config.max_summary_input_tokens,
            messages_to_keep=0, session_memory_enabled=False, reinject_recent_skills=0,
            summary_intro="[NEXENT_HISTORY_SUMMARY]",
        )
        # This isolated session is never run or saved by the Jiuwen Runner.
        context = await engine.create_context(session=Session(), processors=[(FullCompactProcessor.processor_type(), processor)])
        engine.rebind_context_model(engine_config, model=transport)
        messages = [
            message for item in block for message in (
                UserMessage(content=item.content["user_message"]),
                AssistantMessage(content=item.content["assistant_final_answer"]),
            )
        ]
        try:
            await context.add_messages(messages)
            # A provider error can yield Jiuwen's extractive fallback. Only a
            # successful ModelService response may replace the authorized view.
            if transport.succeeded:
                window = await context.get_context_window()
                prefix = processor.summary_intro + "\n\n"
                summaries = [
                    message.content.removeprefix(prefix).strip()
                    for message in window.context_messages
                    if message.role == "user" and isinstance(message.content, str) and message.content.startswith(prefix)
                ]
                if len(summaries) == 1:
                    return summaries[0]
            return None
        finally:
            await engine.clear_context()


class _SummaryTransport:
    """Route the native processor's auxiliary request through the saved model outlet."""

    def __init__(self, bridge):
        self.bridge = bridge
        self.succeeded = False

    async def invoke(self, *, messages, tools):
        bridge = self.bridge
        wire = [{"role": message.role, "content": message.content} for message in messages]
        limit = bridge.context_manager.effective_input_limit_tokens
        if limit and bridge._estimate(wire, []) > limit:
            return SimpleNamespace(content="", usage_metadata=None)
        response = bridge.summary_model(wire)
        if bridge.scope.cancelled:
            raise RunTerminated()
        self.succeeded = bool(response.content.strip())
        return SimpleNamespace(content=response.content, usage_metadata=None)
