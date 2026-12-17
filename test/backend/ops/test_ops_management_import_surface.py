# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Keep the Ops image independent from Management."""
import ast
from pathlib import Path


def test_ops_and_permission_do_not_import_management():
    backend = Path(__file__).resolve().parents[3] / "backend"
    violations = []
    for package in ("ops", "permission"):
        for source in (backend / package).rglob("*.py"):
            for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    modules = [item.name for item in node.names]
                elif isinstance(node, ast.ImportFrom):
                    modules = [f"{node.module}.{item.name}" for item in node.names]
                elif (isinstance(node, ast.Call) and node.args
                      and ast.unparse(node.func) in {"import_module", "importlib.import_module", "__import__"}
                      and isinstance(node.args[0], ast.Constant)):
                    modules = [str(node.args[0].value)]
                else:
                    continue
                for module in modules:
                    if module.removeprefix("backend.").split(".")[0] == "management":
                        violations.append((source, node.lineno, module))
    assert not violations
