# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from zipfile import ZipFile, ZipInfo

import pytest


PACKAGE = "search-web-tavily"
MANIFEST = b"---\nname: search-web-tavily\ndescription: Example\nallowed-tools: [tavily_search]\n---\nGuide.\n"


@pytest.mark.parametrize("separator", ["/", "\\"])
def test_legacy_evidence_rewrites_only_the_alias_name(tmp_path, separator):
    from management.services.skill.provenance import build_expected_skill_files

    archive = tmp_path / f"{PACKAGE}.zip"
    with ZipFile(archive, "w") as bundle:
        for path, contents in ((f"{PACKAGE}/SKILL.md", MANIFEST), (f"{PACKAGE}/references/config.md", b"fixture")):
            member = ZipInfo(path)
            member.filename = path.replace("/", separator)
            bundle.writestr(member, contents)
    canonical, tool = build_expected_skill_files(tmp_path, PACKAGE, PACKAGE)
    alias, alias_tool = build_expected_skill_files(tmp_path, PACKAGE, f"{PACKAGE}_10")
    assert canonical == {"SKILL.md": MANIFEST, "references/config.md": b"fixture"}
    assert alias == {
        **canonical, "SKILL.md": MANIFEST.replace(b"name: search-web-tavily", b'name: "search-web-tavily_10"'),
    }
    assert tool == alias_tool == "tavily_search"


@pytest.mark.parametrize("member", [
    "README.md", f"{PACKAGE}/../escape", f"{PACKAGE}/skill.md",
    f"{PACKAGE}\\..\\escape", f"{PACKAGE}\\SKILL.md",
])
def test_archive_evidence_rejects_unrelated_or_ambiguous_members(tmp_path, member):
    from contracts.errors.exceptions import ResourceBindingError
    from management.services.skill.provenance import build_expected_skill_files

    with ZipFile(tmp_path / f"{PACKAGE}.zip", "w") as bundle:
        bundle.writestr(f"{PACKAGE}/SKILL.md", MANIFEST)
        entry = ZipInfo(member)
        entry.filename = member
        bundle.writestr(entry, b"unexpected")
    with pytest.raises(ResourceBindingError, match="invalid_official_archive"):
        build_expected_skill_files(tmp_path, PACKAGE, PACKAGE)
