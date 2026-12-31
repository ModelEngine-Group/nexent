# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Enforce PR coverage against the exact base using Codecov's line counts."""

import argparse
import json
import logging
import re
import subprocess
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree


logger = logging.getLogger(__name__)


def _git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args])


def _source_module(path: str) -> str | None:
    parts = Path(path).parts
    if not parts or not path.endswith(".py"):
        return None
    if parts[0] == "backend":
        return "/".join(parts[:2]) if len(parts) > 2 else "backend"
    if parts[0] == "sdk":
        return "sdk"
    return None


def _coverage_lines(report: Path) -> dict[str, dict[int, bool]]:
    lines = {}
    for file in ElementTree.parse(report).iter("class"):
        lines[file.attrib["filename"]] = {
            int(line.attrib["number"]): int(line.attrib["hits"]) > 0
            and line.get("condition-coverage", "100%").split()[0] == "100%"
            for line in file.findall("./lines/line")
        }
    return lines


def _module_totals(files: dict[str, tuple[int, int]]) -> dict[str, tuple[int, int]]:
    hits: Counter[str] = Counter()
    totals: Counter[str] = Counter()
    for filename, (covered, total) in files.items():
        if module := _source_module(filename):
            hits[module] += covered
            totals[module] += total
    return {module: (hits[module], total) for module, total in totals.items()}


def _changed_lines(base: str, path: str) -> set[int]:
    diff = _git("diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--unified=0", base, "HEAD", "--", path)
    lines = set()
    for start, count in re.findall(rb"^@@ .* \+(\d+)(?:,(\d+))? @@", diff, flags=re.MULTILINE):
        first = int(start)
        lines.update(range(first, first + (int(count) if count else 1)))
    return lines


def check_coverage(report: Path, baseline: Path, base: str) -> bool:
    if baseline.suffix == ".xml":
        base_files = {name: (sum(lines.values()), len(lines)) for name, lines in _coverage_lines(baseline).items()}
    else:
        base_report = json.loads(baseline.read_text(encoding="utf-8"))
        if not base_report.get("commit_file_url", "").rstrip("/").endswith(f"/commit/{base}/tree"):
            raise ValueError("Codecov baseline does not match the PR merge base")
        base_files = {row["name"]: (row["totals"]["hits"], row["totals"]["lines"]) for row in base_report["files"]}
    if not any(total for _, total in base_files.values()):
        raise ValueError("Baseline contains no project coverage")

    paths = [p.decode("utf-8", "surrogateescape") for p in _git(
        "diff", "--no-renames", "--name-only", "-z", base, "HEAD", "--",
    ).split(b"\0") if p]
    head = _coverage_lines(report)
    current = _module_totals({name: (sum(lines.values()), len(lines)) for name, lines in head.items()})
    previous = _module_totals(base_files)
    project_hits = sum(sum(lines.values()) for lines in head.values())
    project_lines = sum(map(len, head.values()))
    if project_lines:
        logger.info("Project coverage: %.2f%% (%s/%s)", 100 * project_hits / project_lines, project_hits, project_lines)
    changed_sources = {path for path in paths if _source_module(path)}
    affected = {_source_module(path) for path in changed_sources}
    if any(path.startswith(("test/backend/", "test/sdk/", "test/ext_components/")) for path in paths):
        affected.update(module for module in previous.keys() | current.keys() if previous.get(module) != current.get(module))

    patch_hits = patch_total = 0
    passed = True
    for path in sorted(changed_sources):
        if not Path(path).is_file():
            continue
        if path not in head:
            logger.error("Missing coverage data for changed source file %s", path)
            passed = False
            continue
        measured = head[path]
        patch = sorted(_changed_lines(base, path) & measured.keys())
        missing = [str(line) for line in patch if not measured[line]]
        patch_total += len(patch)
        patch_hits += len(patch) - len(missing)
        if missing:
            logger.info("Uncovered patch lines in %s: %s", path, ", ".join(missing))
    if patch_total:
        logger.info("PR patch coverage: %.2f%% (%s/%s), target 90%%", 100 * patch_hits / patch_total, patch_hits, patch_total)
        if patch_hits * 10 < patch_total * 9:
            passed = False

    for module in sorted(affected):
        old_hits, old_total = previous.get(module, (0, 0))
        new_hits, new_total = current.get(module, (0, 0))
        if old_total and new_total:
            logger.info("%s coverage: %.2f%% → %.2f%%", module, 100 * old_hits / old_total, 100 * new_hits / new_total)
            if new_hits * old_total < old_hits * new_total:
                logger.error("Coverage dropped in %s", module)
                for path in sorted(base_files.keys() | head.keys()):
                    if _source_module(path) != module or not Path(path).is_file():
                        continue
                    before, total = base_files.get(path, (0, 0))
                    lines = head.get(path, {})
                    if total and (not lines or sum(lines.values()) * total < before * len(lines)):
                        logger.error("  %s (%s/%s → %s/%s)", path, before, total, sum(lines.values()), len(lines))
                passed = False
    return passed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("base")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    raise SystemExit(0 if check_coverage(args.report, args.baseline, args.base) else 1)
