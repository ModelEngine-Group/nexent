# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for NL2Skill metadata parsing boundaries."""

import pytest

from infrastructure.agent_output.skill_content_classifier import ContentClassifier


OPEN = "<skill_metadata>\n"
CLOSE = "\n</skill_metadata>"
METADATA = '{"name":" demo ","description":" Demo skill ","tags":[]}'
BODY = "<skill>\n# Demo\n</skill>\n"


def test_flush_emits_metadata_when_closing_tag_ends_the_stream():
    classifier = ContentClassifier()

    assert classifier.classify(OPEN + METADATA + CLOSE) == []
    assert classifier.flush() == [{
        "type": "skill_metadata",
        "content": "",
        "name": "demo",
        "description": "Demo skill",
        "tags": [],
    }]
    assert classifier.flush() == []


@pytest.mark.parametrize(
    ("raw", "separator"),
    [
        ('{"name":}', "\n"),
        ("[]", "\n"),
        (METADATA, ""),
    ],
    ids=["invalid-json", "non-object-json", "inline-close"],
)
def test_invalid_metadata_is_discarded_and_body_still_streams(raw, separator):
    classifier = ContentClassifier()

    events = classifier.classify(OPEN + raw + CLOSE + separator + BODY)
    events.extend(classifier.flush())

    assert not classifier.valid_metadata
    assert all(event["type"] != "skill_metadata" for event in events)
    assert "".join(event["content"] for event in events if event["type"] == "skill_body") == "# Demo\n"


@pytest.mark.parametrize("excess", [0, 1], ids=["at-limit", "over-limit"])
def test_metadata_size_limit_includes_the_complete_payload(excess):
    classifier = ContentClassifier()
    classifier.MAX_BUFFER_SIZE = len(METADATA)
    assert classifier.classify(OPEN) == []

    events = classifier.classify(METADATA + " " * excess + CLOSE + "\n")

    assert classifier.valid_metadata is (excess == 0)
    assert [event["type"] for event in events] == (["skill_metadata"] if excess == 0 else [])


def test_oversized_metadata_keeps_a_split_closing_tag_and_resumes_body():
    classifier = ContentClassifier()
    classifier.MAX_BUFFER_SIZE = len(METADATA)
    assert classifier.classify(OPEN) == []

    assert classifier.classify(METADATA + " " * classifier.MAX_BUFFER_SIZE + CLOSE[:-1]) == []
    assert len(classifier.buffer) <= len(CLOSE)
    events = classifier.classify(CLOSE[-1:] + "\n" + BODY)
    events.extend(classifier.flush())

    assert not classifier.valid_metadata
    assert [(event["type"], event["content"]) for event in events] == [("skill_body", "# Demo\n")]


def test_metadata_tag_inside_skill_body_remains_literal():
    classifier = ContentClassifier()
    body = "# Example\n" + OPEN + METADATA + CLOSE + "\n"

    events = classifier.classify("<skill>\n" + body + "</skill>\n")
    events.extend(classifier.flush())

    assert not classifier.saw_metadata
    assert all(event["type"] == "skill_body" for event in events)
    assert "".join(event["content"] for event in events) == body
