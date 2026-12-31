# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Keep application and HTTP dependencies out of persistence adapters."""

import ast
from pathlib import Path


def test_storage_adapters_are_independent_of_service_hosts():
    root = Path(__file__).resolve().parents[3] / "infrastructure"
    forbidden = {"management", "runtime", "gateway", "ops", "web", "fastapi", "starlette"}
    violations = []
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and not node.level:
                names = [node.module]
            else:
                continue
            for name in names:
                if name.split(".")[0] in forbidden:
                    violations.append((path.relative_to(root), node.lineno, name))
    assert not violations
