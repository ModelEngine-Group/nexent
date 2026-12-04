# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Validate case-local execution metadata and build the derived registry."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import yaml
from jsonschema import Draft202012Validator

from acceptance_integrity import binding_issues, contract_issues
from test_asset_lib import (
    ValidationIssue, case_index, discover_documents, implementation_hash,
    render_issues, repository_root, case_contract_hash,
)


FRAMEWORKS = {"pytest", "vitest", "playwright", "custom"}
EXECUTION_FIELDS = {"schema_version", "case_id", "implementations", "required_assets", "required_mock_services", "notes", "preparation", "timeout_seconds", "acceptance_bindings", "run_serial"}
IMPLEMENTATION_FIELDS = {"framework", "file", "selector", "profiles"}
# Logical mock-service IDs (legacy schema enum). The suite worker resolves
# the ext-served subset (knowledge-provider / http-fixture / model-provider)
# against the machine-local ext-knowledge configuration at attach time.
LOGICAL_MOCK_SERVICES = {"model-provider", "mcp-server", "knowledge-provider", "memory-provider", "a2a-agent", "http-fixture"}


def _mock_service_issues(execution_path, raw) -> list[ValidationIssue]:
    """Strict dependency declarations: known logical IDs, no duplicates."""
    services = raw.get("required_mock_services", [])
    if not isinstance(services, list) or any(not isinstance(item, str) for item in services):
        return [ValidationIssue(execution_path, "required_mock_services",
                                "required_mock_services must be a list of logical service IDs")]
    issues = []
    if len(set(services)) != len(services):
        issues.append(ValidationIssue(execution_path, "required_mock_services",
                                      "required_mock_services contains duplicates"))
    unknown = [item for item in services if item not in LOGICAL_MOCK_SERVICES]
    if unknown:
        issues.append(ValidationIssue(
            execution_path, "required_mock_services",
            "unknown logical mock service(s): " + ", ".join(sorted(unknown))))
    return issues


def inspect(root: Path, phase: str = "implementation", *, require_preparation_cases=(), case_ids=None) -> tuple[list[ValidationIssue], dict]:
    cases, issues = case_index(discover_documents(root, "cases", case_ids=case_ids))
    entries = {}
    entrypoints: dict[str, str] = {}
    for case_id, (stage, case, case_path) in sorted(cases.items()):
        execution_path = case_path.with_name("execution.yaml")
        record = {
            "case_id": case_id, "feature_id": case.get("feature_id"), "stage": stage,
            "status": case.get("status"), "automation": case.get("automation"),
            "contract_hash": case_contract_hash(stage, case), "execution": None,
        }
        entries[case_id] = record
        def invalid(location, message):
            return ValidationIssue(execution_path, location, message, "CASE_EXECUTION_INVALID", case_id)

        issues.extend(ValidationIssue(case_path, "acceptance", problem, "CASE_EXECUTION_INVALID", case_id)
                      for problem in contract_issues(case))
        if "acceptance" in case:
            record["acceptance"] = case["acceptance"]
        if not execution_path.is_file():
            if phase == "implementation" and case.get("status") == "active" and case.get("automation") == "automated":
                issues.append(ValidationIssue(case_path, case_id, "Active automated case has no execution.yaml",
                                              "CASE_EXECUTION_MISSING", case_id))
            continue
        try:
            raw = yaml.safe_load(execution_path.read_text(encoding="utf-8"))
        except (yaml.YAMLError, UnicodeError):
            issues.append(invalid("", "Invalid execution YAML"))
            continue
        if not isinstance(raw, dict) or set(raw) - EXECUTION_FIELDS or raw.get("schema_version") != "1.0":
            issues.append(invalid("", "Invalid execution document fields or version"))
            continue
        if raw.get("case_id") != case_id:
            issues.append(invalid("case_id", "Execution Case ID differs from its directory"))
        issues.extend(invalid(issue.location, issue.message) for issue in _mock_service_issues(execution_path, raw))
        required_acceptance = phase == "implementation" and case.get("automation") == "automated"
        issues.extend(invalid("acceptance_bindings", problem)
                      for problem in binding_issues(case, raw.get("acceptance_bindings"), required=required_acceptance))
        run_serial = raw.get("run_serial")
        if "run_serial" in raw and (stage != "D1" or not isinstance(run_serial, bool)):
            issues.append(invalid("run_serial", "Serial scheduling requires a boolean on a D1 case"))
        timeout_seconds = raw.get("timeout_seconds")
        if timeout_seconds is not None and (type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 7200):
            issues.append(invalid("timeout_seconds", "Case timeout must be an integer from 1 to 7200 seconds"))
        if case.get("status") in {"retired", "skipped_by_policy", "manual"}:
            issues.append(invalid("", "Inactive or manual case must not have executable metadata"))
        if (phase == "implementation"
                and stage != "D1" and case.get("status") == "active"
                and "preparation" not in raw):
            issues.append(ValidationIssue(execution_path, "preparation",
                                          "Active online case requires an explicit preparation declaration",
                                          "CASE_PREPARATION_MISSING", case_id))
        implementations = raw.get("implementations")
        if not isinstance(implementations, list) or not implementations:
            issues.append(invalid("implementations", "At least one implementation is required"))
            continue
        normalized = []
        for index, item in enumerate(implementations):
            if not isinstance(item, dict) or set(item) - IMPLEMENTATION_FIELDS or not {"framework", "file", "selector"}.issubset(item):
                issues.append(invalid(f"implementations/{index}", "Invalid implementation fields"))
                continue
            if (not isinstance(item["framework"], str) or item["framework"] not in FRAMEWORKS
                    or not isinstance(item["file"], str) or not isinstance(item["selector"], str)):
                issues.append(invalid(f"implementations/{index}", "Invalid framework, file or selector"))
                continue
            if index == 0:
                resolved = (execution_path.parent / item["file"]).resolve()
                allowed = resolved.parent == execution_path.parent.resolve()
            else:
                resolved = (root / item["file"]).resolve()
                allowed = resolved.is_relative_to((root / "test-e2e/infra").resolve())
            if not allowed or not resolved.is_relative_to(root.resolve()):
                issues.append(ValidationIssue(execution_path, f"implementations/{index}", "Script path escapes its allowed directory"))
                continue
            if not resolved.is_file():
                issues.append(ValidationIssue(execution_path, f"implementations/{index}", "Implementation file does not exist",
                                              "CASE_SCRIPT_MISSING", case_id))
                continue
            content = resolved.read_text(encoding="utf-8", errors="replace")
            if index == 0 and item["selector"] not in content:
                issues.append(ValidationIssue(execution_path, f"implementations/{index}", "Primary script lacks its selector",
                                              "CASE_SELECTOR_MISSING", case_id))
            relative = resolved.relative_to(root).as_posix()
            if index == 0:
                previous = entrypoints.setdefault(relative, case_id)
                if previous != case_id:
                    issues.append(ValidationIssue(execution_path, relative, f"Primary script is also owned by {previous}"))
            normalized.append({"framework": item["framework"], "file": relative,
                               "selector": item["selector"],
                               **({"profiles": item["profiles"]} if item.get("profiles") else {})})
        if normalized and len(normalized) == len(implementations):
            record["execution"] = {
                "implementations": normalized,
                "implementation_hash": implementation_hash(root, normalized),
                "required_assets": raw.get("required_assets", []),
                "required_mock_services": raw.get("required_mock_services", []),
            }
            if stage == "D1" and isinstance(run_serial, bool):
                record["execution"]["run_serial"] = run_serial
            if "acceptance_bindings" in raw:
                record["execution"]["acceptance_bindings"] = raw["acceptance_bindings"]
            if isinstance(timeout_seconds, int) and not isinstance(timeout_seconds, bool) and 1 <= timeout_seconds <= 7200:
                record["execution"]["timeout_seconds"] = timeout_seconds
            if "preparation" in raw:
                schema = json.loads((root / "test-e2e/infra/schemas/preparation.schema.json").read_text(encoding="utf-8"))
                errors = list(Draft202012Validator(schema).iter_errors(raw["preparation"]))
                if errors:
                    issues.append(invalid("preparation", "Invalid preparation declaration"))
                else:
                    record["execution"]["preparation"] = raw["preparation"]
    registry = {"schema_version": "1.0", "cases": [entries[key] for key in sorted(entries)]}
    from deployment_exceptions import CATALOG, catalog
    try:
        catalog(root, registry["cases"] if case_ids is None else None)
    except (ValueError, OSError, yaml.YAMLError):
        issues.append(ValidationIssue(root / CATALOG, "deployment_exceptions",
                                      "Invalid deployment exception catalog or Case/profile reference"))
    return issues, registry


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--phase", choices=("design", "implementation"), default="implementation")
    parser.add_argument("--write-registry", action="store_true")
    args = parser.parse_args()
    root = repository_root(args.root)
    issues, registry = inspect(root, args.phase)
    if issues:
        print(render_issues(root, issues))
        return 1
    if args.write_registry:
        output = root / "test-e2e/infra/generated/registry.json"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(registry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Execution metadata valid: {len(registry['cases'])} cases, "
          f"{sum(bool(item['execution']) for item in registry['cases'])} implementations")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
