# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Formal model service relocation contracts."""

import ast
import importlib.util
import sys
from pathlib import Path

import pytest

pytestmark = [pytest.mark.case_id("MSRF-D1-001"), pytest.mark.stage("D1")]


ROOT = Path(__file__).resolve().parents[3]
MANAGEMENT = ROOT / "backend/management/services/model"
RUNTIME = ROOT / "backend/runtime/model"
MODULES = {
    **{f"management.services.model.{name}": MANAGEMENT / f"{name}.py" for name in (
        "management", "provider", "registry", "health", "probe", "resolver", "capacity", "reasoning", "commands",
    )},
    **{f"runtime.model.{name}": RUNTIME / f"{name}.py" for name in (
        "health", "probe", "profile_probe", "inference",
    )},
}
OLD_SUFFIXES = {
    "model_management_service",
    "model_provider_service",
    "model_health_service",
    "model_capacity_suggestion_service",
    "model_gateway_service",
}
OLD_IMPORTS = {
    *("services." + name for name in OLD_SUFFIXES),
    "services." + "providers",
    *("utils." + name for name in ("model_name_utils", "llm_utils", "reasoning")),
}


def _python_sources(folder):
    """Avoid caches and local dependency directories."""
    for path in (ROOT / folder).rglob("*.py"):
        if not any(
            part in {".venv", "venv", "__pycache__"} or part.startswith("pytest-cache")
            for part in path.parts
        ):
            yield path


def _tree(path):
    return ast.parse(path.read_text(encoding="utf-8-sig"))


def test_msrf_d1_001():
    """MSRF-D1-001: enforce ownership, size and acyclic dependencies."""
    for path in MODULES.values():
        assert path.is_file(), path
    for name in ("registry", "provider"):
        assert not (RUNTIME / f"{name}.py").exists()
    for name in ("adapter", "names", "invocation"):
        assert not (MANAGEMENT / f"{name}.py").exists()
    assert not list((ROOT / "backend/services").glob("model_*_service.py"))
    assert not list((ROOT / "backend/services/providers").glob("*.py"))
    for name in ("model_name_utils", "llm_utils", "reasoning"):
        assert not (ROOT / "backend/utils" / (name + ".py")).exists()

    for folder in (MANAGEMENT, RUNTIME):
        for path in folder.rglob("*.py"):
            assert len(path.read_text(encoding="utf-8-sig").splitlines()) <= 1500, path
    assert len((ROOT / "backend/contracts/model/requests.py").read_text(encoding="utf-8").splitlines()) <= 1500

    for folder in ("backend", "sdk", "test", "test-e2e"):
        for path in _python_sources(folder):
            for node in ast.walk(_tree(path)):
                if isinstance(node, ast.ImportFrom):
                    module = (node.module or "").removeprefix("backend.")
                    assert not any(
                        module == old or module.startswith(old + ".")
                        for old in OLD_IMPORTS
                    ), path
                    if module in {"services", "utils"}:
                        assert not any(
                            a.name
                            in OLD_SUFFIXES
                            | {"llm_utils", "model_name_utils", "reasoning"}
                            for a in node.names
                        ), path
                    if module == "management.services.configuration.tenant.settings":
                        assert not any(
                            a.name == "get_model_name_from_config" for a in node.names
                        ), path
                elif isinstance(node, ast.Import):
                    assert not any(
                        a.name.removeprefix("backend.") in OLD_IMPORTS
                        for a in node.names
                    ), path

    graph = {name: set() for name in MODULES}
    for name, path in MODULES.items():
        for node in ast.walk(_tree(path)):
            if isinstance(node, ast.ImportFrom):
                module = node.module or ""
                if node.level:
                    module = importlib.util.resolve_name("." * node.level + module, name.rpartition(".")[0])
                imports = {module, *(f"{module}.{alias.name}" for alias in node.names)}
            elif isinstance(node, ast.Import):
                imports = {alias.name for alias in node.names}
            else:
                continue
            graph[name].update(imported.removeprefix("backend.") for imported in imports
                               if imported.removeprefix("backend.") in graph)
        assert name not in graph[name]

    def visit(name, active, visited):
        assert name not in active, f"Import cycle through {name}"
        if name in visited:
            return
        for dependency in graph[name]:
            visit(dependency, active | {name}, visited)
        visited.add(name)

    for name in graph:
        visit(name, set(), set())

    name_modules = {
        "contracts.model.names": ROOT / "backend/contracts/model/names.py",
        "nexent.core.model_service.compatibility.model_names":
            ROOT / "sdk/nexent/core/model_service/compatibility/model_names.py",
    }
    for path in name_modules.values():
        for node in ast.walk(_tree(path)):
            if isinstance(node, ast.ImportFrom):
                assert node.module in name_modules or node.module.split(".")[0] in sys.stdlib_module_names, path
            elif isinstance(node, ast.Import):
                assert all(a.name.split(".")[0] in sys.stdlib_module_names for a in node.names), path
