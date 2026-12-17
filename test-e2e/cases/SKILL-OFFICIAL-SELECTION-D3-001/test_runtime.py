# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Check Creator identity and email execution with real bundled Skills."""

import imaplib
import json
import smtplib
from unittest.mock import MagicMock

import pytest
from sqlalchemy import select

from contracts.constants import environment
from infrastructure.nl2agent_binding_facts import verified_binding_facts
from infrastructure.nl2agent_catalog import recommendation_catalogs
from infrastructure.nl2agent_resource_flow import _candidate, coverage_rows
from infrastructure.rdb.mcp_execution_records import ToolInfo
from infrastructure.rdb.model_record import ModelRecord
from infrastructure.rdb.nl2agent_binding_records import read_creator_binding_records
from infrastructure.rdb.skill_execution_records import SkillInfo
from management.services.skill import files, transfer
from management.services.tool.discovery import get_local_tools
from model_controls.official_skill import (
    official_skill_runtime, publish_official_agent, run_official_tool, save_official_skill,
)
from runtime.agentos.nl2agent_catalog import project_creator_catalog

pytestmark = [pytest.mark.case_id("SKILL-OFFICIAL-SELECTION-D3-001"), pytest.mark.stage("D3")]

# Keep expectations independent of the product allowlist and archive metadata.
PAIRS = {
    "search-web-exa": "exa_search", "search-web-linkup": "linkup_search", "search-web-tavily": "tavily_search",
    "search-dify": "dify_search", "search-idata": "idata_search", "search-datamate": "datamate_search",
    "search-knowledge-base": "knowledge_base_search", "run-shell-ssh": "terminal",
    "analyze-image": "analyze_image", "analyze-text-file": "analyze_text_file",
}
MAIL = {"get_email", "send_email"}
KEY = "mail-fixture-secret"


@pytest.fixture(autouse=True)
def isolate_upload_root(monkeypatch, tmp_path):
    monkeypatch.setattr(files, "CONTAINER_SKILLS_PATH", str(tmp_path))


def install(runtime, *, all_packages=False):
    tenant, owner = runtime.storage["tenant"], runtime.storage["owner"]
    packages = ["email-utils"]
    names = set(MAIL)
    if all_packages:
        packages.extend(PAIRS)
        names.update(PAIRS.values())
    available = {tool.name: tool for tool in get_local_tools()}
    with runtime.storage["sessions"]() as db:
        tools = {}
        for name in sorted(names):
            fields = {k: v for k, v in available[name].model_dump().items() if k in ToolInfo.__table__.columns}
            tools[name] = ToolInfo(**fields, author=tenant, is_available=True)
        if all_packages:
            tools["read_file"] = ToolInfo(name="read_file", author=tenant, is_available=True, source="local",
                                          description="Read bytes from a file", inputs="{}", params=[])
            for package in ("search-web-tavily", "analyze-image"):
                db.add(SkillInfo(tenant_id=tenant, skill_name=package + "_1", source="official",
                                 skill_description="Earlier installation", skill_content="Old copy",
                                 created_by=owner, ingroup_permission="PRIVATE"))
        db.add_all(tools.values())
        db.flush()
        refs = {name: f"tool:{tool.tool_id}" for name, tool in tools.items()}
    assert set(transfer.install_skills_from_zip_for_tenant(packages, tenant, owner)) == set(packages)
    with runtime.storage["sessions"]() as db:
        skills = {s.skill_name: s.skill_id for s in db.scalars(select(SkillInfo).where(SkillInfo.tenant_id == tenant))}
    return skills, refs


def creator(runtime):
    tenant = runtime.storage["tenant"]
    data = read_creator_binding_records(runtime.agent_id, tenant, runtime.storage["owner"], include_unbound=True)
    catalog = project_creator_catalog(data, tenant)
    facts = verified_binding_facts(catalog, data["tools"], data["skills"])
    return recommendation_catalogs(catalog, [])[0], {f["name"]: f for f in facts if f["resource_type"] == "skill"}


def settings(operations, account):
    fields = {"email_receive_enabled": "get_email" in operations, "email_send_enabled": "send_email" in operations}
    for name in operations:
        prefix, protocol = ("receive", "imap") if name == "get_email" else ("send", "smtp")
        params = {protocol + "_server": protocol + ".invalid", "username": f"{account}-{prefix}@example.invalid",
                  "password": KEY, protocol + "_port": 993 if protocol == "imap" else 465}
        fields.update({f"email_{prefix}__{k}": v for k, v in params.items()})
    return fields


def test_creator_prefers_installed_pairs_and_preserves_identity(monkeypatch, tmp_path):
    monkeypatch.setattr(environment, "ENABLE_AIDP_KNOWLEDGE", False)
    with official_skill_runtime(monkeypatch, tmp_path, "smolagents") as runtime:
        skills, refs = install(runtime, all_packages=True)
        catalog, facts = creator(runtime)
        assert not facts.keys() & skills.keys()
        by_ref = {item["candidate_ref"]: item for item in catalog}
        assert refs["read_file"] in by_ref
        for name, tool in PAIRS.items():
            ref = f"skill:{skills[name]}"
            assert ref in by_ref, name
            assert by_ref[ref]["name"] == name
            assert by_ref[ref]["paired_tool_ref"] == refs[tool]
            assert refs[tool] not in by_ref
        for name in ("search-web-tavily", "analyze-image"):
            alias = name + "_1"
            assert skills[alias] != skills[name]
            assert not by_ref.get(f"skill:{skills[alias]}", {}).get("paired_tool_ref")
        save_official_skill(runtime, skills["search-web-tavily"], {"tavily_api_key": "fixture"})
        with runtime.storage["sessions"]() as db:
            model = ModelRecord(
                tenant_id=runtime.storage["tenant"], model_name="fixture-vlm", display_name="Fixture VLM",
                model_repo="", model_type="vlm", model_factory="OpenAI", base_url="https://model.invalid",
                api_key="fixture", connect_status="available", created_by=runtime.storage["owner"],
            )
            db.add(model)
            db.flush()
            model_id = model.model_id
        save_official_skill(runtime, skills["analyze-image"], {"selected_model_id": model_id})
        _, facts = creator(runtime)
        for name in ("search-web-tavily", "analyze-image"):
            assert facts[name]["resource_id"] == skills[name]
            assert name + "_1" not in facts

        email_id = skills["email-utils"]
        mail_ref = f"skill:{email_id}"
        assert by_ref[mail_ref]["email_tool_refs"] == {name: refs[name] for name in MAIL}
        for query, requested in [("Check my inbox", {"get_email"}), ("Send an email", {"send_email"}),
                                 ("Read my inbox and reply", MAIL)]:
            matched = {mail_ref, *(refs[name] for name in requested)}
            candidates = [_candidate(item, 1.0) for ref, item in by_ref.items() if ref in matched]
            row, = coverage_rows({"requirements": {"r1": {
                "query": query, "installed": candidates, "installable": [], "accepted": sorted(matched),
            }}})
            choice, = row["covered_resources"]
            assert choice["candidate_ref"] == mail_ref
            assert set(choice["email_operations"]) == requested
        for enabled in ({"get_email"}, MAIL, {"send_email"}, {"get_email"}):
            save_official_skill(runtime, email_id, settings(enabled, "editor"))
            _, facts = creator(runtime)
            assert set(facts["email-utils"]["email_operations"]) == enabled


@pytest.mark.parametrize("core", ["smolagents", "jiuwen"])
def test_published_and_mounted_email(monkeypatch, tmp_path, core):
    inbox, outbox = MagicMock(), MagicMock()
    inbox.search.return_value = ("OK", [b"1"])
    inbox.fetch.return_value = ("OK", [(b"1", b"From: fixture@example.invalid\r\nSubject: INBOX_MARKER\r\n\r\nBody")])
    for library, names, transport in [(imaplib, ("IMAP4", "IMAP4_SSL"), inbox),
                                      (smtplib, ("SMTP", "SMTP_SSL"), outbox)]:
        for name in names:
            monkeypatch.setattr(library, name, MagicMock(return_value=transport))

    with official_skill_runtime(monkeypatch, tmp_path, core) as runtime:
        skills, _ = install(runtime)
        email_id = skills["email-utils"]
        save_official_skill(runtime, email_id, settings({"get_email"}, "published"))
        version = publish_official_agent(runtime)
        save_official_skill(runtime, email_id, settings({"send_email"}, "draft"))

        def run(name, inputs, marker, **kwargs):
            response, executed, wire = run_official_tool(runtime, name, inputs, marker, **kwargs)
            assert {item.name for item in executed.tools} & MAIL == {name}
            assert marker in json.dumps(wire)
            assert KEY not in response.text and KEY not in json.dumps(wire)

        run("get_email", {"max_emails": 1}, "INBOX_MARKER", version_no=version)
        inbox.login.assert_called_once_with("published-receive@example.invalid", KEY)
        outbox.login.assert_not_called()
        mount = {"mode": "generic_chat", "skill_mounts": [
            {"skill_id": email_id, "config_values": settings({"send_email"}, "mount")},
        ]}
        run("send_email", {"to": "sink@example.invalid", "subject": "Probe", "content": "Local test"},
            "Email sent successfully", entrypoint="workbench", workbench=mount)
        outbox.login.assert_called_once_with("mount-send@example.invalid", KEY)
        outbox.send_message.assert_called_once()
        assert outbox.send_message.call_args.args[0]["To"] == "sink@example.invalid"
        inbox.login.assert_called_once()
