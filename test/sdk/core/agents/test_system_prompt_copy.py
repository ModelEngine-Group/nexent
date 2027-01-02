# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""D1 checks for concise bilingual system-prompt prose."""

import ast
from pathlib import Path
import re

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[4]
PROMPTS = ROOT / "sdk/nexent/core/prompts"
TOOLS = ROOT / "sdk/nexent/core/tools"
TOOL_DESCRIPTION_MIGRATION = (
    ROOT / "deploy/sql/migrations/v2.10.0_merged_migrations.sql"
)


def _prompt(language: str, name: str) -> dict:
    return yaml.safe_load((PROMPTS / language / name).read_text(encoding="utf-8"))


def _tool_text(filename: str, class_name: str, field: str) -> str:
    owner = ROOT / "backend/tools/mcp/nl2agent" if filename == "plan_tools.py" else TOOLS
    tree = ast.parse((owner / filename).read_text(encoding="utf-8"))
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == class_name)
    value = next(
        node.value for node in cls.body
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == field for target in node.targets
        )
    )
    return ast.literal_eval(value)


def _seed_description(tool_name: str, field: str) -> str:
    sql = TOOL_DESCRIPTION_MIGRATION.read_text(encoding="utf-8")
    marker = "-- Source migration: v2.10_022_tool_description_i18n.sql\n"
    sql = sql.split(marker, 1)[1].split("-- Source migration: ", 1)[0]
    match = re.search(
        rf"\(\s*'{re.escape(tool_name)}'\s*,\s*'[A-Za-z0-9_]+'\s*,"
        r"\s*'((?:[^']|'')*)'\s*,\s*'((?:[^']|'')*)'",
        sql,
        re.S,
    )
    assert match is not None, f"Missing seed row for {tool_name}"
    index = {"description": 1, "description_en": 1, "description_zh": 2}[field]
    return match.group(index).replace("''", "'")


@pytest.mark.parametrize("language,old_clause", [
    ("zh", "也不要用 final_answer 征求输入"),
    ("en", "or use final_answer to solicit input"),
])
def test_ut_sdk_fps_030_clarification_keeps_only_no_repeat_rule(language, old_clause):
    policy = _prompt(language, "agent/human_interaction.yaml")["clarification_policy"]
    assert old_clause not in policy
    assert ("不要重复这些问题" if language == "zh" else "Do not repeat the questions") in policy


@pytest.mark.parametrize("language", ["zh", "en"])
def test_ut_sdk_fps_031_one_complete_code_block_per_step(language):
    role = _prompt(language, "cores/smolagents/chat.yaml")["system_sections"]
    worker = {**role, **_prompt(language, "cores/smolagents/chat.yaml")["worker_sections"]}
    for sections in (role, worker):
        text = sections["execution_flow"] + sections["code_norms"]
        assert "<code>" in text
        assert ("多个代码块将被视为同一个代码块" if language == "zh" else "multiple code blocks are treated as one code block") in text.lower()
        assert ("必须相邻" if language == "zh" else "consecutively with whitespace only") not in text


@pytest.mark.parametrize("language", ["zh", "en"])
def test_truncated_print_guidance_reuses_saved_text(language):
    prompt = _prompt(language, "cores/smolagents/chat.yaml")
    for role in ("system_sections", "worker_sections"):
        rules = prompt[role]["code_norms"]
        assert "len(result)" in rules and "result[start:end]" in rules
        assert ("不要重复调用" if language == "zh" else "do not repeat the tool call") in rules


@pytest.mark.parametrize(("language", "field"), [("en", "description"), ("zh", "description_zh")])
def test_ut_sdk_fps_032_parallel_example_is_owned_by_the_code_protocol(language, field):
    text = _seed_description("parallel_executor", field)
    assert "<code>" not in text and "parallel_executor(" not in text
    guidance = _prompt(language, "cores/smolagents/chat.yaml")["builtin_tools"]["parallel_executor"]
    [sample] = re.findall(r"`(parallel_executor\(.*?\))`", guidance)
    assert ast.parse(sample, mode="eval").body.func.id == "parallel_executor"
    assert "knowledge_base_search" not in sample


@pytest.mark.parametrize("language", ["zh", "en"])
def test_ut_sdk_fps_033_fixed_tool_call_examples_are_structured(language):
    role = _prompt(language, "cores/smolagents/chat.yaml")["system_sections"]
    policy = _prompt(language, "cores/shared/code_clarification.yaml")["call"]
    assert re.search(r"<code>\s*tool_name\(", role["code_norms"])
    assert not re.search(r"\b(?:agent_name|assistant_name)\s*\(\s*task\s*=", role["code_norms"])
    assert re.search(r"<code>\s*ask_user\(", policy)
    assert "<code>" not in _prompt(language, "agent/context_sections.yaml")["worker_agents"]["guidance"]
    assert "<code>" in _prompt(language, "cores/smolagents/chat.yaml")["resource_examples"]["subagent"]


@pytest.mark.parametrize("filename,class_name,tool_name,forbidden", [
    ("create_file_tool.py", "CreateFileTool", "create_file", "defaults to utf-8"),
    ("create_directory_tool.py", "CreateDirectoryTool", "create_directory", "Parent directories"),
    ("plan_tools.py", "CreatePlanTool", None, "stable id"),
    ("parallel_executor.py", "ParallelExecutorTool", "parallel_executor", "max_workers controls"),
])
def test_ut_sdk_fps_032_tool_description_omits_input_field_details(
    filename, class_name, tool_name, forbidden
):
    text = (
        _seed_description(tool_name, "description")
        if tool_name
        else _tool_text(filename, class_name, "description")
    )
    assert forbidden.lower() not in text.lower()


@pytest.mark.parametrize("filename,class_name,tool_name,input_names", [
    ("create_file_tool.py", "CreateFileTool", "create_file", {"file_path", "content", "encoding"}),
    ("read_file_tool.py", "ReadFileTool", "read_file", {"file_path", "encoding"}),
    ("delete_file_tool.py", "DeleteFileTool", "delete_file", {"file_path"}),
    ("create_directory_tool.py", "CreateDirectoryTool", "create_directory", {"directory_path", "permissions"}),
    ("list_directory_tool.py", "ListDirectoryTool", "list_directory", {"directory_path", "max_depth", "show_hidden", "show_size"}),
    ("delete_directory_tool.py", "DeleteDirectoryTool", "delete_directory", {"directory_path"}),
    ("move_item_tool.py", "MoveItemTool", "move_item", {"source_path", "destination_path"}),
    ("upload_to_s3_tool.py", "UploadToS3Tool", "upload_to_s3", {"file_path", "target_filename"}),
    ("download_from_s3_tool.py", "DownloadFromS3Tool", "download_from_s3", {"s3_path", "local_filename"}),
])
def test_ut_sdk_fps_032_batch_cleanup_keeps_input_contract(
    filename, class_name, tool_name, input_names
):
    assert set(_tool_text(filename, class_name, "inputs")) == input_names
    for field in ("description", "description_zh"):
        text = _seed_description(tool_name, field)
        assert text
        assert "e.g." not in text and "例如" not in text


@pytest.mark.parametrize("language", ["zh", "en"])
def test_ut_sdk_fps_032_builtin_tool_summaries_omit_parameter_rules(language):
    descriptions = _prompt(language, "agent/context_sections.yaml")["builtin_tools"]
    assert descriptions["create_plan"] and descriptions["run_skill_script"]
    for name in ("create_plan", "update_plan"):
        assert "status=" not in descriptions[name]
        assert "step-1" not in descriptions[name]
    assert "script_path" not in descriptions["run_skill_script"]
