# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Authorize each source and assemble an ephemeral, version-scoped investigation."""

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
from management.services.evolution.trace_agent import analyze_trace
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


async def analyze(body, user, tenant):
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
            item.update(await analyze_trace(record, user, tenant, body.objective.strip(), body.mode, usage=item))
        except AppException:
            if len(body.sources) == 1:
                raise
            item["missing"] = ["source_unavailable"]
        except Exception as exc:
            # Never expose a provider response or one source's private context to another item.
            logger.warning("trace investigation failed: %s", type(exc).__name__)
            item["missing"] = ["analysis_failed"]
        items.append(item)
    return _report(items)
