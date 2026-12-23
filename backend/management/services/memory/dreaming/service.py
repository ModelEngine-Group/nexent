# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Backend orchestration for the SDK Dreaming algorithm."""

from __future__ import annotations

import logging
from itertools import islice
from time import monotonic
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from contracts.constants.environment import (
    DREAMING_BATCH_EVIDENCE_TOKENS,
    DREAMING_LONG_TERM_LENGTH_TOLERANCE_PERCENT,
    DREAMING_LONG_TERM_MAX_CHARS,
    DREAMING_SUMMARIZATION_MAX_ATTEMPTS,
    LIGHT_SLEEP_WINDOW_DAYS,
    MIN_PROMOTION_SCORE,
    MIN_RECALL_COUNT,
    MIN_UNIQUE_QUERIES,
)
from plugins.memory.telemetry import (
    TRACE_DETAIL_LIMIT, TRACE_PAYLOAD_ITEMS, memory_facts, memory_payload, memory_payload_enabled, memory_sample, memory_span, memory_text,
)
from infrastructure.rdb.client import bound_ambient_session, get_db_session
from infrastructure.system_configuration.runtime import get_config_snapshot
from management.db.memory import dreaming as memory_dreaming_db
from management.services.memory.dreaming import drafts
from management.db.memory import long_term as memory_long_term_db
from management.db.memory import record as memory_record_db
from management.db.memory import retrieval_hit as memory_retrieval_hit_db
from nexent.core.utils.token_estimation import estimate_tokens_text
from nexent.memory.length import AGENT_MEMORY_MAX_CHARS
from nexent.memory.dreaming import (
    DreamingThresholds,
    build_candidate,
    select_candidates,
    units_from_decisions,
)
from management.services.memory.access import (
    dreaming_allowed, memory_allowed_for_config, source_agent_allows_memory,
)
from management.services.configuration.user.memory import get_user_configs

logger = logging.getLogger("memory_dreaming_service")
USER_DREAMING_SCOPE = "__user__"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _trace_record(record):
    return {"id": record["memory_id"], "content": memory_text(record["content"])}


def _trace_candidate(candidate):
    return {"id": candidate.memory_id, "content": memory_text(candidate.content),
            "noise": candidate.noise, "tags": candidate.concept_tags[:TRACE_DETAIL_LIMIT]}


def _trace_stats(row):
    return {"id": row["memory_id"], "hits": row["hit_count"], "days": len(row["days"]),
            "grounded": row["grounded_count"], "queries": len(row["query_hashes"]),
            "score_sum": float(row["total_retrieval_score"])}


class DreamingRunError(RuntimeError):
    pass


class DreamingDisabledError(RuntimeError):
    """Policy changed before a Dreaming publication could be committed."""


def is_oversized_evidence(content: str, estimated_cost: int) -> bool:
    return len(content) > AGENT_MEMORY_MAX_CHARS or estimated_cost > DREAMING_BATCH_EVIDENCE_TOKENS


def _evidence_batches(units):
    batch = []
    tokens = 0
    oversized = []
    for unit in units:
        cost = estimate_tokens_text(unit.content) + 24
        if is_oversized_evidence(unit.content, cost):
            oversized.append(unit)
            continue
        if batch and tokens + cost > DREAMING_BATCH_EVIDENCE_TOKENS:
            yield batch
            batch, tokens = [], 0
        batch.append(unit)
        tokens += cost
    if batch:
        yield batch
    # Legacy records are compressed independently after ordinary batches.
    for unit in oversized:
        yield [unit]


class MemoryDreamingService:
    def __init__(self, summarizer: Any = None):
        self.summarizer = summarizer

    def _run_light(
        self, tenant_id: str, user_id: str, agent_id: str, window_days: int, records: List[dict],
        through: datetime | None = None,
    ) -> Dict[int, Dict[str, Any]]:
        stats = memory_retrieval_hit_db.aggregate_dreaming_stats(
            tenant_id,
            user_id,
            None if agent_id == USER_DREAMING_SCOPE else agent_id,
            since=(through or _utcnow()) - timedelta(days=max(1, window_days)),
            through=through,
            memory_ids=[int(record["memory_id"]) for record in records],
        )
        by_id = {int(item["memory_id"]): item for item in stats}
        for item in by_id.values():
            memory_record_db.update_memory_record(
                item["memory_id"],
                tenant_id,
                {
                    "recall_count": item["hit_count"],
                    "daily_count": len(item["days"]),
                    "grounded_count": item["grounded_count"],
                    "last_recalled_at": item["last_recalled_at"],
                    "query_hashes": sorted(item["query_hashes"]),
                    "recall_days": sorted(item["days"]),
                },
            )
            memory_record_db.apply_dreaming_phase(
                item["memory_id"], tenant_id, phase="light"
            )
        return by_id

    @staticmethod
    def _eligible_source_records(tenant_id, user_id, agent_id, evidence_window=None, pending_ids=()):
        records = memory_record_db.list_memory_records(
            tenant_id, user_id=user_id, agent_id=None if agent_id == USER_DREAMING_SCOPE else agent_id,
            layer="agent", memory_type="short_term", status="active", limit=None,
            **({"evidence_window": evidence_window, "pending_memory_ids": pending_ids} if evidence_window else {}),
        )
        config = get_user_configs(user_id)
        allowed = {}
        for record in records:
            source = str(record.get("agent_id") or "")
            if source not in allowed:
                allowed[source] = (
                    memory_allowed_for_config(config, source)
                    and source_agent_allows_memory(tenant_id, source)
                )
        return [record for record in records if allowed[str(record.get("agent_id") or "")]]

    def _run_rem(
        self, tenant_id: str, records: List[dict], stats: Dict[int, Dict[str, Any]],
    ) -> List[Any]:
        candidates = []
        for record in records:
            evidence = stats.get(int(record["memory_id"]), {})
            window_record = {
                **record,
                "recall_count": evidence.get("hit_count", 0),
                "daily_count": len(evidence.get("days", ())),
                "grounded_count": evidence.get("grounded_count", 0),
                "last_recalled_at": evidence.get("last_recalled_at"),
                "query_hashes": sorted(evidence.get("query_hashes", ())),
                "recall_days": sorted(evidence.get("days", ())),
            }
            if evidence:
                window_record["light_hits"] = int(record.get("light_hits") or 0) + 1
                window_record["last_light_at"] = _utcnow()
            candidate = build_candidate(
                window_record, float(evidence.get("total_retrieval_score") or 0),
            )
            memory_record_db.update_memory_record(
                candidate.memory_id,
                tenant_id,
                {"concept_tags": candidate.concept_tags},
            )
            if not candidate.noise:
                memory_record_db.apply_dreaming_phase(
                    candidate.memory_id, tenant_id, phase="rem"
                )
                candidate.rem_hits += 1
                candidate.last_rem_at = _utcnow()
            candidates.append(candidate)
        return candidates

    @staticmethod
    def _tenant_summarizer(tenant_id: str, user_id: str):
        instance = None

        def summarize(request):
            nonlocal instance
            if instance is None:
                from management.services.memory.dreaming.summarizer import TenantDreamingSummarizer

                instance = TenantDreamingSummarizer(tenant_id, user_id)
            return instance(request)

        return summarize

    def run(
        self,
        *,
        tenant_id: str,
        user_id: str,
        agent_id: str,
        window_days: int = LIGHT_SLEEP_WINDOW_DAYS,
        min_score: float = MIN_PROMOTION_SCORE,
        min_recall_count: int = MIN_RECALL_COUNT,
        min_unique_queries: int = MIN_UNIQUE_QUERIES,
        run_id: int,
        trigger_source: str = "manual",
    ) -> Dict[str, Any]:
        # Yield the scheduler slot within one lease interval, across all model stages and retries.
        if not tenant_id or not user_id or not agent_id:
            raise DreamingRunError("tenant_id, user_id and agent_id are required")
        snapshot = get_config_snapshot()
        deadline = monotonic() + float(
            snapshot.get("DREAMING_SCHEDULER_LEASE_SECONDS")
        )
        recency_half_life_days = int(snapshot.get("RECENCY_HALF_LIFE_DAYS"))
        with memory_span("memory.dreaming", **{
            "memory.dreaming_run_id": run_id, "memory.scope": agent_id,
            "memory.trigger_source": trigger_source,
        }) as run_span, memory_dreaming_db.try_scope_lock(tenant_id, user_id, agent_id) as acquired:
            if not acquired:
                memory_facts(run_span, outcome="lock_busy")
                status = memory_dreaming_db.requeue(run_id, retry_reason="lock_busy")
                return {"run_id": run_id, "status": status, "reason": "lock_busy"}
            state = None
            try:
                current = memory_dreaming_db.read_run_state(run_id)
                if current is None or current[0] != "running":
                    memory_facts(run_span, outcome="run_not_running")
                    return {"run_id": run_id, "status": "skipped", "reason": "run_not_running"}
                state = current[1]
                if not dreaming_allowed(tenant_id, user_id):
                    raise DreamingDisabledError
                if state:
                    def authorize(source_ids):
                        config = get_user_configs(user_id)
                        if not dreaming_allowed(tenant_id, user_id) or any(
                            not memory_allowed_for_config(config, source)
                            or not source_agent_allows_memory(tenant_id, source)
                            for source in source_ids
                        ):
                            raise DreamingDisabledError

                    return drafts.advance(
                        run_id=run_id, tenant_id=tenant_id, user_id=user_id, agent_id=agent_id,
                        state=state, deadline=deadline, authorize=authorize,
                        summarize=self.summarizer or self._tenant_summarizer(tenant_id, user_id),
                        task_created_at=current[2],
                        oversized=lambda content: is_oversized_evidence(content, estimate_tokens_text(content) + 24),
                    )
                if memory_dreaming_db.has_other_draft(tenant_id, user_id, agent_id, run_id):
                    memory_dreaming_db.requeue(run_id)
                    return {"run_id": run_id, "status": "queued", "reason": "scope_has_draft"}
                with memory_span("memory.dreaming.evidence_window") as evidence_span:
                    prior_boundary, pending_ids = memory_dreaming_db.read_evidence_checkpoint(tenant_id, user_id, agent_id)
                    through = memory_dreaming_db.read_evidence_cutoff(
                        tenant_id, user_id, deadline=deadline,
                    )
                    since = through - timedelta(days=7)
                    if prior_boundary is not None:
                        since = max(since, prior_boundary)
                    memory_payload(evidence_span, input_value={"scope": agent_id, "since": since.isoformat(),
                                   "through_exclusive": through.isoformat(),
                                   "pending_ids": memory_sample(sorted(pending_ids), int)})
                    records = self._eligible_source_records(tenant_id, user_id, agent_id, (since, through), pending_ids)
                    if memory_payload_enabled(evidence_span):
                        memory_payload(evidence_span, output_value={"candidates": memory_sample(records, _trace_record)})
                    memory_facts(
                        evidence_span, since_utc=since.isoformat(), through_utc=through.isoformat(),
                        previous_checkpoint_utc=prior_boundary.isoformat() if prior_boundary else None,
                        candidate_count=len(records), pending_count=len(pending_ids),
                        candidate_ids=[int(r["memory_id"]) for r in records[:TRACE_DETAIL_LIMIT]],
                    )
                with memory_span("memory.dreaming.light") as light_span:
                    if memory_payload_enabled(light_span):
                        memory_payload(light_span, input_value={"window_days": window_days,
                                       "candidates": memory_sample(records, _trace_record)})
                    stats = self._run_light(tenant_id, user_id, agent_id, window_days, records, through)
                    if memory_payload_enabled(light_span):
                        sample = list(islice(stats.values(), TRACE_PAYLOAD_ITEMS))
                        memory_payload(light_span, output_value={"count": len(stats),
                                       "sample": [_trace_stats(row) for row in sample],
                                       "sampled": len(stats) > len(sample)})
                    memory_facts(light_span, stats_since_utc=(through - timedelta(days=max(1, window_days))).isoformat(),
                                 recalled_records=len(stats), recall_hits=sum(r["hit_count"] for r in stats.values()),
                                 grounded_hits=sum(r["grounded_count"] for r in stats.values()))
                    if light_span is not None and light_span.is_recording():
                        for row in islice(stats.values(), TRACE_DETAIL_LIMIT):
                            light_span.add_event("memory.recall_stats", {
                                "memory.record_id": row["memory_id"], "memory.recall_hits": row["hit_count"],
                                "memory.recall_days": len(row["days"]), "memory.grounded_hits": row["grounded_count"],
                                "memory.unique_queries": len(row["query_hashes"]),
                                "memory.retrieval_score_sum": row["total_retrieval_score"],
                            })
                memory_dreaming_db.update_audit(
                    run_id,
                    {"current_phase": "rem", "light_count": len(stats)},
                )
                with memory_span("memory.dreaming.rem") as rem_span:
                    if memory_payload_enabled(rem_span):
                        memory_payload(rem_span, input_value={"candidates": memory_sample(records, _trace_record)})
                    candidates = self._run_rem(tenant_id, records, stats)
                    if memory_payload_enabled(rem_span):
                        memory_payload(rem_span, output_value={"classified": memory_sample(candidates, _trace_candidate)})
                    memory_facts(rem_span, candidate_count=len(candidates),
                                 noise_count=sum(c.noise for c in candidates))
                    if rem_span is not None and rem_span.is_recording():
                        for candidate in candidates[:TRACE_DETAIL_LIMIT]:
                            rem_span.add_event("memory.candidate", {
                                "memory.record_id": candidate.memory_id,
                                "memory.noise": candidate.noise,
                                "memory.concept_count": len(candidate.concept_tags),
                            })
                memory_dreaming_db.update_audit(
                    run_id,
                    {"current_phase": "deep", "rem_count": len(candidates)},
                )
                user_thresholds = memory_dreaming_db.get_thresholds(
                    tenant_id, user_id, agent_id
                )
                effective_min_score = min_score
                effective_min_recall = min_recall_count
                effective_min_queries = min_unique_queries
                effective_long_term_max_chars = DREAMING_LONG_TERM_MAX_CHARS
                effective_length_tolerance = DREAMING_LONG_TERM_LENGTH_TOLERANCE_PERCENT
                effective_summarization_max_attempts = DREAMING_SUMMARIZATION_MAX_ATTEMPTS
                if user_thresholds:
                    if user_thresholds.get("min_score") is not None:
                        effective_min_score = user_thresholds["min_score"]
                    if user_thresholds.get("min_recall_count") is not None:
                        effective_min_recall = user_thresholds["min_recall_count"]
                    if user_thresholds.get("min_unique_queries") is not None:
                        effective_min_queries = user_thresholds["min_unique_queries"]
                    if user_thresholds.get("long_term_max_chars") is not None:
                        effective_long_term_max_chars = user_thresholds["long_term_max_chars"]
                    if user_thresholds.get("long_term_length_tolerance_percent") is not None:
                        effective_length_tolerance = user_thresholds["long_term_length_tolerance_percent"]
                    if user_thresholds.get("summarization_max_attempts") is not None:
                        effective_summarization_max_attempts = user_thresholds["summarization_max_attempts"]

                with memory_span("memory.dreaming.deep") as deep_span:
                    if memory_payload_enabled(deep_span):
                        memory_payload(deep_span, input_value={"min_score": effective_min_score,
                                       "min_signals": effective_min_recall, "min_diversity": effective_min_queries,
                                       "candidates": memory_sample(candidates, _trace_candidate)})
                    decisions = select_candidates(
                        candidates,
                        thresholds=DreamingThresholds(
                            min_score=effective_min_score,
                            min_recall_count=effective_min_recall,
                            min_unique_queries=effective_min_queries,
                        ),
                        recency_half_life_days=recency_half_life_days,
                    )
                    memory_facts(
                        deep_span, min_score=effective_min_score, min_signals=effective_min_recall,
                        min_query_diversity=effective_min_queries, candidate_count=len(decisions),
                        eligible_count=sum(d.promote for d in decisions),
                    )
                    if memory_payload_enabled(deep_span):
                        memory_payload(deep_span, output_value={
                            "eligible": memory_sample([d for d in decisions if d.promote], lambda d: {
                                **_trace_candidate(d.candidate), "score": d.score, "reason": d.reason,
                            }),
                            "excluded": memory_sample([d for d in decisions if not d.promote], lambda d: {
                                **_trace_candidate(d.candidate), "score": d.score, "reason": d.reason,
                            }),
                        })
                    if deep_span is not None and deep_span.is_recording():
                        for decision in decisions[:TRACE_DETAIL_LIMIT]:
                            candidate = decision.candidate
                            deep_span.add_event("memory.decision", {
                                "memory.record_id": candidate.memory_id, "memory.score": decision.score,
                                "memory.reason": decision.reason, "memory.recall_hits": candidate.recall_count,
                                "memory.recall_days": candidate.daily_count,
                                **{f"memory.{k}": v for k, v in decision.metrics.model_dump().items()},
                            })
                memory_dreaming_db.update_audit(
                    run_id, {"current_phase": "summarization"}
                )
                config_snapshot = {
                    "window_days": window_days,
                    "min_score": effective_min_score,
                    "min_recall_count": effective_min_recall,
                    "min_unique_queries": effective_min_queries,
                    "long_term_max_chars": effective_long_term_max_chars,
                    "long_term_length_tolerance_percent": effective_length_tolerance,
                    "summarization_max_attempts": effective_summarization_max_attempts,
                }
                logger.info("event=dreaming_thresholds run_id=%s parameters=%s", run_id, config_snapshot)
                for decision in decisions:
                    if decision.candidate.memory_id in pending_ids and not decision.candidate.noise:
                        decision.promote = True
                        decision.reason = "eligible"
                eligible = any(decision.promote for decision in decisions)
                parent = memory_long_term_db.get_active(tenant_id, "user", user_id) if eligible else None
                units = units_from_decisions(decisions, excluded_evidence_ids=set((parent or {}).get("evidence_ids") or []))
                selected = {int(unit.evidence_ids[0]) for unit in units}
                results = [{
                    "memory_id": d.candidate.memory_id, "score": d.score,
                    "noise": d.candidate.noise, "signal_count": d.metrics.signal_count,
                    "context_diversity": d.metrics.context_diversity,
                    "evidence_ids": [str(d.candidate.memory_id)], "event": "DEFER",
                    "reason": "processing_deferred" if d.candidate.memory_id in selected
                              else "already_consolidated" if d.promote else d.reason,
                    "archive_suggested": d.archive_suggested,
                } for d in decisions]
                reason = (
                    "draft_planned" if units else "no_new_evidence" if eligible
                    else "no_eligible_candidates" if candidates else "no_candidates"
                )
                if memory_payload_enabled(run_span):
                    memory_payload(run_span, input_value={"scope": agent_id, "trigger": trigger_source},
                                   output_value={"outcome": reason, "decisions": memory_sample(results, lambda item: {
                                       "id": item["memory_id"], "event": item["event"],
                                       "reason": item["reason"], "score": item["score"],
                                   })})
                memory_facts(run_span, outcome=reason, decision_count=len(results), deferred_count=len(results))
                if run_span is not None and run_span.is_recording():
                    for decision in results[:TRACE_DETAIL_LIMIT]:
                        run_span.add_event("memory.result", {
                            "memory.record_id": decision["memory_id"], "memory.outcome": decision["event"],
                            "memory.reason": decision["reason"],
                        })
                if units:
                    units.sort(key=lambda unit: int(unit.evidence_ids[0]) not in pending_ids)
                    state = drafts.plan(parent, _evidence_batches(units), config_snapshot, through)
                    state["decision_count"] = len(results)
                    with get_db_session() as session, bound_ambient_session(session):
                        memory_dreaming_db.update_audit(run_id, {"draft": state, "decisions": results})
                        memory_dreaming_db.requeue(run_id)
                    return {"run_id": run_id, "status": "queued"}

                memory_dreaming_db.finish_audit(
                    run_id, status="completed", evidence_through=through, reason=reason,
                    deferred_count=len(results), decisions=results,
                )
                return {"run_id": run_id, "status": "completed", "reason": reason}
            except TimeoutError as exc:
                reason = "timeline_busy" if not state and isinstance(exc, memory_dreaming_db.DreamingCutoffBusy) else "batch_timeout"
                with get_db_session() as session, bound_ambient_session(session):
                    status = memory_dreaming_db.requeue(run_id, retry_reason=reason, retries=2 if state else 6)
                    if status == "failed":
                        if state and state["stage"] == 0:
                            memory_facts(run_span, outcome="map_batch_deferred")
                            return drafts.defer_map_batch(run_id, state)
                        memory_dreaming_db.discard_draft(run_id, status="failed", reason=reason)
                memory_facts(run_span, outcome=reason, status=status)
                return {"run_id": run_id, "status": status, "reason": reason}
            except drafts.DraftInvalidated as exc:
                memory_dreaming_db.discard_draft(run_id, status="skipped", reason="draft_invalidated")
                memory_facts(run_span, outcome="draft_invalidated")
                logger.info("Dreaming draft invalidated: run_id=%s reason=%s", run_id, exc)
                return {"run_id": run_id, "status": "skipped", "reason": "draft_invalidated"}
            except DreamingDisabledError:
                memory_facts(run_span, outcome="memory_disabled")
                memory_dreaming_db.discard_draft(run_id, status="skipped", reason="memory_disabled")
                return {"run_id": run_id, "status": "skipped", "reason": "memory_disabled"}
            except Exception as exc:
                logger.exception(
                    "Dreaming failed for tenant=%s user=%s agent=%s run=%s",
                    tenant_id,
                    user_id,
                    agent_id,
                    run_id,
                )
                error = f"{type(exc).__name__}: Dreaming phase failed"
                memory_dreaming_db.discard_draft(run_id, status="failed", error=error)
                raise DreamingRunError(error) from exc

    def list_audits(
        self,
        tenant_id: str,
        user_id: str,
        *,
        agent_id: Optional[str] = None,
        run_id: Optional[int] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        return memory_dreaming_db.list_audits(
            tenant_id,
            user_id,
            agent_id=agent_id,
            run_id=run_id,
            limit=limit,
        )

_service: Optional[MemoryDreamingService] = None


def get_memory_dreaming_service() -> MemoryDreamingService:
    global _service
    if _service is None:
        _service = MemoryDreamingService()
    return _service
