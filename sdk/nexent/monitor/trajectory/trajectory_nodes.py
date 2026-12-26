# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Derive business nodes and complete subtree metrics from native OTLP spans."""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import UTC, datetime

from nexent.monitor.trajectory.bodies import body_locations
from nexent.monitor.trajectory.io import TrajectoryCorrupt
from nexent.monitor.trajectory.reader import TEXT_REFERENCE_BYTES, Text
from nexent.monitor.agent_core import recorded_core
from nexent.monitor.agent_failure import known_failure, known_mcp_message
from nexent.monitor.agent_version import valid_agent_version
from nexent.monitor.tool_arguments import valid_diagnostic_name

from .argument_rejections import attach_argument_rejections

BODY_FIELDS = {
    "input": "input.value",
    "output": "output.value",
    "reasoning": "nexent.reasoning.value",
    "raw": "nexent.raw.value",
}
PROVIDER_RESPONSE = "nexent.provider.response.value"
DEFERRED_TEXT_ATTRIBUTES = frozenset(BODY_FIELDS.values()) | {
    PROVIDER_RESPONSE,
    "nexent.run.snapshot",
}
FAILURE_REASON_LIMIT = 1024
_EXECUTOR_NAMES = {"python_interpreter", "nexent_execute_python", "nexent_execute_block"}


def _call_attributes(node, attrs):
    """Use captured identities only. An execution ID is distinct from a model or provider call ID."""
    keys = {
        "nexent.model.request_id": "nexent.logical_request_id" if node["kind"] == "model" else "nexent.model.request_id",
        "nexent.tool.local_call_id": "nexent.tool.local_call_id",
        "nexent.tool.parent_call_id": "nexent.tool.parent_call_id",
        "nexent.tool.provider_call_id": "nexent.tool.provider_call_id",
    }
    for field, key in keys.items():
        value = attrs.get(key)
        if valid_diagnostic_name(value) and (not isinstance(value, Text) or len(value) == value.char_count):
            node["attributes"][field] = str(value)
    if node["kind"] == "tool":
        source = attrs.get("nexent.tool.source")
        if source in ("tool", "mcp", "a2a", "subagent", "sandbox"):
            node["attributes"]["nexent.tool.source"] = source
        if node["name"] in _EXECUTOR_NAMES and source in (None, "sandbox"):
            node["attributes"]["nexent.tool.is_executor"] = True
        if attrs.get("nexent.tool.result.is_error") is True:
            node["attributes"]["nexent.tool.result.is_error"] = True
        if "nexent.tool.local_call_id" in node["attributes"]:
            node["attributes"].setdefault("nexent.call_id", node["attributes"]["nexent.tool.local_call_id"])


def finite_number(value, *, integer=False):
    if isinstance(value, bool) or value is None:
        return None
    try:
        if integer and isinstance(value, (int, str)) and re.fullmatch(r"[0-9]+", str(value)):
            return int(value)
        result = float(value)
        if not math.isfinite(result) or result < 0 or (integer and not result.is_integer()):
            return None
        return int(result) if integer else result
    except (ValueError, TypeError, OverflowError):
        return None


def any_value(value):
    if "arrayValue" in value:
        return [any_value(v) for v in value["arrayValue"].get("values", [])]
    if "kvlistValue" in value:
        return attributes(value["kvlistValue"].get("values", []))
    return next(iter(value.values()), None)


def attributes(items):
    return {str(item["key"]): any_value(item["value"]) for item in items}


def agent_version(span, attrs):
    """Decode OTLP int64 JSON without accepting a stringValue as a version."""
    encoded = next(
        (item.get("value", {}) for item in span.get("attributes", []) if item["key"] == "agent.version_no"),
        {},
    )
    value = encoded.get("intValue")
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 19:
        value = int(value)
    if not valid_agent_version(value):
        availability = attrs.get("nexent.availability.agent_version_no", "not_captured") if not encoded else "invalid"
        return None, None, {"nexent.availability.agent_version_no": availability}
    name = next(
        (
            item.get("value", {}).get("stringValue")
            for item in span.get("attributes", [])
            if item["key"] == "agent.version_name"
        ),
        None,
    )
    return value, name if isinstance(name, str) and name.strip() else None, {}


def native_id(span):
    return f"otel:{span['traceId']}:{span['spanId']}"


def _same_export(first, second):
    """Compare complete decoded strings even when only their previews are retained."""
    if isinstance(first, Text) and isinstance(second, Text):
        return (first.byte_count, first.char_count, first.digest) == (
            second.byte_count,
            second.char_count,
            second.digest,
        )
    if isinstance(first, dict) and isinstance(second, dict):
        return first.keys() == second.keys() and all(
            _same_export(value, second[key]) for key, value in first.items()
        )
    if isinstance(first, list) and isinstance(second, list):
        return len(first) == len(second) and all(
            _same_export(a, b) for a, b in zip(first, second)
        )
    return first == second


def times(span):
    start, end = (
        finite_number(span.get("startTimeUnixNano"), integer=True),
        finite_number(span.get("endTimeUnixNano"), integer=True),
    )

    def iso(value):
        try:
            return (
                datetime.fromtimestamp(value / 1e9, UTC)
                .isoformat()
                .replace("+00:00", "Z")
                if value
                else None
            )
        except (ValueError, OverflowError, OSError):
            return None

    duration = (
        (end - start) / 1e6
        if start is not None and end is not None and end >= start
        else None
    )
    return iso(start), iso(end), duration


def _agent_display_name(attrs):
    value = attrs.get("agent.display_name")
    return value.strip() if isinstance(value, str) else ""


def _legacy_agent_reason(span, attrs):
    """Recognize explicit historical markers without returning arbitrary span text."""
    lang = "zh" if str(attrs.get("agent.language", "")).lower().startswith("zh") else "en"
    reason = known_failure(attrs.get("error.type"), lang)
    if reason:
        return reason
    messages = [attrs.get("error.message"), span.get("status", {}).get("message")]
    for event in span.get("events", []):
        if event.get("name") in ("agent.run.error", "exception"):
            fields = attributes(event.get("attributes", []))
            name = fields.get("exception.type") or fields.get("error.type")
            if isinstance(name, str) and (reason := known_failure(name.rsplit(".", 1)[-1], lang)):
                return reason
            messages.append(fields.get("exception.message") or fields.get("error.message"))
    for message in messages:
        if reason := known_mcp_message(message, lang):
            return reason
    return None


def _failure_reason(kind, attrs, span):
    """Expose a bounded diagnostic independently of input and output bodies."""
    candidates = [span.get("status", {}).get("message"), attrs.get("error.type")]
    if kind == "model":
        encoded = attrs.get("nexent.error")
        if isinstance(encoded, str) and (
            not isinstance(encoded, Text) or len(encoded) == encoded.char_count
        ):
            try:
                error = json.loads(encoded)
            except (ValueError, RecursionError):
                error = None
            if isinstance(error, dict):
                candidates = [
                    error.get(key)
                    for key in ("safe_message", "diagnostic_code", "category")
                ] + candidates
    elif kind == "agent":
        # Older agent exceptions can contain provider or workspace details.
        candidates = [attrs.get("nexent.preparation.failure_reason"), attrs.get("nexent.agent.failure_reason")]
    else:
        candidates.insert(0, attrs.get("error.message"))
    for value in candidates:
        if not isinstance(value, str) or not value.strip():
            continue
        reason = value.strip()
        if kind == "tool" and reason in ("Exception", "builtins.Exception"):
            continue
        if len(reason) > FAILURE_REASON_LIMIT or (
            isinstance(value, Text) and len(value) < value.char_count
        ):
            return reason[: FAILURE_REASON_LIMIT - 1].rstrip() + "…"
        return reason
    return _legacy_agent_reason(span, attrs) if kind == "agent" else None


def _defer_attribute_previews(items, input_targets):
    retained = 0
    for item in items:
        if item["key"] in DEFERRED_TEXT_ATTRIBUTES:
            value = item["value"].get("stringValue")
            if isinstance(value, Text) and value:
                if item["key"] == BODY_FIELDS["input"] and len(value) == value.char_count:
                    # A fragment can supply the final input. Key the signature by its source,
                    # so it follows that input and never enters the Ops summary cache.
                    input_targets[(value.start, value.digest)] = _target_key(value)
                    retained += 256  # Mapping entry, source tuple and at most one SHA-256 digest.
                item["value"]["stringValue"] = value.without_preview()
                retained += TEXT_REFERENCE_BYTES
    return retained


def parse_nodes(
    requests,
    *,
    conversation_id,
    trajectory_id=None,
    context_details=None,
    complete=True,
    check=lambda **_: None,
    defer_previews=False,
    archived_bodies=False,
    run_core_type=None,
):
    spans, fragments, aliases = {}, {}, {}
    input_targets = {}
    capture_gap = False
    for request in requests:
        for resource in request.get("resourceSpans", []):
            for scope in resource.get("scopeSpans", []):
                for span in scope.get("spans", []):
                    retained = 0
                    if archived_bodies:
                        locations = body_locations(span)
                        retained += len(locations) * TEXT_REFERENCE_BYTES
                        for item in span.get("attributes", []):
                            if item["key"] in locations:
                                item["value"]["stringValue"] = locations[item["key"]]
                    if defer_previews:
                        # These requests are owned by the archive parser. Preserve the full
                        # digest and coordinates so duplicate checks and body reads stay exact.
                        retained += _defer_attribute_previews(span.get("attributes", []), input_targets)
                        for event in span.get("events", []):
                            retained += _defer_attribute_previews(event.get("attributes", []), input_targets)
                    check(
                        nodes=1,
                        retained=retained
                        + len(json.dumps(span, ensure_ascii=False).encode()) * 4,
                    )
                    attrs = attributes(span.get("attributes", []))
                    if trajectory_id and attrs.get("nexent.trajectory_id") != trajectory_id:
                        raise TrajectoryCorrupt("Unexpected execution identity")
                    dropped = any(
                        span.get(field, 0)
                        for field in (
                            "droppedAttributesCount",
                            "droppedEventsCount",
                            "droppedLinksCount",
                        )
                    ) or any(
                        item.get("droppedAttributesCount", 0)
                        for item in [*span.get("events", []), *span.get("links", [])]
                    )
                    if dropped or attrs.get("nexent.trajectory.gap"):
                        complete, capture_gap = False, True
                    if (
                        span.get("name") == "nexent.trajectory.fragment"
                        or attrs.get("nexent.span.role") == "fragment"
                    ):
                        owner = f"otel:{span['traceId']}:{attrs.get('nexent.owner_span_id', span.get('parentSpanId', ''))}"
                        fragments.setdefault(owner, []).append((span, attrs))
                    else:
                        key = native_id(span)
                        if key in spans:
                            # Immutable exports may be repeated; only identical records are valid.
                            if not _same_export(spans[key][0], span):
                                raise TrajectoryCorrupt("Conflicting duplicate span")
                            continue
                        spans[key] = (span, attrs)
    for key, values in fragments.items():
        if key not in spans:
            fragment, attrs = values[0]
            spans[key] = (
                {
                    **fragment,
                    "spanId": attrs.get(
                        "nexent.owner_span_id", fragment.get("parentSpanId")
                    ),
                    "parentSpanId": "",
                    "endTimeUnixNano": None,
                },
                attrs,
            )
            complete = False
    captured_names = {}
    for span, attrs in spans.values():
        if str(attrs.get("openinference.span.kind", "")).upper() != "AGENT" and not attrs.get("nexent.trajectory.root"):
            continue
        agent_id, display_name = attrs.get("agent.id"), _agent_display_name(attrs)
        legacy_name = attrs.get("agent.name")
        if not display_name and isinstance(legacy_name, str):
            display_name = legacy_name.strip()
        if agent_id is not None and display_name:
            captured_names.setdefault(str(agent_id), set()).add(display_name)
    nodes = {}
    for key, (span, attrs) in spans.items():
        identity = str(attrs.get("nexent.record_id") or key)
        if identity in nodes:
            raise TrajectoryCorrupt("Business node identity is duplicated")
        aliases[key] = identity
        started, finished, duration = times(span)
        if finished is None or "nexent.availability.duration_ms" in attrs:
            duration = None
        elif "nexent.duration_ms" in attrs:
            duration = finite_number(attrs["nexent.duration_ms"])
        semantic = str(attrs.get("openinference.span.kind", "")).upper()
        phase = attrs.get("nexent.node.kind") == "phase" or span.get("name") == "agent.sandbox.warmup"
        kind = "phase" if phase else {"AGENT": "agent", "LLM": "model", "TOOL": "tool"}.get(semantic)
        if kind is None and semantic:
            kind = "context"
        if kind is None:
            kind = (
                "model"
                if attrs.get("llm.model_name")
                else (
                    "tool"
                    if attrs.get("nexent.tool.execution_state") or attrs.get("nexent.tool.local_call_id")
                    else ("agent" if attrs.get("nexent.trajectory.root") else "context")
                )
            )
        bodies = {
            slot: attrs[field] for slot, field in BODY_FIELDS.items() if field in attrs
        }
        seen_events = set()
        for fragment, _ in sorted(
            fragments.get(key, []),
            key=lambda item: int(item[0].get("startTimeUnixNano", 0)),
        ):
            for event in fragment.get("events", []):
                event_attrs = attributes(event.get("attributes", []))
                event_id = event_attrs.get("nexent.event_id")
                if event_id and event_id in seen_events:
                    continue
                seen_events.add(event_id)
                if event_attrs.get("nexent.snapshot_mode") == "replace":
                    for slot, field in BODY_FIELDS.items():
                        if field not in attrs and field in event_attrs:
                            bodies[slot] = event_attrs[field]
        if kind == "model" and attrs.get("nexent.provider.response.format"):
            # Preview and content references must share the provider's original JSON source.
            bodies.pop("output", None)
            if PROVIDER_RESPONSE in attrs:
                bodies["output"] = attrs[PROVIDER_RESPONSE]
        usage = {
            name: finite_number(attrs.get(field), integer=True)
            for name, field in (
                ("input", "llm.token_count.prompt"),
                ("output", "llm.token_count.completion"),
                ("total", "llm.token_count.total"),
            )
        }
        shared_attempt = kind == "model" and "nexent.model_attempt.outcome" in attrs
        if (
            not shared_attempt
            and usage["total"] is None
            and usage["input"] is not None
            and usage["output"] is not None
        ):
            usage["total"] = usage["input"] + usage["output"]
        usage["complete"] = kind == "model" and all(
            usage[k] is not None for k in ("input", "output", "total")
        )
        throughput = None
        if shared_attempt:
            throughput = finite_number(attrs.get("llm.generation_rate"))
        elif kind == "model" and usage["output"] is not None and duration and duration > 0:
            throughput = usage["output"] / (duration / 1000)
        ttft = finite_number(attrs.get("llm.ttft_ms"))
        if (
            ttft is None
            and finite_number(attrs.get("llm.time_to_first_token")) is not None
        ):
            ttft = finite_number(attrs["llm.time_to_first_token"]) * 1000
        if kind != "model" or duration is None or ttft is None or ttft > duration:
            ttft = None
        span_status = span.get("status", {})
        status = attrs.get("nexent.business_status")
        if not status:
            status = (
                "failed"
                if span_status.get("code") in (2, "STATUS_CODE_ERROR")
                or (kind == "tool" and attrs.get("agent.tool.success") is False)
                else "completed"
            )
        if finished is None:
            status = "interrupted"
        native_parent = (
            f"otel:{span['traceId']}:{span['parentSpanId']}"
            if span.get("parentSpanId")
            else None
        )
        version_no, version_name, version_availability = (
            agent_version(span, attrs) if kind == "agent" else (None, None, {})
        )
        node = {
            "id": identity,
            "parent_id": attrs.get("nexent.parent_record_id"),
            "display_trace_id": identity,
            "kind": kind,
            "name": str(
                (_agent_display_name(attrs) if kind == "agent" else "")
                or attrs.get(
                    {
                        "agent": "agent.name",
                        "model": "llm.model_name",
                        "tool": "tool.name",
                    }.get(kind, "")
                )
                or span.get("name", "")
            ),
            "status": str(status),
            "agent_version_no": version_no,
            "agent_version_name": version_name,
            "started_at": started,
            "finished_at": finished,
            "duration_ms": duration,
            "direct_child_count": 0,
            "model_call_count": None,
            "tool_call_count": None,
            "ttft_ms": ttft,
            "usage": usage if kind == "model" else None,
            "throughput": throughput,
            "model": str(attrs["llm.model_name"])
            if attrs.get("llm.model_name")
            else None,
            "attributes": {
                k: str(v) if isinstance(v, str) else v
                for k, v in attrs.items()
                if k
                in (
                    "nexent.invocation_id",
                    "nexent.parent_invocation_id",
                    "nexent.attempt_id",
                    "nexent.attempt_no",
                    "nexent.call_id",
                    "llm.ttft_basis",
                )
            },
            "source": {
                "trace_id": str(span["traceId"]),
                "span_id": str(span["spanId"]),
                "export_seq": str(attrs.get("nexent.export_seq", "")),
            },
            "_root": bool(attrs.get("nexent.trajectory.root")),
            "_agent_id": attrs.get("agent.id") if kind == "agent" else None,
            "_native_parent": None
            if attrs.get("nexent.trajectory.root")
            else native_parent,
            "_bodies": bodies,
            "_availability": {
                slot: str(attrs[f"nexent.availability.{slot}"])
                for slot in BODY_FIELDS
                if f"nexent.availability.{slot}" in attrs
            },
        }
        if kind in ("model", "tool"):
            _call_attributes(node, attrs)
        if kind in ("agent", "model", "tool") and status in ("failed", "error"):
            failure_reason = _failure_reason(kind, attrs, span)
            if failure_reason is not None:
                node["failure_reason"] = failure_reason
            if kind in ("agent", "tool"):
                run_id = attrs.get("nexent.agentos.run_id" if kind == "tool" else "nexent.agent_run_id")
                if isinstance(run_id, str) and re.fullmatch(r"[0-9a-f]{32}", run_id):
                    if kind == "tool" or attrs.get("nexent.preparation.failure_reason"):
                        node["attributes"]["nexent.agent_run_id"] = str(run_id)
                    elif attrs.get("nexent.agent.failure_reason"):
                        # Only the complete subtree can confirm a failure before the first call.
                        node["_worker_run_id"] = str(run_id)
        if kind == "phase" and span.get("name") == "memory.prepare":
            if attrs.get("agent.name"):
                node["attributes"]["agent.name"] = str(attrs["agent.name"])
            display_name = _agent_display_name(attrs)
            candidates = captured_names.get(str(attrs.get("agent.id")), set())
            if not display_name and len(candidates) == 1:
                display_name = next(iter(candidates))
            if display_name:
                node["attributes"]["agent.display_name"] = display_name
        if core := recorded_core(attrs.get("nexent.core_type")):
            node["attributes"]["nexent.core_type"] = core
        node["attributes"].update(version_availability)
        nodes[identity] = node
    for _ in attach_argument_rejections(spans, nodes, aliases):
        pass
    # Fold sandbox implementation phases only when an initialization ancestor exists.
    for node in nodes.values():
        if node["kind"] != "phase" or node["name"] not in {"agent.sandbox.warmup", "agent.sandbox.workspace"}:
            continue
        parent = node["parent_id"] or aliases.get(node["_native_parent"], node["_native_parent"])
        visited = set()
        while parent in nodes and parent not in visited:
            visited.add(parent)
            ancestor = nodes[parent]
            if ancestor["kind"] == "phase" and ancestor["name"] == "agent.sandbox.initialize":
                node["kind"] = "context"
                break
            parent = ancestor["parent_id"] or aliases.get(ancestor["_native_parent"], ancestor["_native_parent"])
    # Technical spans retain source ancestry but do not become Agent/model/tool calls.
    for node in nodes.values():
        parent = node["parent_id"] or aliases.get(
            node["_native_parent"], node["_native_parent"]
        )
        visited = set()
        while parent in nodes and nodes[parent]["kind"] == "context":
            if parent in visited:
                raise TrajectoryCorrupt("Technical parent hierarchy contains a cycle")
            visited.add(parent)
            ancestor = nodes[parent]
            parent = ancestor["parent_id"] or aliases.get(
                ancestor["_native_parent"], ancestor["_native_parent"]
            )
        node["parent_id"] = parent
        node["_native_parent"] = None
    if context_details is not None:
        for key, (span, _) in spans.items():
            node = nodes[aliases[key]]
            if node["kind"] == "context" and node["name"] in context_details:
                context_details[node["name"]].append((node, span))
    nodes = {key: value for key, value in nodes.items() if value["kind"] != "context"}
    children = {key: [] for key in nodes}
    roots, missing = [], False
    for node in nodes.values():
        native_parent = node.pop("_native_parent")
        node["parent_id"] = node["parent_id"] or aliases.get(
            native_parent, native_parent
        )
        parent = node["parent_id"]
        if parent in nodes:
            children[parent].append(node["id"])
        elif parent:
            node["attributes"]["missing_parent"] = True
            missing = True
        else:
            roots.append(node["id"])
    visiting, done = set(), set()

    def aggregate(identity, depth=0):
        if depth > 128 or identity in visiting:
            raise TrajectoryCorrupt(
                "Node hierarchy contains a cycle or exceeds depth budget"
            )
        if identity in done:
            return
        visiting.add(identity)
        node = nodes[identity]
        totals = [0, 0, 0]
        known = [True, True, True]
        models = tools = executors = 0
        subtree_complete = complete and not missing
        for child_id in children[identity]:
            aggregate(child_id, depth + 1)
            child = nodes[child_id]
            models += child["_models"]
            tools += child["_tools"]
            executors += child["_executors"]
            for index in range(3):
                totals[index] += child["_totals"][index]
                known[index] &= child["_known"][index]
        if node["kind"] == "model":
            models += 1
            for index, field in enumerate(("input", "output", "total")):
                value = node["usage"][field]
                totals[index] += value or 0
                known[index] &= value is not None
        elif node["kind"] == "tool":
            tools += 1
            executors += int(node["attributes"].get("nexent.tool.is_executor", False))
        node.update(_models=models, _tools=tools, _executors=executors, _totals=totals, _known=known)
        node["direct_child_count"] = len(children[identity])
        if node["kind"] == "agent":
            worker_id = node.pop("_worker_run_id", None)
            if worker_id and subtree_complete and not node["parent_id"] and not models and not tools:
                node["attributes"]["nexent.agent_run_id"] = worker_id
            node["model_call_count"] = models if subtree_complete else None
            node["tool_call_count"] = tools if subtree_complete else None
            node["business_tool_call_count"] = tools - executors if subtree_complete else None
            node["executor_call_count"] = executors if subtree_complete else None
            node["usage"] = {
                field: totals[i] if known[i] and subtree_complete else None
                for i, field in enumerate(("input", "output", "total"))
            }
            node["usage"].update(
                complete=subtree_complete and all(known),
                scope="execution_subtree",
                known={
                    field: totals[i]
                    for i, field in enumerate(("input", "output", "total"))
                },
            )
        visiting.remove(identity)
        done.add(identity)

    for identity in nodes:
        aggregate(identity)
    root_id = roots[0] if len(roots) == 1 else None
    if root_id:
        nodes[root_id]["display_trace_id"] = conversation_id
        # Earlier SDK snapshots wrote smolagents even for Jiuwen roots.
        if nodes[root_id]["kind"] == "agent" and (core := recorded_core(run_core_type)):
            nodes[root_id]["attributes"]["nexent.core_type"] = core
    _execution_facts(nodes, spans, aliases, input_targets)
    return (
        nodes, spans, aliases,
        root_id,
        {
            "complete": complete and not missing and len(roots) == 1,
            "missing_parent": missing,
            "capture_gap": capture_gap,
            "scope": "execution_subtree",
        },
    )


def _body_key(node, attrs, slot):
    """Compare complete content, never the common prefix retained by JSONReader."""
    digest = attrs.get(f"nexent.tool.{slot}.sha256")
    if isinstance(digest, str) and re.fullmatch("[a-f0-9]{64}", digest):
        return ("runtime", digest)
    if attrs.get(f"{slot}.truncated"):
        return None
    body = node["_bodies"].get(slot)
    if slot in node["_availability"] or body is None:
        return None
    if isinstance(body, Text):
        if body.digest:
            return body.digest
        if len(body) != body.char_count:
            return None
    return body


def _target_key(value) -> bytes | None:
    """Hash only the target fields of a complete input. An empty key permits argument correction."""
    if not isinstance(value, str) or not value.lstrip().startswith("{"):
        return b""
    try:
        params = json.loads(value)
    except (ValueError, RecursionError):
        return b""
    if isinstance(params.get("kwargs"), dict):
        params = {**params, **params["kwargs"]}
    fields = ("query", "queries", "keyword", "keywords", "target", "path", "url", "ids", "batch", "batch_id",
              "page", "offset", "cursor", "page_no", "page_token")
    target = {k: params[k] for k in fields if k in params}
    if not target:
        return b""
    try:
        canonical = json.dumps(target, sort_keys=True, separators=(",", ":"))
    except (ValueError, RecursionError):
        return None
    return hashlib.sha256(canonical.encode()).digest()


def _execution_facts(nodes, spans, aliases, input_targets):
    ordered = sorted(spans.items(), key=lambda pair: finite_number(pair[1][0].get("startTimeUnixNano"), integer=True) or 0)
    for _ in iter_execution_facts(nodes, ordered, aliases, input_targets):
        pass


def iter_execution_facts(nodes, ordered, aliases, input_targets):
    """Yield updated nodes in call order, including earlier failures resolved by a later call."""
    previous, pending = {}, {}
    for order, (key, (span, attrs)) in enumerate(ordered):
        node = nodes.get(aliases[key])
        if not node:
            continue
        agent = node
        while agent["kind"] != "agent" and agent["parent_id"] in nodes:
            agent = nodes[agent["parent_id"]]
        calls = node["attributes"]
        wrapper = bool(calls.get("nexent.tool.is_executor"))
        dispatched = node["kind"] == "tool" and not wrapper
        rejection = node.get("tool_argument_rejection") if node["kind"] == "phase" else None
        status = "failed" if calls.get("nexent.tool.result.is_error") else node["status"]
        facts = node["_facts"] = {
            "node_id": node["id"], "trace_id": node["source"]["trace_id"], "span_id": node["source"]["span_id"],
            "agent_id": agent["_agent_id"], "agent_version_no": agent["agent_version_no"],
            "agent_node_id": agent["id"] if agent["kind"] == "agent" else None,
            "order": order, "dispatched": dispatched, "executor": wrapper,
            "parent_call_id": calls.get("nexent.tool.parent_call_id"),
            "provider_call_id": calls.get("nexent.tool.provider_call_id"),
            "call_id": calls.get("nexent.call_id"), "request_id": calls.get("nexent.model.request_id"),
            "rejection": rejection, "business_status": "rejected" if rejection else status,
        }
        if not (dispatched or rejection):
            yield node
            continue
        name = rejection.get("tool_name") if rejection else node["name"]
        if not name:
            yield node
            continue
        target = (span["traceId"], agent["id"], name, attrs.get("nexent.attempt_id"))
        target_key = None
        if not attrs.get("input.truncated") and "input" not in node["_availability"]:
            body = node["_bodies"].get("input")
            if isinstance(body, Text) and len(body) < body.char_count:
                target_key = input_targets.get((body.start, body.digest))
            else:
                target_key = _target_key(body)
        if rejection:
            facts["request_id"] = rejection.get("request_id")
            pending.setdefault(target, []).append((facts, target_key))
            yield node
            continue
        before = previous.get(target)
        current = {slot: _body_key(node, attrs, slot) for slot in ("input", "output")}
        if before:
            facts["same_target"] = target_key == before["target"] if target_key and before["target"] else None
            for slot, field in (("input", "parameters_changed"), ("output", "result_changed")):
                old, new = before[slot], current[slot]
                facts[field] = old != new if old is not None and new is not None else None
        previous[target] = dict(current, target=target_key)
        if status in ("failed", "error"):
            pending.setdefault(target, []).append((facts, target_key))
        elif status in ("completed", "success"):
            for failure, prior in pending.pop(target, []):
                if prior is None or target_key is None or (prior and prior != target_key):
                    pending.setdefault(target, []).append((failure, prior))
                else:
                    recovered = nodes[failure["node_id"]]
                    recovered["_facts"]["recovered_by"] = node["id"]
                    yield recovered
        yield node
