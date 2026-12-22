# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Tenant-model Markdown summarizer for Dreaming user memory."""

from __future__ import annotations

import logging
import math
import time
from concurrent.futures import as_completed

from contracts.constants.constants import MODEL_CONFIG_MAPPING
from contracts.constants.environment import DREAMING_BATCH_EVIDENCE_TOKENS, PROVIDER_REQUEST_TIMEOUT_SECONDS
from nexent.core.agents.prompt.memory import compose_memory_prompt, format_dreaming_source, load_memory_template
from nexent.core.concurrency import ManagedTaskSpec, ThreadCapacityExceeded
from nexent.core.model_errors import ModelErrorCode, ModelInvocationTerminalError
from nexent.core.models import OpenAIModel
from nexent.core.models.retry import ModelRetryConfig
from nexent.core.utils.token_estimation import estimate_tokens_text
from nexent.memory.length import AGENT_MEMORY_TARGET_CHARS
from nexent.memory.dreaming import (
    DreamingSummarizationOutput,
    DreamingSummarizationRequest,
)
from nexent.memory.dreaming.version_builder import render_source_unit
from nexent.monitor import (
    AgentRunMetadata,
    agent_monitoring_context,
    set_monitoring_operation,
)
from management.thread_management import config_thread_manager
from contracts.model.names import (
    get_model_name_from_config,
)
from management.services.configuration.tenant.settings import (
    tenant_config_manager,
)
from management.services.monitoring.identity import resolve_monitoring_user_email

from .service import is_oversized_evidence

logger = logging.getLogger(__name__)

DREAMING_SUMMARIZATION_MAX_WORKERS = 3


def _load_prompt() -> dict:
    prompt = load_memory_template("memory_dreaming")
    if not isinstance(prompt, dict) or not prompt.get("system") or not prompt.get("user"):
        raise RuntimeError("Dreaming summary prompt is invalid")
    return prompt


def _parse_summary_envelope(value: object) -> str:
    """Extract one anchored, non-nested summary envelope."""
    raw = str(value or "")
    opening, closing = "<summary>", "</summary>"
    if raw.count(opening) != 1 or raw.count(closing) != 1:
        raise ValueError("summary envelope must occur exactly once")
    if not raw.startswith(opening) or not raw.endswith(closing):
        raise ValueError("content outside summary envelope")
    body = raw[len(opening) : -len(closing)]
    if not body.strip():
        raise ValueError("summary is empty")
    return body.strip()


class TenantDreamingSummarizer:
    """Summarize prior Markdown and promoted evidence with the tenant default LLM."""

    def __init__(self, tenant_id: str, user_id: str):
        config = tenant_config_manager.get_model_config(key=MODEL_CONFIG_MAPPING["llm"], tenant_id=tenant_id)
        if not config:
            raise RuntimeError("No tenant LLM is configured for Dreaming")
        self.tenant_id = tenant_id
        self.user_id = user_id
        context_tokens = config.get("context_window_tokens")
        if type(context_tokens) is not int or context_tokens <= 0:
            raise ValueError("Dreaming requires a combined model context window")
        self.max_summarization_input_chars = max(20_000, context_tokens * 3)
        self.prompt = _load_prompt()
        self.request_timeout = float(config.get("timeout_seconds") or PROVIDER_REQUEST_TIMEOUT_SECONDS)
        if not math.isfinite(self.request_timeout) or self.request_timeout <= 0:
            raise ValueError("Dreaming model timeout must be positive and finite")
        self.model = OpenAIModel(
            model_id=get_model_name_from_config(config), api_base=config.get("base_url", ""),
            api_key=config.get("api_key", ""), temperature=0.1, top_p=0.9,
            model_factory=config.get("model_factory"), ssl_verify=config.get("ssl_verify", True),
            display_name=config.get("display_name") or None, timeout_seconds=self.request_timeout,
            retry_config=ModelRetryConfig(max_attempts=1),
            concurrency_wait_timeout_seconds=self.request_timeout,
            stream=False,
        )

    def __call__(self, request: DreamingSummarizationRequest) -> DreamingSummarizationOutput:
        metadata = AgentRunMetadata(
            tenant_id=self.tenant_id, user_id=self.user_id,
            user_email=resolve_monitoring_user_email(self.user_id, self.tenant_id),
            agent_id=int(request.agent_id) if request.agent_id and request.agent_id.isdigit() else None,
            extra_metadata={"dreaming_run_id": request.run_id, "dreaming_attempt": request.attempt},
        )
        started = time.monotonic()
        with agent_monitoring_context(metadata):
            source = self._source_markdown(request)
            oversized = any(
                unit.is_new and not unit.is_intermediate_summary
                and is_oversized_evidence(unit.content, estimate_tokens_text(unit.content) + 24)
                for unit in request.units
            )
            if not oversized and len(source) <= self.max_summarization_input_chars:
                markdown, = self._generate_stage([source], request, "dreaming_summarization")
                return DreamingSummarizationOutput(
                    markdown=markdown,
                    metadata={"mode": "single", "input_chars": len(source), "duration_ms": int((time.monotonic() - started) * 1000)},
                )

            chunks = self._chunk_units(request, self.max_summarization_input_chars, split_oversized=oversized)
            map_request = request
            if oversized:
                map_request = request.model_copy(update={"max_chars": max(1, request.max_chars // len(chunks))})
            summaries = []
            for start in range(0, len(chunks), DREAMING_SUMMARIZATION_MAX_WORKERS):
                summaries.extend(self._generate_stage(
                    chunks[start:start + DREAMING_SUMMARIZATION_MAX_WORKERS],
                    map_request, "dreaming_summarization_map",
                ))
            reduce_source = "\n\n".join(
                format_dreaming_source("map_summary", {"index": i + 1, "content": value})
                for i, value in enumerate(summaries)
            )
            if oversized:
                # Keep all existing long-term memory available during the final merge.
                reduce_source = format_dreaming_source("source_full", {
                    "prior_source": request.prior_source,
                    "prior": request.prior_markdown.strip() or "(none)",
                    "evidence": reduce_source,
                })
            markdown, = self._generate_stage([reduce_source], request, "dreaming_summarization_reduce")
            return DreamingSummarizationOutput(
                markdown=markdown,
                metadata={"mode": "map_reduce", "input_chars": len(source), "chunk_count": len(chunks),
                          "duration_ms": int((time.monotonic() - started) * 1000)},
            )

    def _generate_stage(self, sources: list[str], request: DreamingSummarizationRequest, operation: str) -> list[str]:
        """Bound each model stage, including time spent waiting for a worker."""
        now = time.monotonic()
        deadline = now + self.request_timeout
        if request.deadline is not None:
            deadline = min(deadline, request.deadline)
        if now >= deadline:
            raise TimeoutError("Dreaming run expired before model dispatch")
        executions = {}
        summaries = [""] * len(sources)
        try:
            for index, source in enumerate(sources):
                execution = config_thread_manager.submit(
                    "dreaming-model-io",
                    ManagedTaskSpec(
                        task_name=operation, owner="config", run_id=request.run_id,
                        attempt_id=str(request.attempt), deadline_monotonic=deadline,
                    ),
                    self._generate, source, request, operation, index, deadline,
                )
                executions[execution.future] = (index, execution)
            for future in as_completed(executions, timeout=max(0, deadline - time.monotonic())):
                index, _ = executions[future]
                summaries[index] = future.result()
            if time.monotonic() >= deadline:
                raise TimeoutError("Dreaming model stage expired")
        except ThreadCapacityExceeded as exc:
            raise TimeoutError("Dreaming model lane is busy") from exc
        finally:
            for future, (_, execution) in executions.items():
                if not future.done():
                    config_thread_manager.cancel(
                        execution.execution_id, reason="Dreaming model stage ended",
                        wait_timeout=0, mark_stuck_on_timeout=False,
                    )
        return summaries

    @staticmethod
    def _source_markdown(request: DreamingSummarizationRequest) -> str:
        prior = request.prior_markdown.strip() or "(none)"
        return format_dreaming_source("source_full", {
            "prior_source": request.prior_source,
            "prior": prior,
            "evidence": request.new_evidence_markdown.strip(),
        })

    @staticmethod
    def _chunk_units(
        request: DreamingSummarizationRequest, limit: int, *, split_oversized: bool = False,
    ) -> list[str]:
        blocks = []
        if not split_oversized and request.prior_markdown.strip():
            blocks.append(format_dreaming_source("source_prior", {
                "prior_source": request.prior_source,
                "prior": request.prior_markdown.strip(),
            }))
        for unit in request.units:
            if not unit.is_new:
                continue
            parts = [unit.content]
            if split_oversized and not unit.is_intermediate_summary:
                part_size = min(limit, AGENT_MEMORY_TARGET_CHARS, max(1, DREAMING_BATCH_EVIDENCE_TOKENS - 24))
                parts = []
                start = 0
                while start < len(unit.content):
                    end = min(len(unit.content), start + part_size)
                    if end < len(unit.content):
                        boundary = max(unit.content.rfind(char, start + part_size // 2, end)
                                       for char in ("\n", " ", "。"))
                        if boundary != -1:
                            end = boundary + 1
                    parts.append(unit.content[start:end])
                    start = end
            blocks.extend(
                format_dreaming_source("source_evidence", {
                    "unit_id": unit.unit_id, "content": render_source_unit(unit.model_copy(update={"content": part})),
                })
                for part in parts
            )
        if split_oversized:
            return blocks
        if len(blocks) <= DREAMING_SUMMARIZATION_MAX_WORKERS:
            return blocks
        chunks: list[str] = []
        current = ""
        remaining_chars = sum(len(block) for block in blocks)
        for index, block in enumerate(blocks):
            candidate = f"{current}\n\n{block}".strip()
            remaining_slots = DREAMING_SUMMARIZATION_MAX_WORKERS - len(chunks)
            remaining_blocks = len(blocks) - index
            target = max(limit, (remaining_chars + remaining_slots - 1) // remaining_slots)
            if current and remaining_slots > 1 and len(candidate) > target and remaining_blocks >= remaining_slots:
                chunks.append(current)
                current = block
            else:
                current = candidate
            remaining_chars -= len(block)
        if current:
            chunks.append(current)
        return chunks

    def _generate(
        self, source: str, request: DreamingSummarizationRequest,
        operation: str, chunk_index: int, deadline: float,
    ) -> str:
        set_monitoring_operation(operation)
        prompt = compose_memory_prompt(
            "memory_dreaming", {
                "task_mode": {
                "dreaming_summarization": "single",
                "dreaming_summarization_map": "map",
                "dreaming_summarization_reduce": "reduce",
            }[operation],
                "max_chars": request.max_chars,
                "attempt": request.attempt,
                "validation_feedback": ", ".join(request.validation_feedback) or "none",
                "source": source,
            }, template_override=self.prompt,
        )
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Dreaming model request expired before dispatch")
        try:
            response = self.model([
                {"role": "system", "content": prompt.system},
                {"role": "user", "content": prompt.user},
            ], timeout=remaining, _retry_empty_response=False)
        except ModelInvocationTerminalError as exc:
            if exc.error_code == ModelErrorCode.TIMEOUT:
                raise TimeoutError("Dreaming model request timed out") from exc
            raise
        result = _parse_summary_envelope(response.content)
        logger.info("Dreaming summary operation=%s chunk=%s input_chars=%d output_chars=%d", operation, chunk_index, len(source), len(result))
        return result
