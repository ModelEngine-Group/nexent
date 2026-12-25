# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Authorized historical snapshots and bounded content retrieval."""

from __future__ import annotations

import json
from contextlib import closing

from nexent.monitor.trajectory.bodies import body_source, body_strings
from nexent.monitor.trajectory.io import TrajectoryCorrupt
from nexent.monitor.trajectory.reader import (
    PREVIEW_BYTES,
    TEXT_REFERENCE_BYTES,
    JSONReader,
    Text,
    TrajectoryReadBudgetExceeded,
    read_text,
    select_text,
)
from nexent.monitor.trajectory.store import business_id, uuid_string

from .access import authorize
from .archive import Archive
from .cache import ByteCache
from .coverage import conversation_coverage
from .nodes import build_nodes
from .pre_call import PRE_CALL
from .primitives import Budget, QueryError, fingerprint
from .step_index import search_target
from .versions import apply_builtin_versions


class TrajectoryService:
    def __init__(
        self,
        store,
        catalog,
        references,
        *,
        max_bytes=256 * 1024 * 1024,
        seconds=30,
        max_candidates=10_000,
        source_query=None,
        execution_catalog=None,
        step_index=None,
    ):
        self.step_index = step_index
        self.execution_catalog = execution_catalog
        self.archive, self.catalog, self.references = (
            Archive(store, source_query=source_query),
            catalog,
            references,
        )
        self.max_bytes, self.seconds, self.max_candidates = (
            max_bytes,
            seconds,
            max_candidates,
        )
        self.summaries = ByteCache(32 * 1024 * 1024)

    def budget(self):
        return Budget(max_bytes=self.max_bytes, seconds=self.seconds)

    def resolve(self, actor, conversation_id, tenant_id=None, target_user_id=None):
        business_id(conversation_id)
        tenants = authorize(self.catalog, actor, tenant_id or actor.tenant_id)
        return self.catalog.resolve(
            tenants, conversation_id, target_user_id=target_user_id
        )

    def recheck(self, actor, row):
        fresh = self.resolve(
            actor, row["conversation_id"], row["tenant_id"], row["user_id"]
        )
        return fresh

    @staticmethod
    def coverage(meta):
        if meta is None:
            return {
                "complete": False,
                "reasons": ["not_captured"],
                "scope": "conversation",
            }
        reasons = [
            key
            for key in (
                "has_uncaptured_history",
                "had_capture_gap",
                "had_expired_history",
                "had_manual_cleanup",
            )
            if meta.get(key)
        ]
        if not meta.get("captured_from_start"):
            reasons.append("capture_start_unknown")
        if any(run.get("publication_no") is None for run in meta.get("runs", [])):
            reasons.append("unarchived")
        if meta.get("source_coverage_version") == 1 and not meta.get(
            "source_coverage_verified"
        ):
            reasons.append("source_verification_unavailable")
        return {"complete": not reasons, "reasons": reasons, "scope": "conversation"}

    def conversation_availability(self, meta, publication=None):
        """Describe the archives visible within the requested publication boundary."""
        manifest = meta or {}
        upper = (
            manifest.get("publication_no", 0) if publication is None else publication
        )
        states = set()
        if manifest.get("had_expired_history"):
            states.add("expired")
        for run in manifest.get("runs", []):
            number = run.get("publication_no")
            status = (
                "unarchived"
                if number is not None and number > upper
                else self.archive.available(run)
            )
            if status in {"available", "partial"}:
                return "available"
            states.add(status)
        return next(
            (status for status in ("unarchived", "corrupt", "expired") if status in states),
            "not_captured",
        )

    @staticmethod
    def binding(actor, row, meta, run=None):
        return {
            "actor": actor.binding,
            "tenant": row["tenant_id"],
            "owner": row["user_id"],
            "conversation": row["conversation_id"],
            "publication": meta["publication_no"] if meta else 0,
            "cleanup": meta["cleanup_version"] if meta else 0,
            **(
                {"trajectory": run["trajectory_id"], "hash": run["confirmed_sha256"]}
                if run
                else {}
            ),
        }

    def _validate(self, actor, row, token, kind, meta):
        data = self.references.resolve(
            token,
            kind,
            actor=actor.binding,
            tenant=row["tenant_id"],
            owner=row["user_id"],
            conversation=row["conversation_id"],
        )
        if data["cleanup"] != (meta["cleanup_version"] if meta else 0):
            raise QueryError("snapshot_reset", 409)
        return data

    def load(self, actor, row, run_id, budget, expected=None):
        with self.archive.opened(row, run_id, budget, expected) as (fd, meta, run):
            return self._load_opened(actor, row, fd, meta, run, budget)

    def _load_opened(self, actor, row, fd, meta, run, budget, *, original=False):
        binding = self.binding(actor, row, meta, run)
        if original:
            binding["original"] = True
        cache_key = fingerprint(binding)
        cached = self.summaries.get(cache_key)
        if cached is not None:
            return cached
        budget.check(size=run["confirmed_bytes"])
        reader = JSONReader(fd, run["confirmed_bytes"], check=budget.check)
        try:
            nodes, root, coverage = build_nodes(
                reader.requests(),
                conversation_id=row["conversation_id"],
                complete=run["capture_state"] == "ready",
                check=budget.check,
                defer_previews=True,
                archived_bodies="body_blocks" in run,
                run_core_type=run.get("core_type"),
                original=original,
            )
        except TrajectoryReadBudgetExceeded as error:
            raise QueryError("query_budget_exceeded", 503, retry_after=2) from error
        except (KeyError, TypeError, ValueError, UnicodeError, RecursionError) as error:
            raise TrajectoryCorrupt("Invalid OTLP node structure") from error
        for node in nodes:
            if node["id"] == root and node.get("_agent_id") is None:
                node["_agent_id"] = run.get("root_agent_id")
        apply_builtin_versions(self.catalog, [row["tenant_id"]], nodes, nodes=True)
        result = (nodes, root, coverage)
        references = sum(
            isinstance(value, Text)
            for node in nodes
            for value in node["_bodies"].values()
        )
        preview_free_size = len(
            json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()
        ) * 4
        self.summaries.put(
            cache_key, result, preview_free_size + references * TEXT_REFERENCE_BYTES
        )
        return result

    def _read_body(self, directory, fd, source, *, offset=0, limit, check):
        if source.get("recipe"):
            with closing(body_strings(
                directory, fd, source, check, skip=offset, verify=self.archive.verify_file,
            )) as strings:
                body = select_text(strings, offset=0, limit=limit)
            return {**body, "offset": offset, "next_offset": offset + body["next_offset"]}
        return read_text(fd, source["start"], source["end"], offset=offset, limit=limit, check=check)

    def _body(self, actor, row, meta, run, node, slot, value, fd, budget, directory=None):
        if value is None:
            return {
                "availability": node.get("_availability", {}).get(slot, "not_returned"),
                "text": None,
                "complete": False,
                "content_id": None,
            }
        if not isinstance(value, Text):
            # Current OTLP content is a JSON string. Unsupported historical encodings stay explicit.
            return {
                "availability": "unsupported_encoding",
                "text": None,
                "complete": False,
                "content_id": None,
            }
        data = {
            **self.binding(actor, row, meta, run),
            "node": node["id"],
            "field": slot,
            **body_source(value),
            "bytes": value.byte_count,
            "chars": value.char_count,
        }
        preview = str(value)
        if value.byte_count and not preview:
            preview = self._read_body(
                directory, fd, data, limit=PREVIEW_BYTES, check=budget.check
            )["text"]
        return {
            "availability": "available",
            "type": "text",
            "text": preview,
            "preview": preview,
            "byte_count": value.byte_count,
            "char_count": value.char_count,
            "complete": len(preview.encode()) == value.byte_count,
            "content_id": self.references.issue("content", data),
        }

    def _dto(self, actor, row, meta, run, node, fd, budget, directory, root):
        dto = {key: value for key, value in node.items() if not key.startswith("_")}
        dto.update(user=row["user_name"], user_id=row["user_id"])
        facts = node.get("_facts", {})
        if target := search_target(node, root, run):
            dto["search_target"] = target
        for key in ("parameters_changed", "result_changed", "recovered_by", "business_status"):
            if facts.get(key) is not None:
                dto[key] = facts[key]
        for slot in ("input", "output", "reasoning", "raw"):
            dto[slot] = self._body(
                actor, row, meta, run, node, slot, node["_bodies"].get(slot), fd, budget, directory
            )
        return dto

    def snapshot(
        self,
        actor,
        conversation_id,
        trajectory_id,
        *,
        tenant_id=None,
        target_user_id=None,
        cursor=None,
        limit=200,
        snapshot_id=None,
        node_id=None,
    ):
        if not 1 <= limit <= 500:
            raise QueryError("invalid_limit")
        row = self.resolve(actor, conversation_id, tenant_id, target_user_id)
        meta = self.archive.manifest(row)
        state = (
            self._validate(
                actor,
                row,
                cursor or snapshot_id,
                "nodes" if cursor else "snapshot",
                meta,
            )
            if cursor or snapshot_id
            else None
        )
        if state and state.get("trajectory") != trajectory_id:
            raise QueryError("invalid_reference")
        if node_id and meta is None and not state:
            raise QueryError("trajectory_not_captured", 404)
        run = self.archive.run(meta, trajectory_id, state)
        state = state or self.binding(actor, row, meta, run)
        budget = self.budget()
        with self.archive.opened(row, trajectory_id, budget, state) as (fd, meta, run):
            original = state.get("original", False)
            nodes, root, coverage = self._load_opened(actor, row, fd, meta, run, budget, original=original)
            if node_id and not original and not any(node["id"] == node_id for node in nodes):
                # A report may refer to an executor removed from the display tree.
                # Keep the original projection for this snapshot's subsequent cursors.
                nodes, root, coverage = self._load_opened(actor, row, fd, meta, run, budget, original=True)
                state = {**state, "original": True}
            ordered = sorted(nodes, key=lambda n: (
                (n["started_at"] or "").removesuffix("Z"),
                n["id"] != root,
                n["name"] != PRE_CALL,
                n["id"],
            ))
            index = state.get("position", 0)
            if node_id:
                index = next(
                    (i for i, node in enumerate(ordered) if node["id"] == node_id), None
                )
                if index is None:
                    raise QueryError("trajectory_not_found", 404)
            with self.archive.body_directory(row, run) as directory:
                selected, context, position = self._snapshot_page(
                    ordered,
                    index,
                    limit,
                    lambda node: self._dto(actor, row, meta, run, node, fd, budget, directory, root),
                )
        selected_ids = {n["id"] for n in selected}
        current = self.archive.manifest(self.recheck(actor, row))
        self.archive.run(current, trajectory_id, state)
        return {
            "snapshot_id": self.references.issue("snapshot", state),
            "conversation_id": conversation_id,
            "trace_id": conversation_id,
            "trajectory_id": trajectory_id,
            "root_node_id": root,
            "nodes": selected,
            "context_nodes": [
                n for key, n in context.items() if key not in selected_ids
            ],
            "next_cursor": self.references.issue(
                "nodes", {**state, "position": position}
            )
            if position < len(ordered)
            else None,
            "coverage": coverage,
            "scope": {
                "kind": "execution",
                "complete": position >= len(ordered) and index == 0,
                "aggregates": "execution_subtree",
            },
        }

    @staticmethod
    def _snapshot_page(ordered, index, limit, render):
        by_id = {node["id"]: node for node in ordered}
        selected, context, size, position = [], {}, 0, index
        selected_ids = set()
        while position < len(ordered) and len(selected) < limit:
            node = ordered[position]
            ancestors, parent = {}, node["parent_id"]
            while parent in by_id and parent not in ancestors:
                ancestors[parent] = by_id[parent]
                parent = by_id[parent]["parent_id"]
            total_ids = selected_ids | context.keys() | ancestors.keys() | {node["id"]}
            if len(total_ids) > 500:
                break
            dto = context.get(node["id"]) or render(node)
            added = {
                key: render(value)
                for key, value in ancestors.items()
                if key not in selected_ids and key not in context
            }
            required = len(
                json.dumps([dto, *added.values()], ensure_ascii=False).encode()
            )
            if size + required > 8 * 1024 * 1024 - 8192:
                break
            selected.append(dto)
            selected_ids.add(node["id"])
            context.update(added)
            size += required
            position += 1
        if not selected and ordered:
            raise QueryError("node_page_budget_exceeded", 503, retry_after=2)
        return selected, context, position

    def round_inputs(self, actor, conversation_id, trajectory_ids, *, tenant_id=None, target_user_id=None):
        """Resolve a single expanded page by immutable execution IDs, never by turn position."""
        if not 1 <= len(trajectory_ids) <= 10:
            raise QueryError("invalid_parameters")
        requested = {uuid_string(tid) for tid in trajectory_ids}
        row = self.resolve(actor, conversation_id, tenant_id, target_user_id)
        meta = self.archive.manifest(row)
        budget = self.budget()
        sources, inputs, bindings = {}, {}, {}
        for run in (meta or {}).get("runs", []):
            tid = run["trajectory_id"]
            if tid not in requested or self.archive.available(run) not in {"available", "partial"}:
                continue
            budget.check()
            bindings[tid] = self.binding(actor, row, meta, run)
            source = run.get("source_message_id")
            if source is not None:
                # A deleted or mismatched source must not fall back to archived text.
                sources[tid] = business_id(str(source))
                continue
            try:
                inputs[tid] = self._root_input(actor, row, tid, bindings[tid], budget)
            except QueryError as error:
                if error.code not in {"trajectory_corrupt", "content_expired", "trajectory_not_found"}:
                    raise
                bindings.pop(tid)
        questions = self.catalog.question_previews(
            conversation_id, row["user_id"], set(sources.values())
        ) if sources else {}
        current = self.archive.manifest(self.recheck(actor, row))
        for tid, binding in bindings.items():
            self.archive.run(current, tid, binding)
        return {"items": [
            {"trajectory_id": tid, "question_preview": questions.get(sources.get(tid)),
             "input_preview": inputs.get(tid)}
            for tid in bindings
        ]}

    def _root_input(self, actor, row, tid, binding, budget):
        """Older archives may only carry the user input on the root agent span."""
        with self.archive.opened(row, tid, budget, binding) as (fd, meta, run):
            nodes, root, _ = self._load_opened(actor, row, fd, meta, run, budget)
            node = next((item for item in nodes if item["id"] == root and item["kind"] == "agent"), None)
            if node is None:
                return None
            with self.archive.body_directory(row, run) as directory:
                return self._body(
                    actor, row, meta, run, node, "input", node["_bodies"].get("input"), fd, budget, directory
                )["text"]

    def conversation(
        self,
        actor,
        conversation_id,
        *,
        tenant_id=None,
        target_user_id=None,
        cursor=None,
        limit=50,
        include=None,
        message_cursor=None,
        snapshot_id=None,
    ):
        if not 1 <= limit <= 200 or include not in (None, "messages"):
            raise QueryError("invalid_parameters")
        row = self.resolve(actor, conversation_id, tenant_id, target_user_id)
        meta = self.archive.manifest(row)
        reference = cursor or message_cursor or snapshot_id
        kind = "runs" if cursor else ("messages" if message_cursor else "conversation")
        state = (
            self._validate(actor, row, reference, kind, meta)
            if reference
            else {
                **self.binding(actor, row, meta),
                "message_upper": self.catalog.message_upper(conversation_id),
            }
        )
        if "run_ids" in state:
            # Restart a cursor issued before conversation details stopped using list membership.
            raise QueryError("snapshot_reset", 409)
        after = state.get("run_after", 0)
        runs = [
            run
            for run in (meta or {}).get("runs", [])
            if run["turn_no"] > after
            and (run.get("publication_no") or state["publication"] + 1)
            <= state["publication"]
        ]
        runs.sort(key=lambda r: r["turn_no"])
        items = [
            {
                key: run.get(key)
                for key in (
                    "trajectory_id",
                    "turn_id",
                    "turn_no",
                    "root_agent_id",
                    "root_agent_version_no",
                    "root_agent_version_name",
                    "cleanup_reason",
                    "core_type",
                    "started_at",
                    "finished_at",
                    "business_status",
                    "capture_state",
                    "safe_error",
                    "source_message_id",
                )
            }
            | {
                "availability": self.archive.available(run),
                "round_no": run["turn_no"],
                "matches_filters": True,
            }
            for run in runs[:limit]
        ]
        if self.execution_catalog is not None:
            from ops.db.trajectory.replies import execution_sources

            sources = execution_sources(conversation_id, row["user_id"], [
                item["trajectory_id"] for item in items if item["availability"] in {"available", "partial"}
            ])
            for item in items:
                if item["trajectory_id"] in sources:
                    item["source"] = sources[item["trajectory_id"]]
        apply_builtin_versions(self.catalog, [row["tenant_id"]], items)
        result = {
            "snapshot_id": self.references.issue("conversation", state),
            "conversation_id": conversation_id,
            "trace_id": conversation_id,
            "conversation_title": row["conversation_title"],
            "executions": items,
            "active_execution_count": sum(
                1
                for r in (meta or {}).get("runs", [])
                if r.get("publication_no") is None
            ),
            "next_cursor": self.references.issue(
                "runs", {**state, "run_after": runs[limit - 1]["turn_no"]}
            )
            if len(runs) > limit
            else None,
        }
        messages = None
        if include == "messages":
            messages = self.catalog.messages(
                conversation_id,
                state["message_upper"],
                state.get("message_after", 0),
                limit,
            )
            result["messages"] = []
            for message in messages[:limit]:
                data = {
                    **state,
                    "field": "chat",
                    "message_id": message["message_id"],
                    "message_hash": message["hash"],
                }
                result["messages"].append(
                    {k: v for k, v in message.items() if k != "hash"}
                    | {
                        "content_id": self.references.issue("content", data),
                        "complete": len(message["preview"]) == message["char_count"],
                    }
                )
            result["message_cursor"] = (
                self.references.issue(
                    "messages",
                    {**state, "message_after": messages[limit - 1]["message_id"]},
                )
                if len(messages) > limit
                else None
            )
        self.recheck(actor, row)
        current = self.archive.manifest(row)
        if (meta is not None and current is None) or (current or {}).get(
            "cleanup_version", 0
        ) != state["cleanup"]:
            raise QueryError("snapshot_reset", 409)
        current_runs = {
            run["trajectory_id"]: run
            for run in (current or {}).get("runs", [])
        }
        for item in items:
            run = current_runs.get(item["trajectory_id"])
            if run is None:
                raise QueryError("snapshot_reset", 409)
            item["availability"] = self.archive.available(run)
        result["availability"] = self.conversation_availability(current, state["publication"])
        result["coverage"] = conversation_coverage(
            self,
            current,
            state,
            availability=result["availability"],
            has_more_executions=len(runs) > limit,
            messages_requested=messages is not None,
            has_more_messages=len(messages) > limit if messages is not None else None,
        )
        if (
            len(json.dumps(result, ensure_ascii=False).encode())
            > 2 * 1024 * 1024 - 8192
        ):
            raise QueryError("conversation_page_budget_exceeded", 503, retry_after=2)
        return result

    def content(
        self, actor, conversation_id, content_id, *, offset=0, limit=1024 * 1024
    ):
        if (
            type(offset) is not int
            or offset < 0
            or type(limit) is not int
            or not 4 <= limit <= 1024 * 1024
        ):
            raise QueryError("invalid_content_range")
        state = self.references.resolve(content_id, "content", actor=actor.binding)
        if state.get("conversation") != conversation_id:
            raise QueryError("trajectory_not_found", 404)
        if state.get("field") not in {"input", "output", "reasoning", "raw", "chat"}:
            raise QueryError("invalid_content_source")
        row = self.resolve(actor, conversation_id, state["tenant"], state["owner"])
        meta = self.archive.manifest(row)
        if state["field"] == "chat":
            self._validate(actor, row, content_id, "content", meta)
            value = self.catalog.message_content(
                conversation_id, state["message_id"], offset, limit
            )
            if not value or value[1] != state["message_hash"]:
                raise QueryError("snapshot_reset", 409)
            raw = bytes(value[0] or b"")
            try:
                text = raw.decode("utf8")
            except UnicodeDecodeError as error:
                if (
                    error.reason != "unexpected end of data"
                    or error.start < len(raw) - 3
                ):
                    raise QueryError("invalid_content_range") from error
                text = raw[: error.start].decode("utf8")
            char_count, byte_count = value[2] or 0, value[3] or 0
            if offset > byte_count:
                raise QueryError("invalid_content_range")
            result = {
                "text": text,
                "offset": offset,
                "next_offset": offset + len(text.encode()),
                "offset_unit": "utf8_bytes",
                "complete": offset + len(text.encode()) >= byte_count,
                "char_count": char_count,
                "byte_count": byte_count,
            }
        else:
            budget = self.budget()
            with self.archive.opened(row, state["trajectory"], budget, state) as (
                fd,
                _,
                run,
            ):
                if (
                    not 0 <= state["start"] < state["end"] <= run["confirmed_bytes"]
                    or offset > state["bytes"]
                ):
                    raise QueryError("invalid_content_range")
                with self.archive.body_directory(row, run) as directory:
                    result = self._read_body(
                        directory, fd, state, offset=offset, limit=limit, check=budget.check
                    )
                result.update(
                    offset_unit="utf8_bytes",
                    byte_count=state["bytes"],
                    char_count=state["chars"],
                    complete=result["next_offset"] >= state["bytes"],
                )
        self.recheck(actor, row)
        current = self.archive.manifest(row)
        if state["field"] != "chat":
            self.archive.run(current, state["trajectory"], state)
        else:
            if (current or {}).get("cleanup_version", 0) != state["cleanup"]:
                raise QueryError("snapshot_reset", 409)
            version = self.catalog.message_content(
                conversation_id, state["message_id"], 0, 0
            )
            if not version or version[1] != state["message_hash"]:
                raise QueryError("snapshot_reset", 409)
        return result
