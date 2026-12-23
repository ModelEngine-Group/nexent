# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify the actual Skill creator prompts, artifacts and save path for both cores."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from sqlalchemy import inspect
from sqlalchemy.orm import sessionmaker

from infrastructure.rdb.client import db_client, get_db_session
from management.db.skill import repository as skill_repository
from management.services.conversation.service import get_conversation_history_service
from management.services.skill.service import SkillService
from model_controls.provider import StreamedReply
from model_controls.runtime import runtime_fixture
from nexent.core.prompts import load_prompt
from nexent.skills import SkillManager
from runtime.agentos.prepared import skill_creator as prepared_skill_creator


pytestmark = [pytest.mark.case_id("NL2S-ARTIFACT-D3-001"), pytest.mark.stage("D3")]
PATH = "/api/skills/nl2skill/run"
METADATA = {"name": "portable-skill", "description": "Shared Skill for reporting", "tags": ["reports", "notes"]}
SKILL_BODY = '# Report\n<use_script path="scripts/report.py" />\n<reference path="notes.md" />\n'
SCRIPT = "scripts/report.py"
NOTES = "notes.md"
FILES = {SCRIPT: "print(1)\n", NOTES: "Original notes.\n"}
UPDATED_SCRIPT = "print(2)\n"
FAILED_SCRIPT = "Unconfirmed candidate must disappear.\n"
CREATE_SUMMARY = "Created the report Skill."
EDIT_SUMMARY = "Updated the selected script."
BLOCKS = {"skill_metadata", "skill_body", "file_content", "summary"}


@pytest.fixture(params=["smolagents", "jiuwen"])
def creator(request, monkeypatch):
    monkeypatch.setattr(prepared_skill_creator, "NEXENT_AGENT_CORE", request.param)
    with runtime_fixture(monkeypatch, creator_only=True) as runtime:
        yield runtime
        assert runtime.runs and {run.agent_config.agent_core for run in runtime.runs} == {request.param}
        assert all(run.thread_future.done() for run in runtime.runs)
    assert not runtime.provider.thread.is_alive()
    assert not inspect(runtime.storage["engine"]).has_schema(runtime.storage["schema"])


def artifact(payload):
    return f"<final_answer>\n{payload}</final_answer>"


def metadata_block():
    return f"<skill_metadata>\n{json.dumps(METADATA)}\n</skill_metadata>\n"


def file_block(path, content):
    return f'<file path="{path}">\n{content}</file>\n'


def fragmented(answer, finish_reason="stop"):
    return StreamedReply(tuple(answer[index:index + 7] for index in range(0, len(answer), 7)), finish_reason)


def streamed_turn(runtime, language, query, reply, *, rejected=None, **values):
    pending = iter([rejected] if rejected is not None else [])
    runtime.provider.responder = lambda request: next(pending, reply) if request.get("stream") else "Skill fixture"
    response = runtime.post(PATH, workbench=True, language=language, query=query, **values)
    assert response.status_code == 200, response.text
    return int(response.headers["conversation_id"]), [
        json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")
    ]


def stream_text(events, event_type, path=None):
    return "".join(event.get("content", "") for event in events
                   if event["type"] == event_type and (path is None or event.get("path") == path))


def assert_metadata(events):
    [metadata] = [event for event in events if event["type"] == "skill_metadata"]
    assert {key: metadata[key] for key in METADATA} == METADATA
    return {key: metadata[key] for key in METADATA}


def assert_done(events):
    assert events[-1]["type"] == "done"
    assert sum(event["type"] == "done" for event in events) == 1
    assert all(event["type"] != "error" for event in events)


def assert_prompt(request, language):
    termination = load_prompt(language, "cores/shared/artifact")["termination"]
    system = "\n".join(
        message["content"] if isinstance(message["content"], str)
        else "\n".join(part.get("text", "") for part in message["content"])
        for message in request["messages"] if message["role"] == "system"
    )
    assert system.count(termination) == system.count("<final_answer>") == system.count("</final_answer>") == 1
    assert all(tag in system for tag in ("<skill_metadata>", "<file", "<summary>"))
    assert "nexent_execute_python" not in system
    assert "create the requested file with controlled Python" not in system
    assert "System Prompt:" not in system
    assert not request.get("tools")


def create_draft(creator, language):
    payload = metadata_block() + f"<skill>\n{SKILL_BODY}</skill>\n"
    payload += "".join(file_block(path, content) for path, content in FILES.items())
    conversation, events = streamed_turn(
        creator, language, "Create a report Skill",
        fragmented(artifact(payload + f"<summary>\n{CREATE_SUMMARY}\n</summary>\n")),
    )
    assert_prompt(creator.provider.wire[-1], language)
    assert_done(events)
    metadata = assert_metadata(events)
    types = [event["type"] for event in events if event["type"] in BLOCKS]
    assert types[0] == "skill_metadata" and types[-1] == "summary"
    assert stream_text(events, "skill_body") == SKILL_BODY
    assert {event["path"] for event in events if event["type"] == "file_content"} == FILES.keys()
    files = {path: stream_text(events, "file_content", path) for path in FILES}
    assert files == FILES
    assert stream_text(events, "summary").strip() == CREATE_SUMMARY
    return conversation, {**metadata, "content": stream_text(events, "skill_body"), "files": [
        {"path": path, "content": content} for path, content in {"SKILL.md": SKILL_BODY, **files}.items()
    ]}


@pytest.mark.parametrize("language", ["zh", "en"])
def test_localized_model_contract_and_clarification(creator, language):
    create_draft(creator, language)
    question = "需要处理什么报告？" if language == "zh" else "Which report should the Skill handle?"
    _, events = streamed_turn(creator, language, "Make a Skill", fragmented(artifact(question + "\n")))
    assert_prompt(creator.provider.wire[-1], language)
    assert_done(events)
    assert not BLOCKS & {event["type"] for event in events}
    assert stream_text(events, "final_answer").strip() == question


def committed_artifacts(events):
    rolled_back = {event["attempt_id"] for event in events
                   if event["type"] == "model_attempt_control" and event.get("phase") == "rollback"}
    return [event for event in events if event["type"] in BLOCKS and event.get("attempt_id") not in rolled_back]


def history_artifacts(creator, conversation):
    [history] = get_conversation_history_service(conversation, creator.storage["owner"])
    messages = [message for message in history["message"] if message["role"] == "assistant"]
    assert [message["status"] for message in messages] == ["completed", "failed", "completed"]
    saved = []
    for message in messages:
        events = [json.loads(unit["content"]) if unit["type"] in {
            "skill_body", "file_content", "skill_metadata", "model_attempt_control",
        } else unit for unit in message["message"]]
        if message["status"] == "failed":
            assert any(event["type"] == "error" for event in events)
            assert not any(event["type"] == "done" for event in events)
            assert not committed_artifacts(events)
        else:
            saved.append(committed_artifacts(events))
    return saved


def save_and_verify(draft, owner, tenant):
    with TemporaryDirectory(prefix="nl2skill-artifacts-") as directory:
        manager = object.__new__(SkillManager)
        manager.__init__(directory)
        service = SkillService(skill_manager=manager, tenant_id=tenant)
        stored = service.create_skill(draft, user_id=owner)
        reloaded = service.get_skill_by_id(stored["skill_id"])
        assert {key: reloaded[key] for key in METADATA} == METADATA
        assert reloaded["content"] == SKILL_BODY
        for path, expected in {SCRIPT: UPDATED_SCRIPT, NOTES: FILES[NOTES]}.items():
            assert service.get_skill_file_content(METADATA["name"], path).replace("\r\n", "\n") == expected
        skill_file = service.get_skill_file_content(METADATA["name"], "SKILL.md").replace("\r\n", "\n")
        assert skill_file.count("---") == 2 and skill_file.endswith(SKILL_BODY)
    assert not Path(directory).exists()


@pytest.mark.parametrize("language", ["zh", "en"])
def test_targeted_retry_and_save_round_trip(creator, language, monkeypatch):
    conversation, draft = create_draft(creator, language)
    query = f'Update <use_script path="{SCRIPT}" /> only.'
    rejected = fragmented("<final_answer>\n" + metadata_block() + file_block(SCRIPT, FAILED_SCRIPT), "length")
    _, failed = streamed_turn(
        creator, language, query, rejected, conversation_id=conversation, draft_snapshot=draft,
    )
    assert any(event["type"] == "error" for event in failed)
    assert not any(event["type"] == "done" for event in failed)
    assert not committed_artifacts(failed)

    payload = metadata_block() + file_block(SCRIPT, UPDATED_SCRIPT) + file_block(NOTES, "Rejected edit.\n")
    native_recovery = creator.runs[-1].agent_config.agent_core == "jiuwen"
    recoverable = rejected if native_recovery else fragmented("<final_answer>\n" + file_block(SCRIPT, FAILED_SCRIPT))
    _, edited = streamed_turn(
        creator, language, query, fragmented(artifact(payload + f"<summary>\n{EDIT_SUMMARY}\n</summary>\n")),
        rejected=recoverable, conversation_id=conversation, draft_snapshot=draft,
    )
    assert_prompt(creator.provider.wire[-1], language)
    assert_done(edited)
    if native_recovery:
        assert FAILED_SCRIPT in stream_text(edited, "file_content", SCRIPT)
    assert any(event["type"] == "model_attempt_control" and event.get("phase") == "rollback"
               for event in edited)
    artifacts = committed_artifacts(edited)
    assert_metadata(artifacts)
    assert stream_text(artifacts, "skill_body") == ""
    assert {event["path"] for event in artifacts if event["type"] == "file_content"} == {SCRIPT}
    assert stream_text(artifacts, "file_content", SCRIPT) == UPDATED_SCRIPT
    assert stream_text(artifacts, "summary").strip() == EDIT_SUMMARY

    created_history, edited_history = history_artifacts(creator, conversation)
    assert_metadata(created_history)
    assert_metadata(edited_history)
    assert stream_text(created_history, "skill_body") == SKILL_BODY
    assert stream_text(created_history, "file_content", SCRIPT) == FILES[SCRIPT]
    assert stream_text(created_history, "file_content", NOTES) == FILES[NOTES]
    assert stream_text(created_history, "summary").strip() == CREATE_SUMMARY
    assert stream_text(edited_history, "file_content", SCRIPT) == UPDATED_SCRIPT
    assert stream_text(edited_history, "file_content", NOTES) == ""
    assert stream_text(edited_history, "summary").strip() == EDIT_SUMMARY

    replacements = {SCRIPT: stream_text(artifacts, "file_content", SCRIPT)}
    draft["files"] = [
        {**file, "content": replacements.get(file["path"], file["content"])} for file in draft["files"]
    ]
    # Skill writes commit inside the repository before reading the saved row.
    # Use the production session lifecycle while routing it to the case-owned schema.
    with monkeypatch.context() as storage:
        storage.setattr(db_client, "session_maker", sessionmaker(bind=creator.storage["engine"]))
        storage.setattr(skill_repository, "get_db_session", get_db_session)
        save_and_verify(draft, creator.storage["owner"], creator.storage["tenant"])
