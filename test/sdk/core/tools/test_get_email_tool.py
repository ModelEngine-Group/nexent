# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import pytest
from unittest.mock import MagicMock, patch
import json
import email
from datetime import datetime, timedelta

# Import target module
from sdk.nexent.core.tools.get_email_tool import GetEmailTool


@pytest.fixture
def get_email_tool():
    """Create GetEmailTool instance for testing"""
    tool = GetEmailTool(
        imap_server="imap.test.com",
        imap_port=993,
        username="test@test.com",
        password="test_password",
        use_ssl=True,
        timeout=30
    )
    return tool


class TestGetEmailTool:
    """Test GetEmailTool functionality"""

    def test_decode_subject_none(self, get_email_tool):
        """Test _decode_subject with None input"""
        result = get_email_tool._decode_subject(None)
        assert result == ""

    def test_parse_email_multipart(self, get_email_tool):
        """Test _parse_email with multipart email message"""
        # Create a multipart email message
        msg = email.message.EmailMessage()
        msg["Subject"] = "Multipart Test"
        msg["From"] = "sender@test.com"
        msg["Date"] = "Mon, 1 Jan 2024 12:00:00 +0000"

        # Add text part
        text_part = email.message.EmailMessage()
        text_part.set_content("Text content")
        msg.attach(text_part)

        # Add attachment
        attachment = email.message.EmailMessage()
        attachment.set_content("Attachment content")
        attachment.add_header("Content-Disposition",
                              "attachment", filename="test.txt")
        msg.attach(attachment)

        result = get_email_tool._parse_email(msg)

        assert result["subject"] == "Multipart Test"
        assert result["body"] == "Attachment content\n"

    def test_forward_success_with_sender_filter(self, get_email_tool):
        """Test forward method with sender filter"""
        # Mock IMAP connection
        mock_mail = MagicMock()
        mock_mail.search.return_value = (None, [b"1 2"])
        mock_mail.fetch.return_value = (None, [(None, b"email data")])

        # Mock email message
        mock_msg = email.message.EmailMessage()
        mock_msg["Subject"] = "Test Subject"
        mock_msg["From"] = "specific@test.com"
        mock_msg["Date"] = "Mon, 1 Jan 2024 12:00:00 +0000"
        mock_msg.set_content("Test body")

        with patch('imaplib.IMAP4_SSL', return_value=mock_mail), \
                patch('email.message_from_bytes', return_value=mock_msg):

            result = get_email_tool.forward(
                days=7, sender="specific@test.com", max_emails=2)

        # Verify search was called with sender filter
        mock_mail.search.assert_called_once()
        search_args = mock_mail.search.call_args[0]
        assert 'FROM "specific@test.com"' in search_args[1]

    def test_forward_success_no_ssl(self):
        """Test forward method without SSL"""
        tool = GetEmailTool(
            imap_server="imap.test.com",
            imap_port=143,
            username="test@test.com",
            password="test_password",
            use_ssl=False
        )

        # Mock IMAP connection
        mock_mail = MagicMock()
        mock_mail.search.return_value = (None, [b"1"])
        mock_mail.fetch.return_value = (None, [(None, b"email data")])

        # Mock email message
        mock_msg = email.message.EmailMessage()
        mock_msg["Subject"] = "Test Subject"
        mock_msg["From"] = "sender@test.com"
        mock_msg["Date"] = "Mon, 1 Jan 2024 12:00:00 +0000"
        mock_msg.set_content("Test body")

        with patch('imaplib.IMAP4', return_value=mock_mail), \
                patch('email.message_from_bytes', return_value=mock_msg):

            result = tool.forward(days=7, max_emails=1)

        # Verify IMAP4 (not SSL) was used
        assert len(result) == 1

    def test_forward_unexpected_error(self, get_email_tool):
        """Test forward method with unexpected error"""
        # Mock IMAP connection with unexpected error
        mock_mail = MagicMock()
        mock_mail.login.side_effect = RuntimeError("Unexpected error")

        with patch('imaplib.IMAP4_SSL', return_value=mock_mail):
            result = get_email_tool.forward(days=7, max_emails=1)

        # Verify error handling
        assert len(result) == 1
        error_data = json.loads(result[0])
        assert "error" in error_data
        assert "An unexpected error occurred" in error_data["error"]
