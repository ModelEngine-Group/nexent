# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Authorize each source and assemble a version-scoped investigation."""

import logging
from collections import Counter
from typing import Literal
from uuid import UUID

from pydantic import Field, PositiveInt, model_validator

from contracts.constants.constants import MAX_CASES_PER_SET
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from contracts.reply_trace import ReplySource, StrictBody
from management.services.conversation.reply_trace import load_execution, load_reply_trace
from management.services.evolution.trace_agent import INVALID_CONCLUSIONS, _excerpt, analyze_trace
from nexent.core.concurrency import run_blocking

logger = logging.getLogger(__name__)


class Execution(StrictBody):
    conversation_id: PositiveInt
    trajectory_id: UUID


class Evaluation(StrictBody):
    agent_evaluation_id: PositiveInt
    agent_evaluation_case_id: PositiveInt


def source_type(source):
    if isinstance(source, Evaluation):
        return "evaluation"
    return "execution" if isinstance(source, Execution) else "reply"


class Analysis(StrictBody):
    sources: list[ReplySource | Execution | Evaluation] = Field(min_length=1, max_length=MAX_CASES_PER_SET)
    source_type: Literal["reply", "execution", "evaluation"] | None = None
    mode: Literal["auto", "deep"] = "auto"
    objective: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def check_scope(self):
        kinds = {source_type(s) for s in self.sources}
        if self.source_type and kinds != {self.source_type}:
            raise ValueError("source_type mismatch")
        if "evaluation" in kinds and (len(kinds) > 1 or len({s.agent_evaluation_id for s in self.sources}) != 1):
            raise ValueError("Select cases in one report")
        if self.mode == "deep" and (len(self.sources) != 1 or "evaluation" in kinds):
            raise ValueError("Deep analysis requires a single execution")
        self.sources = list({s.model_dump_json(): s for s in self.sources}.values())
        return self


def _prior_context(record):
    from infrastructure.rdb.client import get_db_session
    from management.db.conversation.trace_source import previous_turns

    with get_db_session() as session:
        return previous_turns(session, record)


def authorize_history(snapshot, user, tenant, *, submitting=False):
    """Recheck the original sources without rereading archive bodies or invoking a model."""
    from contracts.constants import environment
    from contracts.access.roles import has_any_role
    from infrastructure.rdb.client import get_db_session
    from management.db.conversation.trace_source import actor_roles, resolve_execution, resolve_source
    from management.db.evaluation.runs import get_agent_evaluation, get_agent_evaluation_case

    sources = Analysis.model_validate(snapshot["request"]).sources
    items = snapshot["report"]["items"]
    records = []

    def unavailable(item, exc):
        # One stale source must not prevent the rest of a batch from running.
        # Reading an existing report still requires authorization for every saved result.
        if not submitting or len(sources) == 1 or exc.http_status not in (404, 409):
            raise exc
        item["missing"] = ["source_unavailable"]
        return {}

    if isinstance(sources[0], Evaluation):
        run = get_agent_evaluation(sources[0].agent_evaluation_id, tenant)
        for source, item in zip(sources, items, strict=True):
            if "source_unavailable" not in item["missing"]:
                try:
                    case = get_agent_evaluation_case(source.agent_evaluation_case_id, tenant)
                    if case["agent_evaluation_id"] != source.agent_evaluation_id:
                        raise AppException(ErrorCode.COMMON_RESOURCE_NOT_FOUND)
                except AppException as exc:
                    case = unavailable(item, exc)
                records.append(case)
            else:
                records.append({})
        return run, records
    with get_db_session() as session:
        roles = actor_roles(session, user, tenant)
        if not environment.TRAJECTORY_READ_ENABLED or not has_any_role(roles, {"OPS", "SU"}):
            raise AppException(ErrorCode.COMMON_FORBIDDEN)
        for source, item in zip(sources, items, strict=True):
            if "source_unavailable" in item["missing"] and not item.get("segments"):
                records.append({})
                continue
            try:
                if isinstance(source, Execution):
                    record = resolve_execution(session, source.model_dump(mode="json"), tenant)
                else:
                    record = resolve_source(session, source.model_dump(), user, tenant, roles)
            except AppException as exc:
                record = unavailable(item, exc)
            records.append(record)
            if item.get("context_digest"):
                from management.db.conversation.trace_source import previous_turns
                from management.services.evolution.preflight import digest

                if digest(previous_turns(session, record)) != item["context_digest"]:
                    raise AppException(ErrorCode.AGENT_EVOLUTION_CONFLICT, details={"reason": "source_changed"})
    return None, records


async def _load(source, user, tenant):
    reader = load_execution if isinstance(source, Execution) else load_reply_trace
    return await run_blocking("trace-read", reader, source.model_dump(mode="json"), user, tenant,
                              lane="control-io", owner="management")


def _report(items):
    groups = {}
    kinds = Counter(i["source_type"] for i in items)
    counts = dict(replies=kinds["reply"], executions=kinds["execution"], cases=kinds["evaluation"])
    counts.update({s: sum(i["status"] == s for i in items) for s in ("failed", "insufficient_evidence")})
    for index, item in enumerate(items):
        for number, finding in enumerate(item["findings"]):
            finding["id"] = f"{index + 1}.{number + 1}"
            for ref in finding["evidence"]:
                key = (ref.get("agent_id"), ref.get("agent_version_no"), finding["cause"])
                group = groups.setdefault(key, dict(agent_id=key[0], agent_version_no=key[1], cause=key[2],
                                                    items=[], finding_ids=[], evidence={}))
                step = (ref.get("trajectory_id"), ref.get("node_id"), ref.get("agent_evaluation_case_id"))
                evidence = group["evidence"].setdefault(step, dict(reference=ref, items=[]))
                if index not in evidence["items"]:
                    evidence["items"].append(index)
                if index not in group["items"]:
                    group["items"].append(index)
                if finding["id"] not in group["finding_ids"]:
                    group["finding_ids"].append(finding["id"])
    for group in groups.values():
        group["evidence"] = list(group["evidence"].values())
        # A reply and its explicitly selected segment retain both links but count once.
        covered = {e["reference"]["trajectory_id"] for e in group["evidence"]
                   if any(items[i]["source_type"] == "reply" for i in e["items"])}
        group["affected"] = sum(items[i]["source"].get("trajectory_id") not in covered for i in group["items"])
        for status in ("failed", "insufficient_evidence"):
            group[status] = sum(
                item["status"] == status and any(
                    (segment.get("agent_id"), segment.get("agent_version_no")) == (group["agent_id"], group["agent_version_no"])
                    for segment in item["segments"] or [item]
                ) for item in items
            )
    result = dict(items=items, groups=list(groups.values()), counts=counts, method=items[0]["method"])
    if result["method"] == "trace_agent":
        result["model_calls"] = sum(i.get("model_calls", 0) for i in items)
    return result


async def analyze(body, user, tenant, *, progress=None):
    if isinstance(body.sources[0], Evaluation):
        from management.services.evolution.evaluation_diagnosis import analyze_cases

        return _report(await analyze_cases(body, tenant))
    items = []
    for source in body.sources:
        item = dict(source_type=source_type(source), source=source.model_dump(mode="json"), method="trace_agent",
                    status="failed", findings=[], missing=[], segments=[])
        try:
            record = await _load(source, user, tenant)
            if body.mode == "deep" and len(record["segments"]) != 1:
                raise AppException(ErrorCode.AGENT_EVOLUTION_INVALID, details={"reason": "single_execution_required"})
            item["segments"] = record["segments"]
            item["agent_name"] = record.get("agent_name")
            item["title"] = record.get("conversation_title") or record.get("agent_name")
            # An explicitly selected execution must not import other turns from its linked reply.
            if isinstance(source, ReplySource) and record.get("run_id"):
                from management.services.evolution.preflight import digest

                turns = await run_blocking("prior-turns", _prior_context, record, lane="control-io", owner="management")
                if turns:
                    record["prior_turns"] = turns
                    item["context_digest"] = digest(turns)
            item.update(await analyze_trace(record, user, tenant, body.objective.strip(), body.mode, usage=item))
            if isinstance(source, Execution) and item["findings"]:
                # The execution index has no message body. Keep only the redacted excerpts shown to diagnosis.
                item.update(question=_excerpt(record.get("question")), answer=_excerpt(record.get("answer")))
        except AppException:
            if len(body.sources) == 1:
                raise
            item["missing"] = ["source_unavailable"]
        except Exception as exc:
            # Never expose a provider response or one source's private context to another item.
            logger.warning("trace investigation failed: %s", type(exc).__name__)
            reason = str(exc) if isinstance(exc, ValueError) and str(exc) in INVALID_CONCLUSIONS else "analysis_failed"
            item["missing"] = [reason]
        items.append(item)
        if progress and len(items) < len(body.sources):
            await progress(len(items))
    return _report(items)
