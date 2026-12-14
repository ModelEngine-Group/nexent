# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Check actual guide reads with two skills bound in the same directory."""

import pytest
from opentelemetry.sdk.trace import TracerProvider

from nexent.core.agents.cores.jiuwen.skills import NexentSkillRail
from nexent.core.tools.read_skill_md_tool import ReadSkillMdTool


@pytest.fixture
def bindings(tmp_path):
    ids = {"refund": 51, "rebate": 52}
    for name in ids:
        folder = tmp_path / "team" / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: Process {name}\n---\nRead {name} steps.", encoding="utf-8",
        )
        (folder / "notes.md").write_text("Supporting notes.", encoding="utf-8")
    return ids


@pytest.mark.asyncio
@pytest.mark.parametrize("long_header", [False, True])
async def test_jiuwen_catalog_scan_does_not_mark_a_second_guide_as_read(bindings, tmp_path, long_header):
    root = tmp_path / "team"
    rail = NexentSkillRail([str(root)], list(bindings), skill_name_to_id=bindings)
    if long_header:
        path = root / "rebate" / "SKILL.md"
        path.write_text(path.read_text(encoding="utf-8").replace("name:", "\n" * 70 + "name:"), encoding="utf-8")
    tracer = TracerProvider().get_tracer("skill-trace")
    with tracer.start_as_current_span("agent.run") as root_span:
        for name in bindings:
            metadata = await rail._load_front_matter(root / name / "SKILL.md")
            assert metadata["name"] == name
        with tracer.start_as_current_span("read_skill_md") as read:
            tool = ReadSkillMdTool(str(tmp_path), tenant_id="team", isolated_skills_root=True,
                                   authorized_skill_names=list(bindings), skill_id_by_name=bindings)
            assert "Read refund steps." in tool.forward("refund")
    assert read.attributes["nexent.local.nexent.skill.id"] == "51"
    assert "nexent.local.nexent.skill.id" not in root_span.attributes


@pytest.mark.parametrize("files,expected", [
    (None, True), ([], True), (["SKILL.md", "notes.md"], True), (["notes.md"], False), (["missing.md"], False),
])
def test_tool_records_only_returned_guide_contents(bindings, tmp_path, files, expected):
    tool = ReadSkillMdTool(str(tmp_path), tenant_id="team", isolated_skills_root=True,
                           authorized_skill_names=list(bindings), skill_id_by_name=bindings)
    tracer = TracerProvider().get_tracer("skill-trace")
    with tracer.start_as_current_span("read_skill_md") as span:
        content = tool.forward("refund", files)
    assert ("Read refund steps." in content) is expected
    assert span.attributes.get("nexent.local.nexent.skill.id") == ("51" if expected else None)
