# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Regression guards for canonical ownership and relocation-sensitive resources."""

import ast
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / "backend"
CREATOR_MODULES = {
    "nl2agent/configuration",
    "nl2agent/knowledge_recommendations",
    "nl2agent/prompt_service",
    "nl2agent/resource_flow",
}


def test_creator_services_are_owned_by_agent_management():
    services_dir = BACKEND / "management/services/agent"
    assert (ROOT / "infrastructure/redis/nl2agent_state.py").is_file()
    for module in CREATOR_MODULES:
        assert (services_dir / f"{module}.py").is_file()
    for retired in (
        "adapters", "assets", "configs", "http", "memory_provider_plugins",
        "scripts", "services", "tool_collection", "utils",
    ):
        assert not any(p.is_file() and "__pycache__" not in p.parts for p in (BACKEND / retired).rglob("*"))
    assert (BACKEND / "runtime/api/application.py").is_file()
    assert (BACKEND / "gateway/application.py").is_file()
    assert not (BACKEND / "gateway/api").exists()
    assert (BACKEND / "management/api/northbound/routes.py").is_file()
    assert (BACKEND / "runtime/api/__init__.py").is_file()


def test_production_imports_use_canonical_owners():
    unexpected = []
    paths = subprocess.check_output(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "backend"], cwd=ROOT, text=True,
    ).splitlines()
    for relative in paths:
        path = ROOT / relative
        if path.suffix != ".py" or not path.is_file():
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
            if isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            else:
                continue
            for name in names:
                name = name.removeprefix("backend.")
                if name.split(".")[0] in {"utils", "services", "adapters", "tool_collection", "configs"}:
                    unexpected.append((path.relative_to(ROOT).as_posix(), name))
    assert unexpected == []


def test_relocated_service_implementations_stay_below_1500_lines():
    """Keep the original service/helper migration budget on its owned files."""
    paths = []
    for directory in ("management/services", "management/utils", "infrastructure"):
        paths.extend((BACKEND / directory).rglob("*.py"))
    # These shared contracts belonged to the service migration. Later API/DB
    # relocations have separate ownership checks in test_api_db_directory_architecture.
    paths.extend(BACKEND / "contracts" / name for name in (
        "__init__.py", "integration/a2a.py", "agent/requests.py", "agent/automation.py", "file/upload.py",
        "knowledge/scope.py", "model/requests.py", "constants/constants.py", "system/tag.py",
    ))
    oversized = {}
    for path in paths:
        count = len(path.read_text(encoding="utf-8").splitlines())
        if count > 1500:
            oversized[path.relative_to(ROOT).as_posix()] = count
    assert oversized == {}


def test_plugin_root_still_resolves_to_backend_resources():
    from plugins.memory import loader as plugins
    from plugins.memory import loader as management_plugins

    assert management_plugins.BUILTIN_MEMORY_PROVIDER_PLUGINS_DIR == plugins.BUILTIN_MEMORY_PROVIDER_PLUGINS_DIR
    assert plugins.BUILTIN_MEMORY_PROVIDER_PLUGINS_DIR == BACKEND / "plugins/memory"
    assert plugins.BUILTIN_MEMORY_PROVIDER_PLUGINS_DIR.is_dir()


def test_langchain_root_still_resolves_to_backend_tools():
    path = BACKEND / "management/services/tool/langchain.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    assignment = next(node for node in tree.body if isinstance(node, ast.Assign)
                      and any(isinstance(target, ast.Name) and target.id == "LANGCHAIN_TOOLS_DIR"
                              for target in node.targets))
    import os

    value = eval(compile(ast.Expression(assignment.value), str(path), "eval"),
                 {"Path": Path, "os": os, "str": str, "__file__": str(path)})
    assert Path(value) == BACKEND / "tools/langchain"


def test_partitioned_modules_have_no_initialization_import_cycles():
    modules = {}
    for package in ("evaluation", "repository/agent", "mcp", "tool"):
        for path in (BACKEND / "management/services" / package).rglob("*.py"):
            name = path.relative_to(BACKEND).with_suffix("").as_posix().replace("/", ".")
            modules[name] = ast.parse(path.read_text(encoding="utf-8"))
    graph = {name: set() for name in modules}
    for name, tree in modules.items():
        for node in tree.body:
            if isinstance(node, ast.ImportFrom):
                targets = [node.module] + [f"{node.module}.{alias.name}" for alias in node.names]
            elif isinstance(node, ast.Import):
                targets = [alias.name for alias in node.names]
            else:
                continue
            graph[name].update(target for target in targets if target in modules)

    visited = set()

    def visit(name, active):
        assert name not in active, f"Module initialization cycle through {name}"
        if name in visited:
            return
        for dependency in graph[name]:
            visit(dependency, active | {name})
        visited.add(name)

    for name in graph:
        visit(name, set())
