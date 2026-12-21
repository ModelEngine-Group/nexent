# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Tests for content_classifier_utils."""

import pytest

from nexent.core.agents.output.skill_content_classifier import (
    ContentClassifier,
)


class TestContentClassifier:
    """Test cases for ContentClassifier."""

    def test_ac_010_final_answer_envelope_is_consumed(self):
        classifier = ContentClassifier()

        events = classifier.classify(
            "<final_answer>\n<skill>\n# Demo\n</skill>\n"
            "<summary>\nCreated.\n</summary>\n</final_answer>",
            origin_type="model_output",
        )
        events.extend(classifier.flush())

        assert all("<final_answer>" not in event.get("content", "") for event in events)
        assert any(event["type"] == "skill_body" and "# Demo" in event["content"] for event in events)
        assert any(event["type"] == "summary" and "Created." in event["content"] for event in events)
        assert classifier.saw_control_tag is True

    def test_ac_010_final_answer_envelope_can_be_adjacent_to_payload(self):
        classifier = ContentClassifier()

        events = classifier.classify(
            "<final_answer>clarification?</final_answer>",
            origin_type="model_output",
        )
        events.extend(classifier.flush())

        assert "".join(event.get("content", "") for event in events) == "clarification?"

    def test_process_non_tag_content_waits_on_leading_tag_start(self):
        """Test non-tag processing keeps a leading tag start in the buffer."""
        classifier = ContentClassifier()
        classifier.buffer = "<"

        results = classifier._process_non_tag_content()

        assert results == []
        assert classifier.buffer == "<"

    def test_file_tag(self):
        """Test <file path="..."> tag matching."""
        classifier = ContentClassifier()

        classifier.classify('<file path="test.py">\n')
        assert classifier.state == "file"

        results = classifier.classify("file content")
        assert len(results) >= 1
        assert results[0]["type"] == "file_content"
        assert "file content" in results[0]["content"]

    def test_file_placeholder_path_is_not_file_content(self):
        """Test placeholder file paths are not treated as generated files."""
        classifier = ContentClassifier()

        results = []
        results.extend(classifier.classify('Use <file path="...">'))
        results.extend(classifier.classify("wrapped content"))
        results.extend(classifier.classify("</file>"))
        results.extend(classifier.classify(" after"))

        assert not any(r.get("type") == "file_content" for r in results)
        assert classifier.state == "others"

    @pytest.mark.parametrize(
        "path",
        [
            "",
            "/absolute/path.md",
            r"references\windows.md",
            "references//empty.md",
            "./relative.md",
        ],
    )
    def test_file_path_rejects_unsafe_paths(self, path):
        """Test unsafe file paths are not treated as generated files."""
        classifier = ContentClassifier()

        results = classifier.classify(f'<file path="{path}">')
        results.extend(classifier.classify("content"))

        assert not any(r.get("type") == "file_content" for r in results)
        assert classifier.state == "others"

    def test_file_path_rejects_blank_after_strip(self):
        """Test blank file paths are rejected after trimming whitespace."""
        classifier = ContentClassifier()

        assert classifier._is_valid_file_path(" ") is False

    def test_end_file_tag_outside_file_state_does_not_change_state(self):
        """Test </file> outside file state does not leave the current state."""
        classifier = ContentClassifier()
        classifier.classify("<skill>\n")

        classifier.classify("</file>\n")

        assert classifier.state == "skill_body"
        assert classifier.current_file_path is None

    def test_create_event_ignores_empty_content(self):
        """Test empty content does not create a stream event."""
        classifier = ContentClassifier()

        assert classifier._create_event("") == {}

    def test_dos_protection_tag_count(self):
        """Test DoS protection limits tag count."""
        classifier = ContentClassifier()

        # Set max tag count to 3 for testing
        classifier.MAX_TAG_COUNT = 3

        classifier.classify("<skill>\n")
        assert classifier.tag_count == 1
        classifier.classify("</skill>\n")
        assert classifier.tag_count == 2
        classifier.classify("<skill>\n")
        assert classifier.tag_count == 3

        # 4th tag should be blocked
        results = classifier.classify("</skill>\n")
        assert classifier.tag_count == 3
        # Content after 4th tag should not be processed
        assert len(results) == 0

    def test_complex_nested_flow(self):
        """Test complex flow with multiple tag transitions."""
        classifier = ContentClassifier()

        # Start skill
        classifier.classify("<skill>\n")
        assert classifier.state == "skill_body"

        # Add body content
        results = classifier.classify("body content")
        assert results[0]["type"] == "skill_body"

        # Start file
        classifier.classify('\n<file path="test.py">\n')
        assert classifier.state == "file"

        # Add file content
        results = classifier.classify("file data")
        assert results[0]["type"] == "file_content"

        # End file
        classifier.classify("\n</file>\n")
        assert classifier.state == "skill_body"

        # More body content
        results = classifier.classify("more body")
        assert results[0]["type"] == "skill_body"

        # End skill
        classifier.classify("\n</skill>\n")
        assert classifier.state == "summary"

        # Summary content
        results = classifier.classify("final summary")
        assert results[0]["type"] == "summary"

    def test_flush_accepts_a_new_origin_type(self):
        classifier = ContentClassifier()
        classifier.classify("partial <")

        results = classifier.flush(origin_type="model_output_code")

        assert results == [
            {
                "type": "model_output_code",
                "content": "<",
                "origin_type": "model_output_code",
            }
        ]

    def test_file_tag_accepts_crlf_after_tag(self):
        classifier = ContentClassifier()

        results = classifier.classify('<file path="notes.txt">\r\nnote')

        assert results[0]["is_new_file"] is True
        assert results[-1]["content"] == "note"

    def test_unknown_tag_handler_returns_no_event(self):
        classifier = ContentClassifier()

        assert classifier._handle_tag("<UNKNOWN>") is None

    def test_overlong_tag_uses_dos_protection(self):
        classifier = ContentClassifier()
        classifier.MAX_TAG_LENGTH = 5
        results = classifier.classify("<123456789>content")
        assert results[0]["content"] == "<"
        assert classifier.buffer != "<123456789>content"

    def test_buffer_overflow_emits_oldest_content(self):
        classifier = ContentClassifier()
        classifier.MAX_BUFFER_SIZE = 5
        results = classifier.classify("abcdefgh", origin_type="model_output")
        assert results == [
            {
                "type": "model_output",
                "content": "abc",
                "origin_type": "model_output",
            },
            {
                "type": "model_output",
                "content": "defgh",
                "origin_type": "model_output",
            },
        ]
        assert classifier.buffer == ""
