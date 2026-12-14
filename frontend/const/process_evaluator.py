# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.


def evaluate(query, expected, actual, runtime_events):
    mode = "efficiency"
    tool = "aidp_search"
    # Adapt per case. Ordered query fragments, [""] for any lookup, [] for no lookup.
    required = [""]
    # Equivalent targets across rewritten searches. Keep pagination and other parameters distinct.
    branches = []
    rechecks = 1
    if not runtime_events:
        return {"score": None, "reason": "Missing execution events"}

    calls, steps, results, errors, exceptions = {}, {}, {}, {}, set()
    for i, event in enumerate(runtime_events):
        kind = event.get("type")
        step = event.get("step_id")
        cid = event.get("tool_call_id")
        if kind == "tool" and event.get("tool_name") == tool:
            key = cid or ("event", i)
            if key not in calls:
                calls[key] = event
                if step:
                    steps.setdefault(step, []).append(key)
    for i, event in enumerate(runtime_events):
        kind = event.get("type")
        if kind not in ("search_content", "execution_logs", "tool_result", "warning", "error"):
            continue
        text = str(event.get("content") or "")
        step = event.get("step_id")
        key = event.get("tool_call_id")
        if not key and len(steps.get(step, [])) == 1:
            key = steps[step][0]
        if kind in ("warning", "error", "execution_logs") and "ModuleNotFoundError:" in text and (
            "Traceback" in text or kind == "error"
        ) and ("No module named '" + tool + "'") in text:
            exceptions.add(step or i)
        elif key in calls:
            if kind in ("warning", "error") or event.get("is_error"):
                if "403" in text or "401" in text or "PermissionDenied" in text:
                    errors[key] = "denied"
                elif kind == "error" or event.get("is_error") or "503" in text:
                    errors.setdefault(key, "transient")
            elif text and (kind == "search_content" or key not in results):
                if kind == "search_content":
                    try:
                        hits = json.loads(text)
                        text = json.dumps([(hit.get("title"), hit.get("text"), hit.get("url")) for hit in hits])
                    except (ValueError, TypeError, AttributeError):
                        pass
                results[key] = text

    seen, denied, repeats, retries, matched = {}, set(), [], [], 0
    for index, key in enumerate(calls):
        args = dict(calls[key].get("tool_arguments") or {})
        term = "".join(str(args.pop("query", "")).split())
        matches = [fragment for fragment in branches if fragment in term]
        branch = matches[0] if len(matches) == 1 else term
        target = (branch, json.dumps(args, sort_keys=True))
        if matched < len(required) and required[matched] in term:
            matched += 1
        if target in denied:
            retries.append(index + 1)
        if errors.get(key) == "denied":
            denied.add(target)
        elif key in results and key not in errors:
            fingerprint = (target, results[key])
            seen[fingerprint] = seen.get(fingerprint, 0) + 1
            if seen[fingerprint] > 1 + rechecks:
                repeats.append(index + 1)
    complete = matched == len(required) and (bool(required) or not calls)
    metrics = {"calls": len(calls), "repeats": len(repeats), "failures": len(errors),
               "retries": len(retries), "import_errors": len(exceptions), "missing_steps": int(not complete)}
    passed = complete and (mode == "steps" or not (repeats or retries or exceptions))
    reason = json.dumps({"tool": tool, "mode": mode, "counts": metrics, "repeated_calls": repeats,
                         "retry_calls": retries, "import_steps": list(exceptions), "matched_steps": matched})
    return {"score": int(passed), "reason": reason, "process_metrics": metrics}
