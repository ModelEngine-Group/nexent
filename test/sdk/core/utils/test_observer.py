# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
import threading

import pytest

# Import the modules under test
from sdk.nexent.core.utils.observer import (
    MessageObserver, Message, ProcessType,
    DefaultTransformer, StepCountTransformer,
    ParseTransformer, ExecutionLogsTransformer, FinalAnswerTransformer,
    TokenCountTransformer
)


class TestMessage:
    """Test Message class functionality"""

    def test_message_to_json(self):
        """Test Message.to_json() method returns valid JSON string"""
        message = Message(ProcessType.MODEL_OUTPUT_THINKING, "Test content")
        json_str = message.to_json()

        # Verify it's valid JSON
        parsed = json.loads(json_str)
        assert parsed["type"] == ProcessType.MODEL_OUTPUT_THINKING.value
        assert parsed["content"] == "Test content"

    def test_message_to_json_preserves_dict_content_and_tool_metadata(self):
        """Test Message.to_json() preserves structured content and tool metadata."""
        content = {"status": "complete", "items": ["one", "two"]}
        tool_arguments = {"query": "test", "limit": 10}
        message = Message(
            ProcessType.TOOL,
            content,
            tool_name="search_documents",
            tool_arguments=tool_arguments,
        )

        parsed = json.loads(message.to_json())

        assert parsed == {
            "type": ProcessType.TOOL.value,
            "content": content,
            "tool_name": "search_documents",
            "tool_arguments": tool_arguments,
        }

class TestDefaultTransformer:
    """Test DefaultTransformer class"""

    def test_default_transformer_transform(self):
        """Test DefaultTransformer.transform() returns content as-is"""
        transformer = DefaultTransformer()
        content = "Test content"

        result = transformer.transform(content=content)
        assert result == content


class TestParseTransformer:
    """Test ParseTransformer class"""

    def test_parse_transformer_zh(self):
        """Test ParseTransformer with Chinese language"""
        transformer = ParseTransformer()
        code_content = "print('Hello World')"

        result = transformer.transform(content=code_content, lang="zh")
        expected = "print('Hello World')"
        assert result == expected

class TestExecutionLogsTransformer:
    """Test ExecutionLogsTransformer class"""

    def test_execution_logs_transformer(self):
        """Test ExecutionLogsTransformer returns content as-is"""
        transformer = ExecutionLogsTransformer()
        log_content = "Hello World\n42"

        result = transformer.transform(content=log_content, lang="zh")
        assert result == log_content

class TestFinalAnswerTransformer:
    """Test FinalAnswerTransformer class"""

    def test_final_answer_transformer(self):
        """Test FinalAnswerTransformer returns content as-is"""
        transformer = FinalAnswerTransformer()
        content = "Final answer content"

        result = transformer.transform(content=content)
        assert result == content

class TestTokenCountTransformer:
    """Test TokenCountTransformer class"""

    def test_token_count_transformer_zh(self):
        """Test TokenCountTransformer passes content unchanged"""
        transformer = TokenCountTransformer()
        duration = "2.5s"

        result = transformer.transform(content=duration, lang="zh")
        assert result == duration

class TestMessageObserver:
    """Test MessageObserver class functionality"""

    @pytest.fixture
    def observer(self):
        """Create a MessageObserver instance for testing"""
        return MessageObserver(lang="en")

    def test_add_message(self):
        """Test add_message method with different process types"""
        observer = MessageObserver(lang="en")

        # Test adding a step count message
        observer.add_message("test_agent", ProcessType.STEP_COUNT, "3")

        cached_messages = observer.get_cached_message()
        assert len(cached_messages) == 1

        message_data = json.loads(cached_messages[0])
        assert message_data["type"] == ProcessType.STEP_COUNT.value
        assert "Step 3" in message_data["content"]

    def test_add_message_uses_context_tool_call_id_when_explicit_value_is_none(self):
        """Preserve the active tool ID when a caller passes an empty override."""
        observer = MessageObserver(lang="en")

        with observer.tool_call_context("call-123"):
            observer.add_message(
                "test_agent",
                ProcessType.SEARCH_CONTENT,
                "results",
                tool_call_id=None,
            )

        message_data = json.loads(observer.get_cached_message()[0])
        assert message_data["tool_call_id"] == "call-123"

    def test_parallel_subagents_keep_distinct_invocation_ids(self, observer):
        """Two siblings active simultaneously do not collapse into one invocation id."""
        observer.add_subagent_start("agent-1", "Researcher", invocation_id="inv-a")
        observer.add_subagent_start("agent-2", "Writer", invocation_id="inv-b")

        # Both starts are still open: closing either one must only drop its
        # own invocation from the stack and not affect the other.
        observer.add_model_reasoning_content("inner-a")

        messages = [json.loads(m) for m in observer.get_cached_message()]
        last_reasoning = next(
            m for m in reversed(messages)
            if m["type"] == ProcessType.MODEL_OUTPUT_DEEP_THINKING.value
        )
        # The most recent push wins because the SDK runs reasoning chunks
        # synchronously inside each child. Whichever child is on top is the
        # one whose reasoning this is.
        assert last_reasoning["invocation_id"] == "inv-b"
        assert last_reasoning["agent_id"] == "agent-2"

        observer.add_subagent_end("agent-1", "Researcher", invocation_id="inv-a")

        # After popping agent-1, agent-2 is the active scope.
        assert observer._current_invocation_id.get() == "inv-b"

        observer.add_model_reasoning_content("inner-b")
        messages = [json.loads(m) for m in observer.get_cached_message()]
        last_reasoning = next(
            m for m in reversed(messages)
            if m["type"] == ProcessType.MODEL_OUTPUT_DEEP_THINKING.value
        )
        assert last_reasoning["invocation_id"] == "inv-b"

        observer.add_subagent_end("agent-2", "Writer", invocation_id="inv-b")
        assert observer._current_invocation_id.get() is None

    def test_subagent_end_clears_message_identity_context(self, observer):
        """Do not attribute parent output to a sub-agent after it finishes."""
        observer.add_subagent_start("agent-1", "Researcher")
        start_id = observer._current_invocation_id.get()
        observer.add_subagent_end("agent-1", "Researcher", invocation_id=start_id)
        observer.add_message("parent", ProcessType.OTHER, "parent output")

        messages = [json.loads(message) for message in observer.get_cached_message()]

        assert "agent_id" not in messages[-1]
        assert "invocation_id" not in messages[-1]
        assert observer._current_depth.get() == 0

    def test_subagent_end_clears_message_identity_context_without_invocation_id(self, observer):
        """Do not attribute parent output to a sub-agent after it finishes."""
        observer.add_subagent_start("agent-1", "Researcher")
        observer.add_subagent_end("agent-1", "Researcher")
        observer.add_message("parent", ProcessType.OTHER, "parent output")

        messages = [json.loads(message) for message in observer.get_cached_message()]

        assert "agent_id" not in messages[-1]
        assert observer._current_depth.get() == 0

    def test_execution_logs_extract_nl2a_before_visible_content(self):
        """Extract NL2Agent JSON from wrapper tool execution logs."""
        observer = MessageObserver(lang="en", enable_nl2a_wrapper=True)
        payload = {
            "status": "success",
            "recommendation_count": 0,
            "recommendations": [],
        }

        observer.add_message(
            "nl2agent",
            ProcessType.EXECUTION_LOGS,
            f"<nl2a>\n{json.dumps(payload)}\n</nl2a>\nNL2A payload generated.",
        )

        messages = [
            json.loads(message)
            for message in observer.get_cached_message()
        ]
        assert [message["type"] for message in messages] == [
            ProcessType.NL2A.value,
            ProcessType.EXECUTION_LOGS.value,
        ]
        assert json.loads(messages[0]["content"]) == payload
        assert messages[1]["content"] == "NL2A payload generated."

    def test_final_answer_never_extracts_nl2a(self):
        """Do not retain final-answer wrapper extraction as a fallback."""
        observer = MessageObserver(lang="en", enable_nl2a_wrapper=True)
        content = '<nl2a>{"status":"success"}</nl2a>\nVisible answer.'

        observer.add_message("agent", ProcessType.FINAL_ANSWER, content)

        message = json.loads(observer.get_cached_message()[0])
        assert message == {
            "type": ProcessType.FINAL_ANSWER.value,
            "content": content,
        }

    def test_execution_logs_drop_invalid_nl2a_without_emitting_chunk(self):
        """Hide an invalid tool wrapper without emitting malformed data."""
        observer = MessageObserver(lang="en", enable_nl2a_wrapper=True)

        observer.add_message(
            "nl2agent",
            ProcessType.EXECUTION_LOGS,
            "<nl2a>{invalid json}</nl2a>\nWrapper failed.",
        )

        message = json.loads(observer.get_cached_message()[0])
        assert message == {
            "type": ProcessType.EXECUTION_LOGS.value,
            "content": "Wrapper failed.",
        }

    @pytest.mark.parametrize(
        "content",
        [
            {"status": "success"},
            "Ordinary execution output without a wrapper.",
        ],
    )
    def test_nl2a_extractor_preserves_content_without_a_string_wrapper(
        self,
        content,
    ):
        payload, visible_content = MessageObserver._extract_nl2a_wrapper(content)

        assert payload is None
        assert visible_content == content

    def test_execution_logs_reject_nl2a_json_that_is_not_an_object(self):
        observer = MessageObserver(lang="en", enable_nl2a_wrapper=True)

        observer.add_message(
            "nl2agent",
            ProcessType.EXECUTION_LOGS,
            '<nl2a>["not", "an", "object"]</nl2a>\nWrapper rejected.',
        )

        message = json.loads(observer.get_cached_message()[0])
        assert message == {
            "type": ProcessType.EXECUTION_LOGS.value,
            "content": "Wrapper rejected.",
        }

    def test_execution_logs_extract_valid_nl2a_state_once(self):
        observer = MessageObserver(lang="en", enable_nl2a_wrapper=True)
        content = (
            '{"status":"success"}\n'
            '<nl2a_state>{"event":"agent_draft_created","agent_id":1042}'
            "</nl2a_state>"
        )

        observer.add_message("nl2agent", ProcessType.EXECUTION_LOGS, content)
        observer.add_message("nl2agent", ProcessType.EXECUTION_LOGS, content)

        messages = [json.loads(item) for item in observer.get_cached_message()]
        assert [item["type"] for item in messages] == [
            ProcessType.NL2A_STATE.value,
            ProcessType.EXECUTION_LOGS.value,
            ProcessType.EXECUTION_LOGS.value,
        ]
        assert json.loads(messages[0]["content"]) == {
            "event": "agent_draft_created",
            "agent_id": 1042,
        }
        assert messages[1]["content"] == '{"status":"success"}'
        assert messages[2]["content"] == '{"status":"success"}'

    def test_execution_logs_extract_prompt_generation_failure_state(self):
        observer = MessageObserver(lang="en", enable_nl2a_wrapper=True)
        content = (
            '{"status":"error","code":"draft_save_failed"}\n'
            '<nl2a_state>{"event":"prompt_generation_failed","agent_id":1042,'
            '"failed_fields":["prompt"]}</nl2a_state>'
        )

        observer.add_message("nl2agent", ProcessType.EXECUTION_LOGS, content)

        messages = [json.loads(item) for item in observer.get_cached_message()]
        assert json.loads(messages[0]["content"]) == {
            "event": "prompt_generation_failed",
            "agent_id": 1042,
            "failed_fields": ["prompt"],
        }
        assert messages[1]["content"] == (
            '{"status":"error","code":"draft_save_failed"}'
        )

    def test_execution_logs_emit_generated_agent_name_state(self):
        observer = MessageObserver(lang="en", enable_nl2a_wrapper=True)
        content = (
            '{"status":"success"}\n'
            '<nl2a_state>{"event":"agent_draft_fields_saved","agent_id":1042,'
            '"updated_fields":["name"]}</nl2a_state>'
        )

        observer.add_message("nl2agent", ProcessType.EXECUTION_LOGS, content)

        messages = [json.loads(item) for item in observer.get_cached_message()]
        assert [item["type"] for item in messages] == [
            ProcessType.NL2A_STATE.value,
            ProcessType.EXECUTION_LOGS.value,
        ]
        assert json.loads(messages[0]["content"]) == {
            "event": "agent_draft_fields_saved",
            "agent_id": 1042,
            "updated_fields": ["name"],
        }
        assert messages[1]["content"] == '{"status":"success"}'

    @pytest.mark.parametrize(
        "state_payload",
        [
            "{invalid json}",
            '{"event":"agent_draft_created","agent_id":0}',
            '{"event":"draft_updated","agent_id":1042}',
            '{"event":"agent_draft_created","agent_id":1042,"extra":true}',
            '{"event":"agent_generation_completed","agent_id":1042,'
            '"extra":true}',
            '{"event":"prompt_generation_failed","agent_id":1042,'
            '"failed_fields":["unknown_prompt"]}',
            '{"event":"prompt_generation_failed","agent_id":1042,'
            '"failed_fields":[]}',
            '{"event":"agent_draft_fields_saved","agent_id":1042,'
            '"updated_fields":[]}',
            '{"event":"agent_draft_fields_saved","agent_id":1042,'
            '"updated_fields":["unknown_prompt"]}',
            '{"event":"agent_draft_fields_saved","agent_id":1042,'
            '"updated_fields":["business_description"]}',
            '{"event":"agent_draft_fields_saved","agent_id":1042,'
            '"updated_fields":["description","description"]}',
            '["agent_draft_created",1042]',
        ],
    )
    def test_execution_logs_hide_invalid_nl2a_state(self, state_payload):
        observer = MessageObserver(lang="en", enable_nl2a_wrapper=True)

        observer.add_message(
            "nl2agent",
            ProcessType.EXECUTION_LOGS,
            f"<nl2a_state>{state_payload}</nl2a_state>\nVisible result.",
        )

        messages = [json.loads(item) for item in observer.get_cached_message()]
        assert messages == [
            {
                "type": ProcessType.EXECUTION_LOGS.value,
                "content": "Visible result.",
            }
        ]

    def test_nl2a_state_extractor_ignores_non_string_content(self):
        assert MessageObserver._extract_nl2a_state({"agent_id": 1042}) == (
            None,
            {"agent_id": 1042},
        )

    def test_add_model_reasoning_content(self):
        """Test add_model_reasoning_content method"""
        observer = MessageObserver()
        reasoning_content = "This is reasoning content"

        observer.add_model_reasoning_content(reasoning_content)

        cached_messages = observer.get_cached_message()
        assert len(cached_messages) == 1

        message_data = json.loads(cached_messages[0])
        assert message_data["type"] == ProcessType.MODEL_OUTPUT_DEEP_THINKING.value
        assert message_data["content"] == reasoning_content

    def test_add_model_reasoning_content_empty(self):
        """Test add_model_reasoning_content with empty content"""
        observer = MessageObserver()

        observer.add_model_reasoning_content("")
        observer.add_model_reasoning_content(None)

        cached_messages = observer.get_cached_message()
        assert len(cached_messages) == 0

    def test_get_final_answer(self):
        """Test get_final_answer method"""
        observer = MessageObserver()

        # Add messages including a final answer
        observer.add_message("agent1", ProcessType.STEP_COUNT, "1")
        observer.add_message("agent2", ProcessType.FINAL_ANSWER, "Task completed")
        observer.add_message("agent3", ProcessType.STEP_COUNT, "2")

        final_answer = observer.get_final_answer()
        assert final_answer == "Task completed"

    def test_get_final_answer_no_final_answer(self):
        """Test get_final_answer when no final answer exists"""
        observer = MessageObserver()

        # Add messages without final answer
        observer.add_message("agent1", ProcessType.STEP_COUNT, "1")
        observer.add_message("agent2", ProcessType.STEP_COUNT, "2")

        final_answer = observer.get_final_answer()
        assert final_answer is None

class TestMessageObserverTokenProcessing:
    """Test MessageObserver token processing functionality"""

    @pytest.fixture
    def observer(self):
        """Create a MessageObserver instance for testing"""
        return MessageObserver(lang="en")

    def test_add_model_new_token_think_mode(self):
        """Test add_model_new_token with think tags"""
        observer = MessageObserver()

        # Add tokens with think tags
        observer.add_model_new_token("<")
        observer.add_model_new_token("think")
        observer.add_model_new_token(">")
        observer.add_model_new_token("Reasoning")
        observer.add_model_new_token("</")
        observer.add_model_new_token("think")
        observer.add_model_new_token(">")
        observer.add_model_new_token("Result")

        # Flush to see the result
        observer.flush_remaining_tokens()
        cached_messages = observer.get_cached_message()

        # Should have two messages: one for thinking, one for result
        assert len(cached_messages) == 2

        # First message should be deep thinking
        first_message = json.loads(cached_messages[0])
        assert first_message["type"] == ProcessType.MODEL_OUTPUT_DEEP_THINKING.value
        assert first_message["content"] == "Reasoning"

        # Second message should be normal content
        second_message = json.loads(cached_messages[1])
        assert second_message["type"] == ProcessType.MODEL_OUTPUT_THINKING.value
        assert second_message["content"] == "Result"

    def test_process_normal_content_code_detection(self):
        """Test _process_normal_content with code block detection"""
        observer = MessageObserver()

        # Add content that should trigger code mode
        observer.add_model_new_token("Let me write some code")
        observer.add_model_new_token("代码:")
        observer.add_model_new_token("```")
        observer.add_model_new_token("print('Hello')")
        observer.add_model_new_token("```")

        # Flush to process
        observer.flush_remaining_tokens()
        cached_messages = observer.get_cached_message()

        # Should have messages for thinking and code
        assert len(cached_messages) >= 2

        # Check that mode switched to code
        assert observer.current_mode == ProcessType.MODEL_OUTPUT_CODE

class TestMessageObserverEdgeCases:
    """Test MessageObserver edge cases and error handling"""

    @pytest.fixture
    def observer(self):
        """Create a MessageObserver instance for testing"""
        return MessageObserver(lang="en")

    def test_observer_with_empty_tokens(self):
        """Test observer behavior with empty tokens"""
        observer = MessageObserver()

        observer.add_model_new_token("")
        observer.add_model_new_token("")

        # Should handle empty tokens gracefully
        observer.flush_remaining_tokens()
        cached_messages = observer.get_cached_message()

        # Should not crash and should handle gracefully
        assert isinstance(cached_messages, list)

class TestMaxStepsReached:
    """Test MAX_STEPS_REACHED ProcessType and MessageObserver handling."""

    def test_process_type_max_steps_reached_exists(self):
        """Test that ProcessType.MAX_STEPS_REACHED exists and has correct value."""
        assert hasattr(ProcessType, 'MAX_STEPS_REACHED')
        assert ProcessType.MAX_STEPS_REACHED.value == "max_steps_reached"





        # Should not crash regardless of mode



class TestObserverGetFinalAnswerEdgeCases:
    """Test get_final_answer edge cases"""

    def test_get_final_answer_with_non_string_item(self):
        """Test get_final_answer when message_queue contains non-string items"""
        observer = MessageObserver()

        # Add a non-string item to the queue
        observer.message_query.append({"type": "not_a_string", "content": "test"})
        observer.message_query.append(
            Message(ProcessType.FINAL_ANSWER, "The final answer").to_json()
        )

        # Should handle non-string gracefully
        result = observer.get_final_answer()
        assert result == "The final answer"

    def test_get_final_answer_with_malformed_json(self):
        """Test get_final_answer with malformed JSON in queue"""
        observer = MessageObserver()

        # Add malformed JSON
        observer.message_query.append("{invalid json")
        observer.message_query.append(
            Message(ProcessType.FINAL_ANSWER, "Valid answer").to_json()
        )

        result = observer.get_final_answer()
        assert result == "Valid answer"

class TestProcessTypeEnum:
    """Test ProcessType enum values"""

    def test_all_process_types_exist(self):
        """Test that all ProcessType values are defined"""
        expected_types = [
            "MODEL_OUTPUT_THINKING",
            "MODEL_OUTPUT_DEEP_THINKING",
            "MODEL_OUTPUT_CODE",
            "STEP_COUNT",
            "PARSE",
            "EXECUTION_LOGS",
            "AGENT_NEW_RUN",
            "AGENT_FINISH",
            "FINAL_ANSWER",
            "ERROR",
            "OTHER",
            "TOKEN_COUNT",
            "SEARCH_CONTENT",
            "PICTURE_WEB",
            "CARD",
            "TOOL",
            "NL2A",
            "MEMORY_SEARCH",
            "MAX_STEPS_REACHED",
            "VERIFICATION",
        ]

        for type_name in expected_types:
            assert hasattr(ProcessType, type_name), f"Missing ProcessType: {type_name}"

    def test_process_type_values_are_strings(self):
        """Test that all ProcessType values are string values"""
        for member in ProcessType:
            assert isinstance(member.value, str)
            assert len(member.value) > 0




class TestMessageObserverMultipleOperations:
    """Test MessageObserver with multiple sequential operations"""

    def test_interleaved_content_and_think(self):
        """Test interleaved normal content and think tags"""
        observer = MessageObserver()

        observer.add_model_new_token("Start")
        observer.add_model_new_token("<think>")
        observer.add_model_new_token("Thought")
        observer.add_model_new_token("</think>")
        observer.add_model_new_token("End")

        observer.flush_remaining_tokens()
        messages = observer.get_cached_message()

        # Should have processed content
        assert len(messages) >= 1



if __name__ == "__main__":
    pytest.main([__file__])
