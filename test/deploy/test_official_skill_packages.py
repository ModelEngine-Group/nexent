# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Contracts for bundled official skill archives."""

import ast
import re
import stat
from pathlib import Path
from zipfile import ZipFile

import pytest
import yaml

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
ANTHROPIC_SKILLS = {
    "docx",
    "pdf",
    "pptx",
    "xlsx",
    "canvas-design",
    "frontend-design",
    "slack-gif-creator",
    "mcp-builder",
    "web-artifacts-builder",
    "skill-creator",
}
WORKBENCH_OFFICIAL_SKILLS = {
    "docx",
    "pdf",
    "pptx",
    "xlsx",
    "canvas-design",
    "analyze-image",
}


@pytest.mark.parametrize(("package", "tool"), [
    ("search-knowledge-base", "knowledge_base_search"),
    ("search-datamate", "datamate_search"),
    ("search-dify", "dify_search"),
    ("search-idata", "idata_search"),
])
def test_knowledge_skill_uses_canonical_search_arguments(package, tool):
    path = REPOSITORY_ROOT / "deploy/docker/assets/official-skills-zip" / f"{package}.zip"
    with ZipFile(path) as archive:
        schema = yaml.safe_load(archive.read(f"{package}/config/schema.yaml"))
        defaults = yaml.safe_load(archive.read(f"{package}/config/config.yaml"))
        assert schema["index_names"]["type"] == "array"
        assert defaults["index_names"] == []
        assert {"dataset_ids", "kds_list"}.isdisjoint(schema)
        assert {"dataset_ids", "kds_list"}.isdisjoint(defaults)
        for member in ("SKILL.md", "examples.md"):
            guide = archive.read(f"{package}/{member}").decode()
            calls = [
                node for code in re.findall(r"<code>(.*?)</code>", guide, re.S)
                for node in ast.walk(ast.parse(code.strip()))
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == tool
            ]
            assert calls, member
            for call in calls:
                supplied = {keyword.arg for keyword in call.keywords}
                assert "query" in supplied
                assert supplied <= {"query", "index_names"}


def test_workbench_official_skill_packages_exist():
    """UT-BE-WMA-015."""
    archive_dir = (
        REPOSITORY_ROOT
        / "deploy"
        / "docker"
        / "assets"
        / "official-skills-zip"
    )

    assert {
        path.stem
        for path in archive_dir.glob("*.zip")
        if path.stem in WORKBENCH_OFFICIAL_SKILLS
    } == WORKBENCH_OFFICIAL_SKILLS


def test_analyze_image_skill_declares_standard_tool_dependency():
    """UT-BE-WMA-020: analyze-image resolves through normal Skill metadata."""
    archive_path = (
        REPOSITORY_ROOT
        / "deploy"
        / "docker"
        / "assets"
        / "official-skills-zip"
        / "analyze-image.zip"
    )

    with ZipFile(archive_path) as archive:
        skill_path = next(
            name
            for name in archive.namelist()
            if name.replace("\\", "/") == "analyze-image/SKILL.md"
        )
        skill_guide = archive.read(skill_path).decode("utf-8")

    assert "allowed-tools:" in skill_guide
    assert "  - analyze_image" in skill_guide


def test_anthropic_official_skill_packages_are_clean_and_installable():
    archive_dir = (
        REPOSITORY_ROOT
        / "deploy"
        / "docker"
        / "assets"
        / "official-skills-zip"
    )

    for skill_name in ANTHROPIC_SKILLS:
        archive_path = archive_dir / f"{skill_name}.zip"
        assert archive_path.is_file(), skill_name

        with ZipFile(archive_path) as archive:
            names = archive.namelist()
            entries = archive.infolist()
            skill_guide = archive.read(f"{skill_name}/SKILL.md").decode("utf-8")

        assert f"{skill_name}/LICENSE.txt" in names
        assert f"name: {skill_name}" in skill_guide
        assert all(name.startswith(f"{skill_name}/") for name in names)
        assert all("\\" not in name for name in names)
        assert all(".." not in Path(name).parts for name in names)
        assert all("/__pycache__/" not in f"/{name}" for name in names)
        assert all("/outputs/" not in f"/{name}" for name in names)
        assert all(not stat.S_ISLNK(entry.external_attr >> 16) for entry in entries)


def test_web_artifacts_builder_contains_nexent_compatibility_fixes():
    archive_path = (
        REPOSITORY_ROOT
        / "deploy"
        / "docker"
        / "assets"
        / "official-skills-zip"
        / "web-artifacts-builder.zip"
    )
    with ZipFile(archive_path) as archive:
        skill_guide = archive.read("web-artifacts-builder/SKILL.md").decode("utf-8")
        init_script = archive.read(
            "web-artifacts-builder/scripts/init-artifact.sh"
        ).decode("utf-8")
        bundle_script = archive.read(
            "web-artifacts-builder/scripts/bundle-artifact.sh"
        ).decode("utf-8")

    assert 'run_skill_script("web-artifacts-builder"' in skill_guide
    assert "favicon\\.svg" in init_script
    assert 'PROJECT_DIR="${1:-.}"' in bundle_script
    assert 'OUTPUT_NAME="${2:-bundle.html}"' in bundle_script


def test_create_docx_uses_command_line_params():
    archive_path = (
        REPOSITORY_ROOT
        / "deploy"
        / "docker"
        / "assets"
        / "official-skills-zip"
        / "create-docx.zip"
    )
    with ZipFile(archive_path) as archive:
        skill_guide = archive.read("create-docx/SKILL.md").decode("utf-8")
        generate_script = archive.read(
            "create-docx/scripts/generate_docx.py"
        ).decode("utf-8")

    assert "params=f" in skill_guide
    assert "--spec" in skill_guide
    assert "ArgumentParser" in generate_script
    assert 'add_argument("--spec"' in generate_script


def test_create_excel_uses_command_line_params():
    archive_path = (
        REPOSITORY_ROOT
        / "deploy"
        / "docker"
        / "assets"
        / "official-skills-zip"
        / "create-excel.zip"
    )
    with ZipFile(archive_path) as archive:
        skill_guide = archive.read("create-excel/SKILL.md").decode("utf-8")
        scripts = {
            name: archive.read(name).decode("utf-8")
            for name in archive.namelist()
            if name.startswith("create-excel/scripts/")
            and name.endswith(".py")
        }

    assert "params=f" in skill_guide
    assert "--spec" in skill_guide
    assert scripts
    for name, script in scripts.items():
        assert "ArgumentParser" in script, name


def test_other_official_skills_do_not_bundle_run_skill_scripts():
    archive_dir = (
        REPOSITORY_ROOT
        / "deploy"
        / "docker"
        / "assets"
        / "official-skills-zip"
    )
    script_skill_archives = {
        "create-docx.zip",
        "create-excel.zip",
        "docx.zip",
        "pdf.zip",
        "pptx.zip",
        "xlsx.zip",
        "mcp-builder.zip",
        "skill-creator.zip",
    }

    for archive_path in archive_dir.glob("*.zip"):
        if archive_path.name in script_skill_archives:
            continue
        with ZipFile(archive_path) as archive:
            python_scripts = [
                name
                for name in archive.namelist()
                if "/scripts/" in name.replace("\\", "/") and name.endswith(".py")
            ]
        assert python_scripts == [], archive_path.name
