# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Unit tests for Error Message definitions.

Tests the ErrorMessage class and its methods for getting error messages.
"""
import pytest
from contracts.errors.codes import ErrorCode
from contracts.errors.messages import ErrorMessage


class TestErrorMessageGetMessage:
    """Test class for ErrorMessage.get_message method."""

    def test_get_message_common_unauthorized(self):
        """Test getting message for COMMON_UNAUTHORIZED."""
        msg = ErrorMessage.get_message(ErrorCode.COMMON_UNAUTHORIZED)
        assert "not authorized" in msg.lower()

class TestErrorMessageGetMessageWithCode:
    """Test class for ErrorMessage.get_message_with_code method."""

    def test_get_message_with_code_tuple_order(self):
        """Test that get_message_with_code returns (code, message) in correct order."""
        code, msg = ErrorMessage.get_message_with_code(
            ErrorCode.KNOWLEDGE_NOT_FOUND)
        # First element should be the error code string
        assert code == ErrorCode.KNOWLEDGE_NOT_FOUND.value
        # Second element should be the message
        assert msg == ErrorMessage.get_message(ErrorCode.KNOWLEDGE_NOT_FOUND)


class TestErrorMessageGetAllMessages:
    """Test class for ErrorMessage.get_all_messages method."""

    def test_get_all_messages_returns_dict(self):
        """Test that get_all_messages returns a dictionary."""
        messages = ErrorMessage.get_all_messages()
        assert isinstance(messages, dict)
