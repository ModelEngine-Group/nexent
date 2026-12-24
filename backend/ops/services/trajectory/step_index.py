# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Capture only original business identifiers and comparison facts for step search."""

import logging
import re
import threading
from collections import deque
from dataclasses import dataclass

from contracts.constants import environment as config
from nexent.monitor.trajectory.io import TrajectoryCorrupt
from nexent.monitor.trajectory.reader import Text
from nexent.monitor.trajectory.store import CaptureIdentity, business_id, parse_time

logger = logging.getLogger(__name__)


def _identifier(value, limit=128):
    if value is None:
        return None
    if isinstance(value, Text) and len(value) != value.char_count:
        raise ValueError("Truncated step identifier")
    if not isinstance(value, str) and type(value) is not int:
        raise ValueError("Invalid step identifier type")
    text = str(value)
    # Never turn an accidental URL, absolute path, or request header into searchable metadata.
    if (
        not text.strip()
        or not text.isprintable()
        or len(text) > limit
        or "://" in text
        or re.match(
            r"^\s*(?:[/\\]|[a-z]:[/\\]|[.~]{1,2}/|bearer\s|basic\s|authorization:|cookie:|[\[{])", text, re.IGNORECASE
        )
    ):
        raise ValueError("Invalid step identifier")
    return text


def _operation(node, root_id, run):
    facts = node["_facts"]
    agent, version = facts["agent_id"], facts["agent_version_no"]
    if root_id and facts["agent_node_id"] == root_id:
        captured_id = run.get("root_agent_id")
        if captured_id and agent is not None and str(agent) != str(captured_id):
            raise ValueError("Unexpected root Agent identity")
        agent = captured_id or agent
        if run.get("root_agent_version_no") is not None:
            captured = run["root_agent_version_no"]
            version = captured if version in (None, captured) else None
    rejection = facts.get("rejection")
    tool = rejection.get("tool_name") if rejection else node["name"] if facts["dispatched"] else None
    return (business_id(str(agent)) if agent is not None else None, version, _identifier(tool, 256))


def search_target(node, root_id, run):
    """Use the same captured owner and tool for the detail action and the index."""
    if not config.TRAJECTORY_STEP_SEARCH_ENABLED or not node.get("_facts"):
        return None
    try:
        agent, version, tool = _operation(node, root_id, run)
    except (KeyError, TypeError, ValueError):
        return None
    if agent and tool:
        return {"agent_id": agent, "agent_version_no": version, "tool_name": tool}
    return None


def _row(node, attrs, root_id, run, complete):
    facts = node["_facts"]
    rejection = facts.get("rejection")
    if not (facts["dispatched"] or rejection or node["kind"] in {"agent", "model"}):
        return None
    if attrs.get("nexent.trajectory_id") != run["trajectory_id"]:
        raise ValueError("Unexpected archive identifier")
    agent, version, tool_name = _operation(node, root_id, run)
    if not all(facts.get(key) for key in ("node_id", "trace_id", "span_id")):
        raise ValueError("Missing step identity")

    missing = node["_availability"]
    status = facts["business_status"]
    return {
        "node_id": _identifier(facts["node_id"], 256),
        "trace_id": _identifier(facts["trace_id"], 64),
        "span_id": _identifier(facts["span_id"], 64),
        "parent_node_id": _identifier(node["parent_id"], 512),
        "agent_id": int(agent) if agent is not None else None,
        "agent_version_no": version,
        "step_order": facts["order"],
        "node_kind": node["kind"],
        "tool_name": tool_name,
        "skill_id": _identifier(attrs.get("nexent.skill.id") or attrs.get("nexent.script_skill.id")),
        "call_id": _identifier(facts["call_id"]),
        "request_id": _identifier(facts["request_id"]),
        "step_status": status
        if status in {"completed", "success", "rejected", "failed", "error", "cancelled"}
        else "unknown",
        "dispatched": facts["dispatched"],
        "error_code": rejection["reason"] if rejection else None,
        "recovered_by": _identifier(facts.get("recovered_by"), 512),
        "same_target": facts.get("same_target"),
        "parameters_changed": facts.get("parameters_changed"),
        "result_changed": facts.get("result_changed"),
        "started_at": parse_time(node["started_at"]) if node["started_at"] else None,
        "duration_ms": node["duration_ms"],
        "evidence_complete": complete
        and not node.get("truncated")
        and all(
            field not in missing and (not facts["dispatched"] or node["_bodies"].get(field) is not None)
            for field in ("input", "output")
        ),
    }


class StepCollector:
    """Extract a bounded, body-free batch while the summary parser owns the original nodes."""

    def __init__(self, run):
        self.run = run
        self.rows = None

    def __call__(self, nodes, spans, aliases, root_id, coverage):
        rows = []
        try:
            for key, (_, attrs) in spans.items():
                node = nodes.get(aliases[key])
                if node:
                    row = _row(node, attrs, root_id, self.run, coverage["complete"])
                    if row is not None:
                        rows.append(row)
        except (KeyError, TypeError, ValueError, OverflowError, TrajectoryCorrupt):
            # Do not publish an apparently complete subset or interfere with the original summary.
            logger.warning("trajectory.step_metadata_invalid")
            return
        self.rows = rows


@dataclass(frozen=True)
class StepBatch:
    identity: CaptureIdentity
    trajectory_id: str
    publication_no: int
    confirmed_sha256: str
    rows: list | None

    def matches(self, run):
        return (
            run.get("publication_no") == self.publication_no
            and run.get("confirmed_sha256") == self.confirmed_sha256
            and run["capture_state"] in {"ready", "incomplete"}
            and not run.get("cleanup_reason")
        )


class StepIndexWorker:
    """One managed writer. Unqueued or interrupted work stays eligible for reconciliation."""

    def __init__(self, store, repository):
        self.store, self.repository = store, repository
        self._pending = deque()
        self._keys = set()
        self._count = 0
        self._condition = threading.Condition()
        self._stopping = False

    def request_stop(self):
        with self._condition:
            self._stopping = True
            self._condition.notify_all()

    def submit(self, identity, run, rows):
        batch = StepBatch(identity, run["trajectory_id"], run["publication_no"], run["confirmed_sha256"], rows)
        with self._condition:
            if self._stopping or batch.trajectory_id in self._keys:
                return
            # Keep a single large execution admissible within the parser's node/byte budget.
            if len(self._pending) >= 128 or (self._pending and self._count + len(rows or ()) > 8192):
                logger.warning("trajectory.step_queue_full")
                return
            self._keys.add(batch.trajectory_id)
            self._pending.append(batch)
            self._count += len(rows or ())
            self._condition.notify()

    def run(self, cancel_event):
        while not cancel_event.is_set():
            with self._condition:
                if self._stopping:
                    return
                if not self._pending:
                    self._condition.wait(timeout=0.5)
                    continue
                batch = self._pending.popleft()
                self._count -= len(batch.rows or ())
            try:
                self.publish(batch)
            except Exception as error:  # noqa: BLE001 - Isolate failed batches for the next scan.
                logger.warning("trajectory.step_write_deferred exception_type=%s", type(error).__name__)
            finally:
                with self._condition:
                    self._keys.discard(batch.trajectory_id)

    def publish(self, batch):
        with self.store._session(batch.identity) as directory:
            run = next(
                (r for r in directory.read_json("meta.json")["runs"] if r["trajectory_id"] == batch.trajectory_id),
                None,
            )
            if run and batch.matches(run):
                self.repository.replace_steps(
                    batch.identity, batch.trajectory_id, batch.publication_no, batch.confirmed_sha256, batch.rows
                )
