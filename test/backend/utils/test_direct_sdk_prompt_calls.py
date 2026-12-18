# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""D1 checks that Backend resolves SDK resources without type aliases."""

import ast
from pathlib import Path

from test.common.source_files import iter_project_python_files

ROOT = Path(__file__).parents[3]


def test_ut_be_fps_005_backend_has_no_generic_template_type_adapter():
    """UT-BE-FPS-005: Backend call sites name actual SDK resources."""
    source = (ROOT / "agent_execution/preparation/prompt_catalog.py").read_text(encoding="utf-8")
    assert "def get_prompt_template(" not in source
    assert "load_prompt_template" not in source

    for root in (ROOT / "backend", ROOT / "agent_execution"):
        for file in iter_project_python_files(root):
            text = file.read_text(encoding="utf-8")
            assert "get_prompt_template(" not in text, file


def test_ut_be_fps_006_production_prompt_loads_use_relative_paths():
    """UT-BE-FPS-006: each production call uses the two-argument API."""
    for root in (ROOT / "backend", ROOT / "agent_execution", ROOT / "sdk/nexent/core"):
        for file in iter_project_python_files(root):
            tree = ast.parse(file.read_text(encoding="utf-8-sig"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                    continue
                if node.func.id == "load_prompt":
                    assert len(node.args) == 2, f"{file}:{node.lineno}"


def test_ut_be_fps_007_production_calls_use_new_prompt_layout():
    """UT-BE-FPS-007: production paths no longer name retired resource folders."""
    obsolete = (
        '"generation/', '"skill/', '"agent/managed"', '"agent/manager"',
        '"agent/nl2agent"', '"meta/nl2skills_',
    )
    for root in (ROOT / "backend", ROOT / "agent_execution", ROOT / "sdk/nexent/core"):
        for file in iter_project_python_files(root):
            source = file.read_text(encoding="utf-8-sig")
            if "load_prompt" not in source:
                continue
            for old_path in obsolete:
                assert old_path not in source, (file, old_path)
