# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Validate the case-centric formal test assets and their generated views."""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

import generate_excel
import generate_feature_links
import validate_cases
import validate_changes
import validate_execution
import validate_features
import validate_traceability
import ownership_catalog
from test_asset_lib import ValidationIssue, case_index, change_index, discover_documents, render_issues, repository_root


def validate(root: Path, phase: str, regenerate: bool,
             require_acceptance_cases: list[str] | None = None,
             require_ut_changes: list[str] | None = None,
             require_preparation_cases: list[str] | None = None, *, daily=False, registry_out=None) -> list[ValidationIssue]:
    if daily and regenerate:
        raise ValueError("Daily validation must not regenerate repository assets")
    issues: list[ValidationIssue] = []
    issues.extend(validate_features.validate(root))
    issues.extend(validate_cases.validate(root))
    issues.extend(validate_changes.validate(root))
    issues.extend(validate_traceability.validate(root))
    issues.extend(ownership_catalog.validate(root))
    changes, _ = change_index(discover_documents(root, "changes"))
    for change_id in require_ut_changes or []:
        if change_id not in changes:
            issues.append(ValidationIssue(root / "test-e2e/changes", change_id, "Selected UT Change does not exist"))
        elif "traditional_ut" not in changes[change_id]:
            issues.append(ValidationIssue(root / "test-e2e/changes", change_id, "Current product Change requires traditional_ut assessment"))
    for change_id, change in changes.items():
        if "traditional_ut" in change:
            for problem in validate_changes.traditional_ut_issues(root, change["traditional_ut"], phase, typed_missing=True):
                issues.append(ValidationIssue(root / "test-e2e/changes", change_id,
                                              problem.message if isinstance(problem, ValidationIssue) else problem,
                                              problem.code if isinstance(problem, ValidationIssue) else "UNCLASSIFIED"))
    if require_acceptance_cases:
        cases, _ = case_index(discover_documents(root, "cases"))
        for case_id in require_acceptance_cases:
            if case_id not in cases:
                issues.append(ValidationIssue(root / "test-e2e/cases", case_id, "Selected acceptance Case does not exist"))
            else:
                _, case, path = cases[case_id]
                if not case.get("acceptance"):
                    issues.append(ValidationIssue(path, "acceptance", "Current-change Case requires explicit acceptance obligations"))
    if require_preparation_cases:
        cases, _ = case_index(discover_documents(root, "cases"))
        for case_id in require_preparation_cases:
            if case_id not in cases:
                issues.append(ValidationIssue(root / "test-e2e/cases", case_id, "Selected preparation Case does not exist"))
    execution_issues, registry = validate_execution.inspect(
        root, phase, require_preparation_cases=require_preparation_cases or ())
    if registry_out is not None:
        registry_out.update(registry)
    issues.extend(execution_issues)
    scope_file = root / "test-e2e/infra/config/docker-daily-exclusions.yaml"
    if scope_file.is_file():
        from daily_docker import docker_exclusions
        import yaml
        try:
            docker_exclusions(root, registry["cases"])
        except (ValueError, yaml.YAMLError) as error:
            issues.append(ValidationIssue(scope_file, "", str(error)))
    from validation_policy import report
    if issues:
        if not daily or not report(root, issues, registry["cases"])["ready"]:
            return issues
    for path, expected in generate_feature_links.expected_pages(root).items():
        if regenerate:
            path.write_text(expected, encoding="utf-8")
        elif not path.is_file() or path.read_text(encoding="utf-8") != expected:
            issues.append(ValidationIssue(path, "", "Generated Feature navigation is missing or stale", "DERIVED_VIEW_STALE"))
    registry_path = root / "test-e2e/infra/generated/registry.json"
    expected_registry = json.dumps(registry, ensure_ascii=False, indent=2) + "\n"
    if regenerate:
        registry_path.parent.mkdir(parents=True, exist_ok=True)
        registry_path.write_text(expected_registry, encoding="utf-8")
    elif registry_path.is_file() and registry_path.read_text(encoding="utf-8") != expected_registry:
        issues.append(ValidationIssue(registry_path, "", "Generated execution registry is stale", "DERIVED_VIEW_STALE"))
    excel_path = root / "test-e2e/infra/generated/Nexent_测试基线.xlsx"
    if regenerate:
        generate_excel.write_workbook(root, excel_path)
    elif daily and report(root, issues, registry["cases"])["blocked_cases"]:
        # The Excel reader consumes raw execution metadata. It must not turn a
        # scoped parse/declaration failure back into a global launch failure.
        issues.append(ValidationIssue(excel_path, "", "Excel comparison unavailable while Case execution metadata is blocked",
                                      "DERIVED_VIEW_STALE"))
    else:
        with tempfile.TemporaryDirectory() as temporary_directory:
            expected = Path(temporary_directory) / "expected.xlsx"
            generate_excel.write_workbook(root, expected)
            if excel_path.is_file() and generate_excel.workbook_snapshot(expected) != generate_excel.workbook_snapshot(excel_path):
                issues.append(ValidationIssue(excel_path, "", "Generated Excel view is stale", "DERIVED_VIEW_STALE"))
    return issues


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--phase", choices=("design", "implementation"), default="implementation")
    parser.add_argument("--generate", action="store_true")
    parser.add_argument("--daily-report", type=Path,
                        help="Write a typed Daily preflight report outside the checkout; never generate views")
    parser.add_argument("--require-acceptance-case", action="append", default=[], metavar="CASE_ID",
                        help="Require obligation metadata for an added or acceptance-modified Case; repeat per Case")
    parser.add_argument("--require-ut-change", action="append", default=[], metavar="CHANGE_ID",
                        help="Require traditional UT assessment for a current product Change; repeat per Change")
    parser.add_argument("--require-preparation-case", action="append", default=[], metavar="CASE_ID",
                        help="Require an explicit preparation declaration for a changed online Case; repeat per Case")
    args = parser.parse_args()
    root = repository_root(args.root)
    if args.daily_report:
        if args.generate or args.phase != "implementation" or args.daily_report.resolve().is_relative_to(root):
            parser.error("Daily reports require implementation mode, no generation, and an output outside the checkout")
        from suite_runtime import save
        from validation_policy import report
        try:
            registry = {}
            issues = validate(root, args.phase, False, args.require_acceptance_case, args.require_ut_change,
                              args.require_preparation_case, daily=True, registry_out=registry)
            if "cases" not in registry:
                execution_issues, registry = validate_execution.inspect(root)
                issues = list(dict.fromkeys([*issues, *execution_issues]))
        except Exception as exc:
            # Unknown parser/IO failures are global; do not expose arbitrary YAML values.
            issues = [ValidationIssue(root / "test-e2e", "", f"Asset inspection failed ({type(exc).__name__})")]
            registry = {"cases": []}
        validation = report(root, issues, registry["cases"])
        save(args.daily_report, validation)
        print(render_issues(root, issues) if issues else "Daily asset validation passed.")
        return 0 if validation["ready"] else 1
    issues = validate(root, args.phase, args.generate, args.require_acceptance_case, args.require_ut_change,
                      args.require_preparation_case)
    if issues:
        print(render_issues(root, issues))
        print(f"Case-centric validation failed with {len(issues)} issue(s).")
        return 1
    print("Case-centric formal test asset validation passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
