# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Reconcile durable manifests with the small PG execution projection."""

import logging

from contracts.constants import environment as config
from nexent.monitor.trajectory.io import TrajectoryCorrupt
from nexent.monitor.trajectory.reader import JSONReader
from nexent.monitor.trajectory.store import parse_time

from .archive import Archive
from .legacy_feedback import RunEvidence, backfill_identity
from .nodes import build_nodes
from .primitives import Budget, QueryError, finite_number
from .step_index import StepCollector

logger = logging.getLogger(__name__)


def model_names(nodes):
    values = sorted(
        {n["model"] for n in nodes if n["kind"] == "model" and n.get("model")}
    )
    if len(values) > 1000 or any(len(v) > 100 for v in values):
        raise ValueError("Trajectory model name projection exceeds its storage limit")
    return values


def manifest_runs(meta):
    """Retain the last expired fact after the manifest prunes its run tombstone."""
    runs = list(meta["runs"])
    latest = meta.get("latest_execution")
    if (
        latest
        and (latest.get("cleanup_reason") or latest["capture_state"] == "expired")
        and all(r["trajectory_id"] != latest["trajectory_id"] for r in runs)
    ):
        runs.append(latest)
    return runs


def model_ttft_samples(nodes):
    """Preserve every valid model sample, including zero and repeated timings."""
    return [
        value for node in nodes if node["kind"] == "model"
        and (value := finite_number(node.get("ttft_ms"))) is not None
    ]


def execution_values(conversation_id, run, nodes=(), root=None):
    state = run["capture_state"]
    status = (
        "expired"
        if state == "expired" or run.get("cleanup_reason")
        else "corrupt"
        if state == "corrupt"
        else "unarchived"
        if run.get("publication_no") is None
        else "partial"
        if state != "ready"
        else "success"
        if run["business_status"] == "completed"
        else "cancelled"
        if run["business_status"] == "cancelled"
        else "error"
    )
    root_node = next((n for n in nodes if n["id"] == root), {})
    models = [n for n in nodes if n["kind"] == "model"]
    tokens = {}
    for key in ("input", "output", "total"):
        values = [
            finite_number((n.get("usage") or {}).get(key), integer=True) for n in models
        ]
        tokens[key + "_tokens"] = (
            sum(values) if values and all(v is not None for v in values) else None
        )
    version = root_node.get("agent_version_no", run.get("root_agent_version_no"))
    if type(version) is not int or not 0 <= version <= 2147483647:
        version = None
    return {
        "trajectory_id": run["trajectory_id"],
        "conversation_id": int(conversation_id),
        "turn_no": run["turn_no"],
        "agent_id": int(run["root_agent_id"]) if run.get("root_agent_id") else None,
        "agent_version_no": version,
        "models": model_names(nodes),
        "status": status,
        "execution_status": run.get("business_status"),
        "capture_status": "expired" if status == "expired" else state,
        "publication_no": run.get("publication_no"),
        "confirmed_sha256": run.get("confirmed_sha256"),
        "started_at": parse_time(run["started_at"]) if run.get("started_at") else None,
        "finished_at": parse_time(run["finished_at"])
        if run.get("finished_at")
        else None,
        "duration_ms": root_node.get("duration_ms"),
        "ttft_samples": model_ttft_samples(models) if status in {"success", "error", "cancelled", "partial"} else None,
        **tokens,
    }


class Projector:
    def __init__(self, store, repository, *, step_worker=None):
        self.store, self.repository = store, repository
        self.step_worker = step_worker
        self.archive = Archive(store)
        from .cache import ByteCache

        self._versions = ByteCache(16 * 1024 * 1024, ttl=3600)

    def sync(self, identity, check=lambda: None, *, trajectory_id=None):
        meta = self.store.manifest(identity)
        runs = manifest_runs(meta)
        if trajectory_id is not None:
            runs = [
                run for run in runs
                if run["trajectory_id"] == trajectory_id and run.get("publication_no") is not None
            ]
            if not runs:
                return []
        expired = [
            r["trajectory_id"]
            for r in runs
            if r.get("cleanup_reason") or r["capture_state"] == "expired"
        ]
        self.repository.expire(identity, expired)
        budget = Budget(seconds=30, max_bytes=config.TRAJECTORY_SUMMARY_MAX_BYTES)
        samples = []
        verified = {}
        indexed = {}
        if self.step_worker and runs:
            try:
                indexed = self.repository.indexed_steps(identity, [r["trajectory_id"] for r in runs])
            except Exception as error:  # noqa: BLE001 - A step index outage must not block summaries.
                logger.warning("trajectory.step_status_unavailable exception_type=%s", type(error).__name__)
        for run in runs:
            check()
            availability = self.archive.available(run)
            key = (
                run["trajectory_id"],
                run.get("confirmed_sha256"),
                run["capture_state"],
                run.get("publication_no"),
                availability,
            )
            if run.get("source_message_id") is None:
                key = (*key, identity, run.get("turn_id"))
            needs_steps = (
                self.step_worker is not None
                and availability in {"available", "partial"}
                and indexed.get(run["trajectory_id"]) != (run.get("publication_no"), run.get("confirmed_sha256"))
            )
            cached = None if needs_steps else self._versions.get(key)
            if cached is not None:
                if isinstance(cached, str):
                    verified[run["trajectory_id"]] = (run["confirmed_sha256"], cached)
                continue
            evidence = RunEvidence(identity, run)
            collector = StepCollector(run) if needs_steps else None
            nodes, root = (), None
            corrupt, complete = False, True
            if availability in {"available", "partial"}:
                row = {
                    "tenant_id": identity.tenant_id,
                    "user_id": identity.owner_user_id,
                    "conversation_id": identity.conversation_id,
                    "agent_id": identity.root_agent_id,
                }
                corrupt = False
                complete = False
                try:
                    with self.archive.opened(row, run["trajectory_id"], budget) as (
                        fd,
                        _,
                        confirmed,
                    ):
                        budget.check(size=confirmed["confirmed_bytes"])
                        requests = JSONReader(fd, confirmed["confirmed_bytes"], check=budget.check).requests()
                        if run.get("source_message_id") is None:
                            requests = evidence.observe(requests)
                        nodes, root, coverage = build_nodes(
                            requests,
                            conversation_id=identity.conversation_id,
                            complete=confirmed["capture_state"] == "ready",
                            check=budget.check,
                            defer_previews=True,
                            archived_bodies="body_blocks" in confirmed,
                            on_original=collector,
                        )
                    complete = bool(coverage.get("complete"))
                except QueryError as error:
                    if error.code not in {"trajectory_corrupt", "content_expired"}:
                        raise
                    corrupt = error.code == "trajectory_corrupt"
                except (
                    TrajectoryCorrupt,
                    KeyError,
                    TypeError,
                    ValueError,
                    UnicodeError,
                    RecursionError,
                ):
                    corrupt = True
            # Recheck the current manifest under the same conversation lock used by
            # cleanup; a delayed parser must never republish a removed execution.
            with self.store._session(identity) as directory:
                current = next(
                    (
                        r
                        for r in manifest_runs(directory.read_json("meta.json"))
                        if r["trajectory_id"] == run["trajectory_id"]
                    ),
                    None,
                )
                if current is None:
                    continue
                if (
                    current.get("confirmed_sha256") != run.get("confirmed_sha256")
                    or current.get("publication_no") != run.get("publication_no")
                ):
                    continue
                values = execution_values(
                    identity.conversation_id, current, nodes, root
                )
                if corrupt and values["status"] != "expired":
                    values["status"] = "corrupt"
                    values["capture_status"] = "corrupt"
                    values["ttft_samples"] = None
                elif not complete and values["status"] in {"success", "error", "cancelled"}:
                    values["status"] = "partial"
                    values["capture_status"] = "incomplete"
                self.repository.sync(identity, values)
                samples.extend(values["ttft_samples"] or [])
            if collector and values["status"] in {"success", "error", "cancelled", "partial"}:
                self.step_worker.submit(identity, current, collector.rows)
            run_id = evidence.run_id if not corrupt and values["status"] in {"success", "partial"} else None
            if run_id:
                verified[run["trajectory_id"]] = (run["confirmed_sha256"], run_id)
            self._versions.put(key, run_id or True, 512)
        # The periodic full scan also covers archives projected before reply links existed.
        # An unchanged manifest needs no extra database work until the bounded cache expires.
        if trajectory_id is None and (verified or any(run.get("source_message_id") for run in runs)):
            key = ("legacy-links", identity, meta.get("revision"))
            if self._versions.get(key) is None:
                check()
                backfill_identity(self.store, self.repository, identity, apply=True, verified=verified)
                self._versions.put(key, True, 512)
        return samples
