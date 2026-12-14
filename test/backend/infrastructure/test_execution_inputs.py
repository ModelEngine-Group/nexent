# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read boundaries for independent execution, including offline startup."""

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def test_runtime_does_not_import_configuration_repositories():
    forbidden = {"model_records", "model_record", "agent_record", "knowledge_search_records",
                 "nl2agent_drafts", "nl2agent_configuration", "tenant_config_record"}
    violations = []
    for path in (ROOT / "backend/runtime").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                prefix = getattr(node, "module", "") or ""
                for item in node.names:
                    name = ".".join(filter(None, (prefix, item.name))).removeprefix("backend.")
                    if name in {
                        "infrastructure.rdb.nl2agent_drafts.authorize_creator_draft",
                        "infrastructure.rdb.knowledge_search_records.read_knowledge_search_actor",
                        "infrastructure.rdb.knowledge_search_records.read_knowledge_search_records",
                        "infrastructure.rdb.knowledge_search_records.read_local_knowledge_by_ids",
                    }:
                        continue
                    if name.startswith("infrastructure.rdb.") and name.split(".")[2] in forbidden:
                        violations.append((path.name, name))
    assert not violations


@pytest.mark.parametrize("tenant", ["", None, "   "])
def test_no_unscoped_execution_model_reads(tenant):
    from infrastructure.rdb import execution_models as port

    with pytest.raises(ValueError):
        port.get_model_by_model_id(1, tenant)
    with pytest.raises(ValueError):
        port.get_model_records({}, tenant)


@pytest.mark.parametrize(("tool", "arguments"), [
    ("save_agent_draft_fields", {"fields": {}, "tenant_id": "different"}),
    ("save_agent_configuration", {"section": "tags", "changes": {}, "user_id": "another"}),
    ("read_agent_configuration", {}),
    ("search_installed_resources", {}),
])
def test_creator_commands_reject_undeclared_arguments_and_operations(tool, arguments):
    from pydantic import ValidationError
    from nexent_agentos.creator_ingress import CreatorDraftCommand

    with pytest.raises(ValidationError, match="Invalid draft command"):
        CreatorDraftCommand(run_id="d" * 32, agent_id=7, tool=tool, arguments=arguments)
