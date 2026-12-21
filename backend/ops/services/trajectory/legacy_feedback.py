# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Materialize historical message references without manufacturing AgentOS run IDs."""

import json
import re
from collections import Counter

from contracts.agentos import RUN_ID_PATTERN
from contracts.constants import environment as config

from infrastructure.trace.trajectory_reader import JSONReader
from infrastructure.trace.trajectory_store import business_id, uuid_string

from .archive import Archive
from .primitives import Budget, QueryError


class RunEvidence:
    """Consume only the trusted root identity while the verified OTLP stream is parsed."""

    def __init__(self, identity, run):
        self.identity = identity
        self.run = run
        self.run_id = None
        self._root_seen = False

    def observe(self, requests):
        for request in requests:
            for resource in request.get("resourceSpans", []):
                for scope in resource.get("scopeSpans", []):
                    for span in scope.get("spans", []):
                        items = span.get("attributes", [])
                        if not any(a.get("key") == "nexent.trajectory.root" and
                                   a.get("value", {}).get("boolValue") is True for a in items):
                            continue
                        self.run_id = None if self._root_seen else self._read_root(items)
                        self._root_seen = True
            yield request

    def _read_root(self, items):
        attrs = {a["key"]: a["value"].get("stringValue") for a in items}
        expected = {
            "openinference.span.kind": "AGENT",
            "tenant.id": self.identity.tenant_id,
            "nexent.owner_user_id": self.identity.owner_user_id,
            "conversation.id": self.identity.conversation_id,
            "nexent.trajectory_id": self.run["trajectory_id"],
            "nexent.turn_id": self.run.get("turn_id"),
        }
        if len(attrs) != len(items) or any(not v or attrs.get(k) != v for k, v in expected.items()):
            return None
        run_id = attrs.get("nexent.agent_run_id")
        if not isinstance(run_id, str) or not re.fullmatch(RUN_ID_PATTERN, run_id):
            return None
        try:
            metadata = json.loads(attrs.get("metadata") or "")
        except (ValueError, RecursionError):
            return None
        if (isinstance(metadata, dict) and metadata.get("is_debug") is False
                and metadata.get("tenant_id") == self.identity.tenant_id
                and str(metadata.get("conversation_id")) == self.identity.conversation_id
                and metadata.get("agentos_run_id") == run_id):
            return str(run_id)
        return None


def _read_run_ids(store, identity):
    """Manual backfill has no summary stream to reuse. Read outside the publication lock."""
    archive = Archive(store)
    row = {"tenant_id": identity.tenant_id, "user_id": identity.owner_user_id,
           "conversation_id": identity.conversation_id, "agent_id": identity.root_agent_id}
    budget = Budget(seconds=30, max_bytes=config.TRAJECTORY_SUMMARY_MAX_BYTES)
    verified = {}
    for run in (archive.manifest(row) or {}).get("runs", []):
        if run.get("source_message_id") is not None or archive.available(run) not in {"available", "partial"}:
            continue
        tid = run["trajectory_id"]
        try:
            with archive.opened(row, tid, budget) as (fd, _, confirmed):
                evidence = RunEvidence(identity, confirmed)
                reader = JSONReader(fd, confirmed["confirmed_bytes"], check=budget.check)
                for _ in evidence.observe(reader.requests()):
                    budget.check()
            if evidence.run_id:
                verified[tid] = (confirmed["confirmed_sha256"], evidence.run_id)
        except QueryError as error:
            if error.code not in {"trajectory_corrupt", "content_expired", "trajectory_not_found"}:
                raise
    return verified


def unique_receipts(runs, verified=None):
    """Reject ambiguous attempts before excluding expired or unpublished records."""
    counts = Counter(r.get("source_message_id") for r in runs if isinstance(r.get("source_message_id"), str))
    receipts = []
    for run in runs:
        try:
            tid = uuid_string(run.get("trajectory_id"))
            source = run.get("source_message_id")
            if source is not None:
                business_id(source)
        except ValueError:
            continue
        turn = run.get("turn_no")
        if (type(turn) is not int or not 0 < turn <= 2147483647
                or run.get("cleanup_reason") or run.get("publication_no") is None
                or run.get("capture_state") not in {"ready", "incomplete"}):
            continue
        if source is not None:
            if counts[source] == 1:
                receipts.append({"tid": tid, "turn_no": turn, "question_id": int(source)})
        elif verified and tid in verified:
            checksum, run_id = verified[tid]
            if checksum and checksum == run.get("confirmed_sha256"):
                receipts.append({"tid": tid, "turn_no": turn, "run_id": run_id})
    return receipts


def backfill_identity(store, repository, identity, *, apply, verified=None):
    """Pin the current manifest through the database transaction, just like summary publication."""
    if verified is None:
        verified = _read_run_ids(store, identity)
    with store._session(identity, read_only=not apply) as directory:
        receipts = unique_receipts(directory.read_json("meta.json")["runs"], verified)
        if not receipts:
            return 0
        return repository.link_legacy_replies(identity, receipts, apply=apply)
