# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import pytest
from unittest.mock import MagicMock, patch, Mock
import json
import smtplib
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

# Import target module
from sdk.nexent.core.tools.send_email_tool import SendEmailTool


@pytest.fixture
def send_email_tool():
    """Create SendEmailTool instance for testing"""
    tool = SendEmailTool(
        smtp_server="smtp.test.com",
        smtp_port=587,
        username="test@test.com",
        password="test_password",
        use_ssl=True,
        sender_email="actual@test.com",
        sender_name="Test Sender",
        timeout=30
    )
    return tool


@pytest.fixture
def send_email_tool_minimal():
    """Create SendEmailTool instance with minimal parameters"""
    tool = SendEmailTool(
        smtp_server="smtp.example.com",
        smtp_port=465,
        username="user@example.com",
        password="password123"
    )
    return tool


class TestSendEmailTool:
    """Test SendEmailTool functionality"""

    @patch('smtplib.SMTP')
    @patch('ssl.create_default_context')
    def test_forward_success_with_cc_and_bcc(self, mock_ssl_context, mock_smtp, send_email_tool):
        """Test successful email sending with CC and BCC"""
        # Mock SSL context
        mock_context = Mock()
        mock_ssl_context.return_value = mock_context

        # Mock SMTP server
        mock_server = Mock()
        mock_smtp.return_value = mock_server

        result = send_email_tool.forward(
            to="recipient@example.com",
            subject="Test Subject",
            content="<p>Test content</p>",
            cc="cc1@example.com,cc2@example.com",
            bcc="bcc@example.com"
        )

        # Parse result
        result_data = json.loads(result)

        # Verify success response
        assert result_data["status"] == "success"

        # Verify send_message was called with proper recipients
        mock_server.send_message.assert_called_once()
        call_args = mock_server.send_message.call_args[0][0]

        # Verify email headers
        assert call_args['From'] == "Test Sender <actual@test.com>"
        assert call_args['To'] == "recipient@example.com"
        assert call_args['Subject'] == "Test Subject"
        assert call_args['Cc'] == "cc1@example.com,cc2@example.com"
        assert call_args['Bcc'] == "bcc@example.com"

    @patch('smtplib.SMTP')
    @patch('ssl.create_default_context')
    def test_forward_smtp_send_error(self, mock_ssl_context, mock_smtp, send_email_tool):
        """Test email sending with SMTP send error"""
        # Mock SSL context
        mock_context = Mock()
        mock_ssl_context.return_value = mock_context

        # Mock SMTP server with send failure
        mock_server = Mock()
        mock_server.send_message.side_effect = smtplib.SMTPRecipientsRefused(
            "Recipients refused"
        )
        mock_smtp.return_value = mock_server

        result = send_email_tool.forward(
            to="recipient@example.com",
            subject="Test Subject",
            content="<p>Test content</p>"
        )

        # Parse result
        result_data = json.loads(result)

        # Verify error response
        assert result_data["status"] == "error"
        assert "Failed to send email" in result_data["message"]

    @patch('smtplib.SMTP')
    @patch('ssl.create_default_context')
    def test_forward_unexpected_exception(self, mock_ssl_context, mock_smtp, send_email_tool):
        """Test email sending with unexpected exception"""
        # Mock SSL context
        mock_context = Mock()
        mock_ssl_context.return_value = mock_context

        # Mock SMTP server with unexpected error
        mock_server = Mock()
        mock_server.login.side_effect = RuntimeError("Unexpected error")
        mock_smtp.return_value = mock_server

        result = send_email_tool.forward(
            to="recipient@example.com",
            subject="Test Subject",
            content="<p>Test content</p>"
        )

        # Parse result
        result_data = json.loads(result)

        # Verify error response
        assert result_data["status"] == "error"
        assert "An unexpected error occurred" in result_data["message"]
        assert "Unexpected error" in result_data["message"]

    @patch('smtplib.SMTP')
    @patch('ssl.create_default_context')
    def test_forward_port_25_skips_ssl_verification(self, mock_ssl_context, mock_smtp):
        """Test that port 25 skips SSL certificate verification for self-signed certs"""
        # Create tool with port 25
        tool = SendEmailTool(
            smtp_server="smtp.local.com",
            smtp_port=25,
            username="user@example.com",
            password="password123",
            use_ssl=False
        )

        # Mock SSL context
        mock_context = Mock()
        mock_context.check_hostname = False
        mock_context.verify_mode = ssl.CERT_NONE
        mock_ssl_context.return_value = mock_context

        # Mock SMTP server
        mock_server = Mock()
        mock_smtp.return_value = mock_server

        result = tool.forward(
            to="recipient@example.com",
            subject="Test Subject",
            content="<p>Test content</p>"
        )

        # Parse result
        result_data = json.loads(result)
        assert result_data["status"] == "success"

        # Verify STARTTLS is called with context for self-signed certs
        mock_server.starttls.assert_called_once_with(context=mock_context)

    @patch('smtplib.SMTP_SSL')
    @patch('ssl.create_default_context')
    def test_forward_timeout_configuration(self, mock_ssl_context, mock_smtp_ssl):
        """Test timeout configuration is properly passed"""
        # Create tool with custom timeout
        tool = SendEmailTool(
            smtp_server="smtp.example.com",
            smtp_port=465,
            username="user@example.com",
            password="password123",
            timeout=60
        )

        # Mock SSL context
        mock_context = Mock()
        mock_ssl_context.return_value = mock_context

        # Mock SMTP server
        mock_server = Mock()
        mock_smtp_ssl.return_value = mock_server

        tool.forward(
            to="recipient@example.com",
            subject="Test Subject",
            content="<p>Test content</p>"
        )

        # Verify timeout is passed to SMTP_SSL
        mock_smtp_ssl.assert_called_once_with(
            "smtp.example.com", 465, context=mock_context, timeout=60
        )

if __name__ == '__main__':
    pytest.main([__file__])
