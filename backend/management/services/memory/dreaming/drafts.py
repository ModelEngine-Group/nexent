# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Process and persist one Map or Reduce batch per scheduler lease."""

from contextlib import nullcontext
from datetime import datetime
from hashlib import md5

from plugins.memory.telemetry import memory_facts, memory_payload, memory_sample, memory_span, memory_text
from infrastructure.rdb.client import bound_ambient_session, get_db_session
from management.db.memory import dreaming as jobs, long_term, record
from nexent.memory.dreaming import DreamingMemoryUnit, build_user_memory_summary


class DraftInvalidated(RuntimeError):
    """The source evidence or published baseline changed during the run."""


def evidence_fingerprint(content: str) -> str:
    return md5(content.encode("utf-8"), usedforsecurity=False).hexdigest()


def plan(parent, batches, config, through):
    return {
        "parent_id": (parent or {}).get("version_id"),
        "window_end": through.isoformat(),
        "config": config,
        "batches": [
            [[int(unit.evidence_ids[0]), evidence_fingerprint(unit.content)] for unit in batch]
            for batch in batches
        ],
        "stage": 0,
        "position": 0,
        "width": 0,
    }


def _checked_sources(tenant_id, user_id, agent_id, items, authorize, *, for_share=False):
    expected = dict(items)
    sources = record.dreaming_source_fingerprints(
        tenant_id, user_id, agent_id, list(expected), for_share=for_share,
    )
    if {row.memory_id: row.fingerprint for row in sources} != expected:
        raise DraftInvalidated("short-term memory changed during Dreaming")
    authorize({row.agent_id for row in sources})


def _save_batch(run_id, state, content, evidence_ids, *, deadline=None):
    stage, position = state["stage"], state["position"]
    width = len(state["batches"]) if stage == 0 else (state["width"] + 1) // 2
    next_state = {**state, "position": position + 1}
    if next_state["position"] == width:
        next_state.update(stage=stage + 1, width=width, position=0)
    with (
        get_db_session() as session,
        bound_ambient_session(session),
        jobs.bounded_lock_wait(session, deadline) if deadline is not None else nullcontext(),
    ):
        if not jobs.save_draft_batch(run_id, stage, position, content, evidence_ids):
            return {"run_id": run_id, "status": "skipped", "reason": "draft_invalidated"}
        jobs.update_audit(run_id, {"draft": next_state})
        jobs.requeue(run_id)
    state.update(next_state)
    return {"run_id": run_id, "status": "queued"}


def defer_map_batch(run_id, state):
    """Keep source decisions deferred and let unrelated map results move forward."""
    return _save_batch(run_id, state, "", [])


def advance(*, run_id, tenant_id, user_id, agent_id, state, deadline, summarize, authorize,
            oversized):
    """Checkpoint a single operation, or activate the final reduced document atomically."""
    parent = long_term.get_active(tenant_id, "user", user_id)
    if (parent or {}).get("version_id") != state["parent_id"]:
        raise DraftInvalidated("published memory changed during Dreaming")

    stage, position = state["stage"], state["position"]
    batches = state["batches"]
    scoped_agent = None if agent_id == "__user__" else agent_id
    parent_units = []
    final = stage > 0 and state["width"] == 1
    if stage == 0:
        items = batches[position]
        expected = dict(items)
        records = record.list_memory_records(
            tenant_id, user_id=user_id, agent_id=scoped_agent, layer="agent", memory_type="short_term",
            status="active", memory_ids=list(expected), limit=None,
        )
        by_id = {row["memory_id"]: row for row in records}
        if {key: evidence_fingerprint(row["content"]) for key, row in by_id.items()} != expected:
            raise DraftInvalidated("short-term memory changed during Dreaming")
        authorize({row["agent_id"] for row in records})
        evidence_ids = list(expected)
        units = [DreamingMemoryUnit(
            unit_id=f"short-term:{key}", content=by_id[key]["content"], evidence_ids=[str(key)],
            is_new=True, source_turn_time=by_id[key].get("source_turn_time"),
        ) for key in evidence_ids]
    else:
        inputs = jobs.read_draft_batches(run_id, stage - 1, position * 2, 1 if final else 2)
        if not inputs or inputs[0]["position"] != position * 2:
            raise RuntimeError("Dreaming draft is missing a completed batch")
        units = [DreamingMemoryUnit(
            unit_id=f"draft:{stage - 1}:{row['position']}", content=row["content"],
            evidence_ids=[str(key) for key in row["evidence_ids"]], is_new=True, is_intermediate_summary=True,
        ) for row in inputs if row["evidence_ids"]]
        evidence_ids = [key for row in inputs for key in row["evidence_ids"]]
        if final and parent and parent["content"].strip():
            parent_units = [DreamingMemoryUnit(
                unit_id=f"long-term-version:{parent['version_id']}", content=parent["content"],
                evidence_ids=parent.get("evidence_ids") or [], strong_constraint=parent["source"] == "manual",
            )]

    if not evidence_ids:
        if not final:
            return _save_batch(run_id, state, "", [], deadline=deadline)
        with (
            get_db_session() as session,
            bound_ambient_session(session),
            jobs.bounded_lock_wait(session, deadline),
        ):
            if not jobs.lock_running_draft(run_id):
                raise DraftInvalidated("Dreaming history was cleared before completion")
            jobs.clear_draft_batches(run_id)
            jobs.finish_audit(
                run_id, status="completed", draft=None, reason="processing_deferred",
                evidence_through=datetime.fromisoformat(state["window_end"]),
                deferred_count=state["decision_count"],
            )
        return {"run_id": run_id, "status": "completed", "reason": "processing_deferred"}

    config = state["config"]
    with memory_span("memory.dreaming.summary_batch", **{
        "memory.dreaming_run_id": run_id, "memory.stage": stage,
        "memory.batch_position": position, "memory.evidence_count": len(evidence_ids),
    }) as span:
        if stage and len(units) == 1 and not parent_units:
            markdown = units[0].content
            outcome = None
        else:
            memory_payload(span, input_value={
                "prior": memory_sample(parent_units, lambda unit: memory_text(unit.content)),
                "evidence": memory_sample(units, lambda unit: memory_text(unit.content)),
            })
            outcome = build_user_memory_summary(
                parent_units=parent_units, new_units=units, summarizer=summarize,
                max_chars=config["long_term_max_chars"], max_attempts=config["summarization_max_attempts"],
                length_tolerance_percent=config["long_term_length_tolerance_percent"],
                prior_source=parent["source"] if parent_units else "none",
                run_id=run_id, agent_id=agent_id, deadline=deadline,
            )
            if (outcome.mechanical_truncation or outcome.omitted_evidence_ids
                    or (stage == 0 and len(units) == 1 and oversized(units[0].content)
                        and outcome.summarization_status == "mechanical_fallback")):
                raise TimeoutError("Dreaming could not fit this batch without losing evidence")
            markdown = outcome.markdown
            if outcome.summarization_status == "mechanical_fallback":
                state["fallback_used"] = True
            memory_facts(span, outcome=outcome.summarization_status, attempts=outcome.summarization_attempts)
            memory_payload(span, output_value={"markdown": memory_text(markdown)})

    if final:
        with jobs.try_scope_lock(tenant_id, user_id, "long-term:user") as acquired:
            if not acquired:
                raise TimeoutError("published memory is busy")
            with (
                memory_span("memory.dreaming.publish", **{
                    "memory.dreaming_run_id": run_id, "memory.evidence_count": len(evidence_ids),
                }) as publish_span,
                get_db_session() as session,
                bound_ambient_session(session),
                jobs.bounded_lock_wait(session, deadline),
            ):
                # History deletion locks/removes the audit before updating versions.
                if not jobs.lock_running_draft(run_id):
                    raise DraftInvalidated("Dreaming history was cleared before publication")
                included = set(evidence_ids)
                _checked_sources(
                    tenant_id, user_id, scoped_agent,
                    (item for batch in batches for item in batch if item[0] in included),
                    authorize, for_share=True,
                )
                fallback_used = state.get("fallback_used", False)
                status = outcome.summarization_status if outcome else (
                    "mechanical_fallback" if fallback_used else "summarized"
                )
                version = long_term.create_and_activate(
                    tenant_id=tenant_id, scope="user", subject_id=user_id, actor_user_id=user_id,
                    source="dreaming", dreaming_run_id=run_id, content=markdown,
                    expected_active_version_id=state["parent_id"],
                    evidence_ids=sorted(set((parent or {}).get("evidence_ids") or []) | set(map(str, evidence_ids))),
                    fallback_details={"used": fallback_used},
                    generation_audit={"status": status,
                                      "map_batches": len(batches), "reduce_levels": stage - 1},
                )
                if version is None:
                    raise DraftInvalidated("published memory changed during Dreaming")
                promoted = jobs.mark_draft_promoted(run_id, evidence_ids)
                jobs.clear_draft_batches(run_id)
                jobs.finish_audit(
                    run_id, status="completed", draft=None, reason=None,
                    evidence_through=datetime.fromisoformat(state["window_end"]),
                    published_version_id=version["version_id"], promoted_count=promoted,
                    deferred_count=state["decision_count"] - promoted,
                )
                memory_facts(publish_span, outcome="activated", version_id=version["version_id"],
                             parent_version_id=state["parent_id"], promoted_count=promoted)
        return {"run_id": run_id, "status": "completed", "version": version}

    return _save_batch(run_id, state, markdown, evidence_ids, deadline=deadline)
