# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import os
import sys
import types
import importlib.machinery
from unittest.mock import patch, MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from contracts.conversation.messages import BranchConversationRequest
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException, ValidationError

# Dynamically determine the backend path
current_dir = os.path.dirname(os.path.abspath(__file__))
backend_dir = os.path.abspath(os.path.join(current_dir, "../../../backend"))
sys.path.append(backend_dir)

# Patch boto3 before importing backend modules (some services may rely on it)
boto3_module = types.ModuleType("boto3")
boto3_module.client = MagicMock()
boto3_module.resource = MagicMock()
boto3_module.__spec__ = importlib.machinery.ModuleSpec("boto3", loader=None)
sys.modules['boto3'] = boto3_module

# Apply critical patches before importing any modules
# This prevents real AWS/MinIO/Elasticsearch calls during import
patch('botocore.client.BaseClient._make_api_call', return_value={}).start()

# Patch storage factory and MinIO config validation to avoid errors during initialization
# These patches must be started before any imports that use MinioClient
storage_client_mock = MagicMock()
minio_mock = MagicMock()
minio_mock._ensure_bucket_exists = MagicMock()
minio_mock.client = MagicMock()
patch('nexent.storage.storage_client_factory.create_storage_client_from_config', return_value=storage_client_mock).start()
patch('nexent.storage.minio_config.MinIOStorageConfig.validate', lambda self: None).start()
patch('infrastructure.object_storage.client.MinioClient', return_value=minio_mock).start()
patch('infrastructure.object_storage.client.MinioClient', return_value=minio_mock).start()
patch('infrastructure.object_storage.client.minio_client', minio_mock).start()
patch('elasticsearch.Elasticsearch', return_value=MagicMock()).start()

# Import target endpoints with all external dependencies patched
from management.api.conversation.management import (
    create_new_conversation_endpoint,
    list_conversations_endpoint,
    rename_conversation_endpoint,
    delete_conversation_endpoint,
    delete_conversations_batch_endpoint,
    get_conversation_history_endpoint,
    get_sources_endpoint,
    generate_conversation_title_endpoint,
    update_opinion_endpoint,
    get_message_id_endpoint,
    list_agent_groups_endpoint,
    list_agent_group_conversations_endpoint,
    list_agent_group_conversation_ids_endpoint,
    branch_conversation_endpoint,
    router,
)


# -----------------------------
# Fixtures
# -----------------------------

@pytest.fixture
def conversation_mocks():
    """Provide fresh mocks for each conversation management test"""
    with patch('management.api.conversation.management.get_current_user_id') as mock_get_current_user_id, \
            patch('management.api.conversation.management.create_new_conversation') as mock_create_new_conv, \
            patch('management.services.conversation.service.get_conversation_list_page') as mock_get_conv_list, \
            patch('management.api.conversation.management.rename_conversation_service') as mock_rename_conv, \
            patch('management.api.conversation.management.branch_conversation_service') as mock_branch_conv, \
            patch('management.api.conversation.management.logging') as mock_logging, \
            patch('management.api.conversation.management.delete_conversation_service') as mock_delete_conv, \
            patch('management.api.conversation.management.delete_conversations_batch_service') as mock_delete_batch, \
            patch('management.api.conversation.management.get_conversation_history_service') as mock_history_service, \
            patch('management.api.conversation.management.get_sources_service') as mock_sources_service, \
            patch('management.api.conversation.management.generate_conversation_title_service') as mock_generate_title_service, \
            patch('management.api.conversation.management.update_message_opinion_service') as mock_update_opinion_service, \
            patch('management.api.conversation.management.get_message_id_by_index_impl') as mock_get_msg_id_impl, \
            patch('management.api.conversation.management.list_agent_groups') as mock_agent_groups, \
            patch('management.api.conversation.management.list_agent_group_conversations') as mock_agent_group_conversations, \
            patch('management.api.conversation.management.list_agent_group_conversation_ids') as mock_agent_group_ids, \
            patch('management.api.conversation.management.get_current_user_info') as mock_get_user_info:

        yield {
            'get_current_user_id': mock_get_current_user_id,
            'create_new_convo': mock_create_new_conv,
            'get_conversation_list': mock_get_conv_list,
            'rename_conversation': mock_rename_conv,
            'branch_conversation': mock_branch_conv,
            'logging': mock_logging,
            'delete_conversation': mock_delete_conv,
            'delete_conversations_batch': mock_delete_batch,
            'history_service': mock_history_service,
            'sources_service': mock_sources_service,
            'generate_title_service': mock_generate_title_service,
            'update_opinion_service': mock_update_opinion_service,
            'get_message_id_impl': mock_get_msg_id_impl,
            'list_agent_groups': mock_agent_groups,
            'list_agent_group_conversations': mock_agent_group_conversations,
            'list_agent_group_conversation_ids': mock_agent_group_ids,
            'get_user_info': mock_get_user_info,
        }


# -----------------------------
# Test Cases
# -----------------------------

@pytest.mark.asyncio
async def test_create_new_conversation_success(conversation_mocks):
    """Verify successful conversation creation"""
    # Arrange
    mock_auth_header = "Bearer test-token"
    conversation_title = "New Conversation"
    dummy_response = {
        "conversation_id": 1,
        "conversation_title": conversation_title,
        "create_time": 1234567890,
        "update_time": 1234567890,
    }

    # Setup mocks
    conversation_mocks['get_current_user_id'].return_value = (
        "user_id", "tenant_id")
    conversation_mocks['create_new_convo'].return_value = dummy_response

    # Use a simple object with a .title attribute to satisfy the endpoint signature
    request_obj = MagicMock()
    request_obj.title = conversation_title

    # Act
    result = await create_new_conversation_endpoint(request_obj, authorization=mock_auth_header)

    # Assert
    assert result.code == 0
    assert result.data == dummy_response
    conversation_mocks['get_current_user_id'].assert_called_once_with(
        mock_auth_header)
    conversation_mocks['create_new_convo'].assert_called_once_with(
        conversation_title, "user_id")


@pytest.mark.asyncio
async def test_create_new_conversation_failure(conversation_mocks):
    """Verify endpoint handles exception during conversation creation"""
    mock_auth_header = "Bearer test-token"
    conversation_title = "New Conversation"

    # Setup mocks
    conversation_mocks['get_current_user_id'].return_value = (
        "user_id", "tenant_id")
    conversation_mocks['create_new_convo'].side_effect = Exception(
        "creation error")

    request_obj = MagicMock()
    request_obj.title = conversation_title

    with pytest.raises(HTTPException) as exc_info:
        await create_new_conversation_endpoint(request_obj, authorization=mock_auth_header)

    assert exc_info.value.status_code == 500
    assert "creation error" in str(exc_info.value.detail)
    conversation_mocks['logging'].error.assert_called_once()


@pytest.mark.asyncio
async def test_create_new_conversation_propagates_resource_limit(conversation_mocks):
    """Conversation quota errors must reach the global AppException handler."""
    conversation_mocks['get_current_user_id'].return_value = (
        "user_id", "tenant_id")
    conversation_mocks['create_new_convo'].side_effect = AppException(
        ErrorCode.TENANT_RESOURCE_EXCEEDED,
        "Conversation history limit reached: maximum 1 conversations per user",
        details={
            "resource": "conversations",
            "scope": "user",
            "limit": 1,
            "current_count": 1,
        },
    )

    with pytest.raises(AppException) as exc_info:
        await create_new_conversation_endpoint(
            MagicMock(title="At limit"), authorization="Bearer test-token"
        )

    assert exc_info.value.http_status == 429
    assert exc_info.value.error_code == ErrorCode.TENANT_RESOURCE_EXCEEDED


@pytest.mark.asyncio
async def test_list_conversations_success(conversation_mocks):
    """Verify successful retrieval of conversation list"""
    # Arrange
    mock_auth_header = "Bearer test-token"
    dummy_list = [
        {"conversation_id": 1, "conversation_title": "Chat 1"},
        {"conversation_id": 2, "conversation_title": "Chat 2"},
    ]

    conversation_mocks['get_current_user_id'].return_value = (
        "user_id", "tenant_id")
    dummy_page = {
        "items": dummy_list,
        "metadata": {"total": 2, "today": 2, "last_7_days": 0, "older": 0},
    }
    conversation_mocks['get_conversation_list'].return_value = dummy_page

    # Act
    result = await list_conversations_endpoint(
        today_start_ms=2000,
        week_start_ms=1000,
        authorization=mock_auth_header,
    )

    # Assert
    assert result.code == 0
    assert result.data == dummy_page
    conversation_mocks['get_current_user_id'].assert_called_once_with(
        mock_auth_header)
    conversation_mocks['get_conversation_list'].assert_called_once_with(
        user_id="user_id",
        today_start_ms=2000,
        week_start_ms=1000,
        limit=None,
        offset=0,
    )


@pytest.mark.asyncio
async def test_list_conversations_forwards_pagination(conversation_mocks):
    """Verify explicit pagination is forwarded to the service."""
    conversation_mocks['get_current_user_id'].return_value = (
        "user_id", "tenant_id")
    conversation_mocks['get_conversation_list'].return_value = []

    result = await list_conversations_endpoint(
        authorization="Bearer test-token",
        today_start_ms=2000,
        week_start_ms=1000,
        limit=10,
        offset=20,
    )

    assert result.code == 0
    assert result.data == []
    conversation_mocks['get_conversation_list'].assert_called_once_with(
        user_id="user_id",
        today_start_ms=2000,
        week_start_ms=1000,
        limit=10,
        offset=20,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("conversation_type", ["agent_chat", "workbench"])
async def test_list_conversations_filters_by_entrypoint(conversation_mocks, conversation_type):
    """Each page requests only conversations owned by its entrypoint."""
    conversation_mocks['get_current_user_id'].return_value = ("user_id", "tenant_id")
    conversation_mocks['get_conversation_list'].return_value = {"items": [], "metadata": {}}

    await list_conversations_endpoint(
        authorization="Bearer test-token",
        today_start_ms=2000,
        week_start_ms=1000,
        conversation_type=conversation_type,
    )

    conversation_mocks['get_conversation_list'].assert_called_once_with(
        user_id="user_id",
        today_start_ms=2000,
        week_start_ms=1000,
        limit=None,
        offset=0,
        conversation_type=conversation_type,
    )


@pytest.mark.asyncio
async def test_list_conversations_forwards_offset_without_limit(conversation_mocks):
    """Verify offset remains effective for compatibility requests without a limit."""
    conversation_mocks['get_current_user_id'].return_value = (
        "user_id", "tenant_id")
    conversation_mocks['get_conversation_list'].return_value = []

    result = await list_conversations_endpoint(
        authorization="Bearer test-token",
        today_start_ms=2000,
        week_start_ms=1000,
        offset=20,
        limit=None,
    )

    assert result.code == 0
    assert result.data == []
    conversation_mocks['get_conversation_list'].assert_called_once_with(
        user_id="user_id",
        today_start_ms=2000,
        week_start_ms=1000,
        limit=None,
        offset=20,
    )


@pytest.mark.parametrize("query", ["offset=-1", "limit=0", "limit=101"])
def test_list_conversations_rejects_invalid_pagination(query, conversation_mocks):
    """Verify FastAPI rejects pagination values outside the public contract."""
    app = FastAPI()
    app.include_router(router)

    response = TestClient(app).get(
        f"/conversation/list?today_start_ms=2000&week_start_ms=1000&{query}"
    )

    assert response.status_code == 422
    conversation_mocks['get_conversation_list'].assert_not_called()


@pytest.mark.asyncio
async def test_list_conversations_unauthorized(conversation_mocks):
    """Ensure unauthorized access raises HTTPException"""
    # Arrange
    mock_auth_header = "Bearer invalid-token"
    conversation_mocks['get_current_user_id'].return_value = (None, None)

    # Act / Assert
    with pytest.raises(HTTPException) as exc_info:
        await list_conversations_endpoint(
            today_start_ms=2000,
            week_start_ms=1000,
            authorization=mock_auth_header,
        )

    assert exc_info.value.status_code == 401
    assert "Unauthorized access" in str(exc_info.value.detail)


@pytest.mark.asyncio
async def test_rename_conversation_success(conversation_mocks):
    """Verify successful conversation rename"""
    # Arrange
    mock_auth_header = "Bearer test-token"
    conversation_id = 1
    new_title = "Renamed Conversation"

    # Setup mocks
    conversation_mocks['get_current_user_id'].return_value = (
        "user_id", "tenant_id")
    conversation_mocks['rename_conversation'].return_value = True

    # Create a request-like object with required attributes
    request_obj = MagicMock()
    request_obj.conversation_id = conversation_id
    request_obj.name = new_title
    request_obj.only_if_default_title = False

    # Act
    result = await rename_conversation_endpoint(request_obj, authorization=mock_auth_header)

    # Assert
    assert result.code == 0
    assert result.data is True
    conversation_mocks['get_current_user_id'].assert_called_once_with(
        mock_auth_header)
    conversation_mocks['rename_conversation'].assert_called_once_with(
        conversation_id, new_title, "user_id")


@pytest.mark.asyncio
async def test_automatic_fallback_rename_returns_false_without_claiming_a_write(conversation_mocks):
    from contracts.conversation.messages import RenameRequest

    conversation_mocks['get_current_user_id'].return_value = ("user", "tenant")
    conversation_mocks['rename_conversation'].return_value = False
    request = RenameRequest(conversation_id=42, name="Fallback", only_if_default_title=True)
    response = await rename_conversation_endpoint(request, authorization="Bearer test-token")
    assert response.code == 0
    assert response.data is False
    conversation_mocks['rename_conversation'].assert_called_once_with(
        42, "Fallback", "user", only_if_default_title=True,
    )


# -----------------------------
# Error Case for Rename
# -----------------------------


@pytest.mark.asyncio
async def test_rename_conversation_failure(conversation_mocks):
    """Verify rename endpoint handles exceptions correctly"""
    # Arrange
    mock_auth_header = "Bearer test-token"
    conversation_id = 1
    new_title = "Broken Title"

    # Setup mocks
    conversation_mocks['get_current_user_id'].return_value = (
        "user_id", "tenant_id")
    conversation_mocks['rename_conversation'].side_effect = Exception(
        "DB error")

    request_obj = MagicMock()
    request_obj.conversation_id = conversation_id
    request_obj.name = new_title

    # Act / Assert
    with pytest.raises(HTTPException) as exc_info:
        await rename_conversation_endpoint(request_obj, authorization=mock_auth_header)

    assert exc_info.value.status_code == 500
    assert "DB error" in str(exc_info.value.detail)
    conversation_mocks['logging'].error.assert_called_once()


# -----------------------------
# Additional Endpoints Tests
# -----------------------------


# delete_conversation_endpoint


@pytest.mark.asyncio
async def test_delete_conversation_success(conversation_mocks):
    mock_auth_header = "Bearer test-token"
    conversation_id = 1

    conversation_mocks['get_current_user_id'].return_value = (
        "user_id", "tenant_id")

    result = await delete_conversation_endpoint(conversation_id, authorization=mock_auth_header)

    assert result.code == 0 and result.data is True
    conversation_mocks['delete_conversation'].assert_called_once_with(
        conversation_id, "user_id", "tenant_id")


@pytest.mark.asyncio
async def test_delete_conversation_failure(conversation_mocks):
    mock_auth_header = "Bearer test-token"
    conversation_id = 1

    conversation_mocks['get_current_user_id'].return_value = (
        "user_id", "tenant_id")
    conversation_mocks['delete_conversation'].side_effect = Exception(
        "delete error with internal detail")

    with pytest.raises(HTTPException) as exc_info:
        await delete_conversation_endpoint(conversation_id, authorization=mock_auth_header)

    assert exc_info.value.status_code == 500
    assert exc_info.value.detail == "Failed to delete conversation"
    conversation_mocks['logging'].exception.assert_called_once()


def test_delete_conversation_not_found_returns_domain_error_envelope(conversation_mocks):
    """Repeated deletion uses the shared 404 NOT_FOUND contract."""
    from contracts.errors.exceptions import ConversationNotFoundError
    from web.server.exception_handlers import register_exception_handlers

    conversation_mocks['get_current_user_id'].return_value = (
        "user_id", "tenant_id")
    conversation_mocks['delete_conversation'].side_effect = ConversationNotFoundError(
        "Conversation 42 does not exist or has been deleted")

    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(router, prefix="/api")
    client = TestClient(app, raise_server_exceptions=False)
    response = client.delete(
        "/api/conversation/42",
        headers={"Authorization": "Bearer test-token", "X-Request-ID": "req-delete-missing"},
    )

    assert response.status_code == 404
    assert response.json() == {
        "code": "NOT_FOUND",
        "message": "Resource not found",
        "status": 404,
        "requestId": "req-delete-missing",
    }
    assert "does not exist" not in response.text


# delete_conversations_batch_endpoint


@pytest.mark.asyncio
async def test_delete_conversations_batch_success(conversation_mocks):
    mock_auth_header = "Bearer test-token"

    conversation_mocks['get_current_user_id'].return_value = (
        "user_id", "tenant_id")
    conversation_mocks['delete_conversations_batch'].return_value = {
        "deleted_count": 2,
        "failed_ids": [],
    }

    request_obj = MagicMock()
    request_obj.conversation_ids = [1, 2, 3]

    result = await delete_conversations_batch_endpoint(
        request_obj, authorization=mock_auth_header)

    assert result.code == 0
    assert result.data["deleted_count"] == 2
    conversation_mocks['delete_conversations_batch'].assert_called_once_with(
        [1, 2, 3], "user_id", "tenant_id")


@pytest.mark.asyncio
async def test_delete_conversations_batch_failure(conversation_mocks):
    mock_auth_header = "Bearer test-token"

    conversation_mocks['get_current_user_id'].return_value = (
        "user_id", "tenant_id")
    conversation_mocks['delete_conversations_batch'].side_effect = Exception(
        "batch delete error")

    request_obj = MagicMock()
    request_obj.conversation_ids = [1, 2]

    with pytest.raises(HTTPException) as exc_info:
        await delete_conversations_batch_endpoint(
            request_obj, authorization=mock_auth_header)

    assert exc_info.value.status_code == 500
    conversation_mocks['logging'].exception.assert_called_once()


@pytest.mark.asyncio
async def test_delete_conversations_batch_token_expired(conversation_mocks):
    """Expired token on batch delete maps to 401."""
    from contracts.errors.exceptions import TokenExpiredError

    conversation_mocks['get_current_user_id'].side_effect = TokenExpiredError(
        "expired")

    request_obj = MagicMock()
    request_obj.conversation_ids = [1, 2]

    with pytest.raises(HTTPException) as exc_info:
        await delete_conversations_batch_endpoint(
            request_obj, authorization="Bearer x")

    assert exc_info.value.status_code == 401


# get_conversation_history_endpoint


@pytest.mark.asyncio
async def test_get_history_success(conversation_mocks):
    mock_auth_header = "Bearer test-token"
    conversation_id = 1
    dummy_history = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
    ]

    conversation_mocks['get_current_user_id'].return_value = (
        "user_id", "tenant_id")
    conversation_mocks['history_service'].return_value = dummy_history

    result = await get_conversation_history_endpoint(conversation_id, authorization=mock_auth_header)

    assert result.code == 0 and result.data == dummy_history
    conversation_mocks['history_service'].assert_called_once_with(
        conversation_id, "user_id")


@pytest.mark.asyncio
async def test_get_history_failure(conversation_mocks):
    mock_auth_header = "Bearer test-token"
    conversation_id = 1
    conversation_mocks['get_current_user_id'].return_value = (
        "user_id", "tenant_id")
    conversation_mocks['history_service'].side_effect = Exception(
        "history error")

    with pytest.raises(HTTPException) as exc_info:
        await get_conversation_history_endpoint(conversation_id, authorization=mock_auth_header)

    assert exc_info.value.status_code == 500
    conversation_mocks['logging'].error.assert_called_once()


# get_sources_endpoint


@pytest.mark.asyncio
async def test_get_sources_success(conversation_mocks):
    mock_auth_header = "Bearer test-token"
    req_body = {"conversation_id": 1, "message_id": 2, "type": "all"}
    dummy_sources = {"images": [], "search": []}

    conversation_mocks['get_current_user_id'].return_value = (
        "user_id", "tenant_id")
    conversation_mocks['sources_service'].return_value = dummy_sources

    result = await get_sources_endpoint(req_body, authorization=mock_auth_header)

    assert result == dummy_sources
    conversation_mocks['sources_service'].assert_called_once_with(
        1, 2, "all", "user_id")


@pytest.mark.asyncio
async def test_get_sources_failure(conversation_mocks):
    mock_auth_header = "Bearer test-token"
    req_body = {"conversation_id": 1, "message_id": 2}

    conversation_mocks['get_current_user_id'].return_value = (
        "user_id", "tenant_id")
    conversation_mocks['sources_service'].side_effect = Exception("src error")

    with pytest.raises(HTTPException) as exc_info:
        await get_sources_endpoint(req_body, authorization=mock_auth_header)

    assert exc_info.value.status_code == 500
    conversation_mocks['logging'].error.assert_called_once()


# generate_conversation_title_endpoint


@pytest.mark.asyncio
async def test_generate_title_success(conversation_mocks):
    mock_auth_header = "Bearer test-token"
    conversation_id = 1
    question = "How to use Python effectively?"
    dummy_title = "Python Tips"

    # get_current_user_info returns (user_id, tenant_id, language)
    conversation_mocks['get_user_info'].return_value = (
        "user_id", "tenant_id", "en")
    conversation_mocks['generate_title_service'].return_value = dummy_title

    request_obj = MagicMock()
    request_obj.conversation_id = conversation_id
    request_obj.question = question
    request_obj.model_id = 7

    http_request = MagicMock()

    result = await generate_conversation_title_endpoint(request_obj, http_request, authorization=mock_auth_header)

    assert result.code == 0 and result.data == dummy_title
    conversation_mocks['generate_title_service'].assert_called_once_with(
        conversation_id, question, "user_id", tenant_id="tenant_id", language="en", model_id=7)


@pytest.mark.asyncio
async def test_generate_title_failure(conversation_mocks):
    mock_auth_header = "Bearer test-token"
    request_obj = MagicMock()
    request_obj.conversation_id = 1
    request_obj.question = "Test question"
    request_obj.model_id = None
    http_request = MagicMock()

    conversation_mocks['get_user_info'].side_effect = Exception("auth fail")

    with pytest.raises(HTTPException) as exc_info:
        await generate_conversation_title_endpoint(request_obj, http_request, authorization=mock_auth_header)

    assert exc_info.value.status_code == 500
    conversation_mocks['logging'].error.assert_called_once()


@pytest.mark.asyncio
async def test_generate_title_validation_error(conversation_mocks):
    request_obj = MagicMock(conversation_id=1, question="Question", model_id=7)
    conversation_mocks['get_user_info'].return_value = ("user_id", "tenant_id", "en")
    conversation_mocks['generate_title_service'].side_effect = ValidationError(
        "Selected model is unavailable")

    with pytest.raises(HTTPException) as exc_info:
        await generate_conversation_title_endpoint(
            request_obj, MagicMock(), authorization="Bearer test-token")

    assert exc_info.value.status_code == 422


# update_opinion_endpoint


@pytest.mark.asyncio
async def test_update_opinion_success(conversation_mocks):
    request_obj = MagicMock()
    request_obj.message_id = 5
    request_obj.opinion = "like"

    result = await update_opinion_endpoint(request_obj)

    assert result.code == 0 and result.data is True
    conversation_mocks['update_opinion_service'].assert_called_once_with(
        5, "like")


@pytest.mark.asyncio
async def test_update_opinion_failure(conversation_mocks):
    request_obj = MagicMock()
    request_obj.message_id = 5
    request_obj.opinion = "like"

    conversation_mocks['update_opinion_service'].side_effect = Exception(
        "opinion error")

    with pytest.raises(HTTPException) as exc_info:
        await update_opinion_endpoint(request_obj)

    assert exc_info.value.status_code == 500
    conversation_mocks['logging'].error.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["opinion", "lookup"])
async def test_missing_message_returns_404(conversation_mocks, route):
    from contracts.errors.exceptions import ConversationNotFoundError

    request_obj = MagicMock(message_id=123, opinion="Y", conversation_id=1, message_index=0)
    if route == "opinion":
        conversation_mocks['update_opinion_service'].side_effect = ConversationNotFoundError("Message not found")
        endpoint = update_opinion_endpoint
    else:
        conversation_mocks['get_message_id_impl'].side_effect = ConversationNotFoundError("Message not found")
        endpoint = get_message_id_endpoint
    with pytest.raises(HTTPException) as error:
        await endpoint(request_obj)
    assert error.value.status_code == 404


# get_message_id_endpoint


@pytest.mark.asyncio
async def test_get_message_id_success(conversation_mocks):
    request_obj = MagicMock()
    request_obj.conversation_id = 1
    request_obj.message_index = 3

    conversation_mocks['get_message_id_impl'].return_value = 99

    result = await get_message_id_endpoint(request_obj)

    assert result.code == 0 and result.data == 99
    conversation_mocks['get_message_id_impl'].assert_called_once_with(
        request_obj.conversation_id, request_obj.message_index)


@pytest.mark.asyncio
async def test_get_message_id_failure(conversation_mocks):
    request_obj = MagicMock()
    request_obj.conversation_id = 1
    request_obj.message_index = 3

    conversation_mocks['get_message_id_impl'].side_effect = Exception(
        "msg id error")

    with pytest.raises(HTTPException) as exc_info:
        await get_message_id_endpoint(request_obj)

    assert exc_info.value.status_code == 500
    conversation_mocks['logging'].error.assert_called_once()


# TokenExpiredError -> 401 mapping


@pytest.mark.asyncio
async def test_conversation_endpoints_token_expired(conversation_mocks):
    """Every conversation management endpoint maps an expired token to 401."""
    from contracts.errors.exceptions import TokenExpiredError

    request_obj = MagicMock()
    request_obj.title = "t"
    request_obj.name = "n"
    request_obj.conversation_id = 1
    request_obj.question = "q"

    error = TokenExpiredError("expired")
    cases = [
        (create_new_conversation_endpoint, (request_obj,), {"authorization": "Bearer x"}),
        (list_conversations_endpoint, (), {"today_start_ms": 0, "week_start_ms": 0, "authorization": "Bearer x"}),
        (rename_conversation_endpoint, (request_obj,), {"authorization": "Bearer x"}),
        (delete_conversation_endpoint, (1,), {"authorization": "Bearer x"}),
        (get_conversation_history_endpoint, (1,), {"authorization": "Bearer x"}),
        (get_sources_endpoint, ({"conversation_id": 1, "message_id": 2},), {"authorization": "Bearer x"}),
    ]

    for endpoint, args, kwargs in cases:
        conversation_mocks['get_current_user_id'].side_effect = error
        with pytest.raises(HTTPException) as exc_info:
            await endpoint(*args, **kwargs)
        assert exc_info.value.status_code == 401
        conversation_mocks['get_current_user_id'].reset_mock()


@pytest.mark.asyncio
async def test_generate_conversation_title_token_expired(conversation_mocks):
    """Expired token on title generation maps to 401."""
    from contracts.errors.exceptions import TokenExpiredError

    request_obj = MagicMock()
    request_obj.conversation_id = 1
    request_obj.question = "q"

    conversation_mocks['get_user_info'].side_effect = TokenExpiredError(
        "expired")

    with pytest.raises(HTTPException) as exc_info:
        await generate_conversation_title_endpoint(
            request_obj, MagicMock(), authorization="Bearer x")

    assert exc_info.value.status_code == 401


@pytest.mark.asyncio
async def test_update_conversation_knowledge_scope_token_expired(conversation_mocks):
    """Expired token on knowledge-scope update maps to 401."""
    from management.api.conversation.management import update_conversation_knowledge_scope_endpoint
    from contracts.errors.exceptions import TokenExpiredError

    request_obj = MagicMock()
    request_obj.scope = None

    conversation_mocks['get_current_user_id'].side_effect = TokenExpiredError(
        "expired")

    with pytest.raises(HTTPException) as exc_info:
        await update_conversation_knowledge_scope_endpoint(
            1, request_obj, authorization="Bearer x")

    assert exc_info.value.status_code == 401


def test_agent_history_static_routes_forward_scoped_queries(conversation_mocks):
    """New static history routes must resolve before the integer detail route."""
    conversation_mocks["get_current_user_id"].return_value = ("owner", "tenant")
    groups = {
        "items": [],
        "pinned_items": [],
        "included_items": [],
        "next_cursor": None,
    }
    conversations = {"items": [], "pinned_items": [], "next_cursor": None}
    ids = {"items": [41, 42]}
    conversation_mocks["list_agent_groups"].return_value = groups
    conversation_mocks["list_agent_group_conversations"].return_value = conversations
    conversation_mocks["list_agent_group_conversation_ids"].return_value = ids
    app = FastAPI()
    app.include_router(router, prefix="/api")
    client = TestClient(app, headers={"Authorization": "Bearer owner"})

    group_response = client.get(
        "/api/conversation/agent_groups?limit=10&search=budget&include_agent_id=7&include_other=true"
    )
    assert group_response.status_code == 200, group_response.text
    assert group_response.json()["data"] == groups
    conversation_mocks["list_agent_groups"].assert_called_once_with(
        "owner", "tenant", 10, None, "budget", [7], True
    )

    history_response = client.get(
        "/api/conversation/agent_groups/agent:7/conversations?limit=10&search=budget"
    )
    assert history_response.status_code == 200, history_response.text
    assert history_response.json()["data"] == conversations
    conversation_mocks["list_agent_group_conversations"].assert_called_once_with(
        "owner", "agent:7", 10, None, "budget"
    )

    ids_response = client.get("/api/conversation/agent_groups/7/conversation_ids")
    assert ids_response.status_code == 200, ids_response.text
    assert ids_response.json()["data"] == ids
    conversation_mocks["list_agent_group_conversation_ids"].assert_called_once_with(
        "owner", 7
    )


def test_agent_history_routes_reject_invalid_scope_and_expired_identity(conversation_mocks):
    """Invalid history scope and expired auth return explicit client errors."""
    conversation_mocks["get_current_user_id"].return_value = ("owner", "tenant")
    app = FastAPI()
    app.include_router(router, prefix="/api")
    client = TestClient(app, headers={"Authorization": "Bearer owner"})

    invalid_include = client.get(
        "/api/conversation/agent_groups?include_agent_id=0"
    )
    assert invalid_include.status_code == 400
    conversation_mocks["list_agent_groups"].assert_not_called()

    from contracts.errors.exceptions import TokenExpiredError

    conversation_mocks["get_current_user_id"].side_effect = TokenExpiredError(
        "expired"
    )
    expired = client.get("/api/conversation/agent_groups")
    assert expired.status_code == 401


@pytest.mark.asyncio
async def test_branch_conversation_success(conversation_mocks):
    """Verify successful conversation branching"""
    mock_auth_header = "Bearer test-token"
    dummy_response = {
        "conversation_id": 42,
        "conversation_title": "New Conversation����֧��",
        "branched_message_count": 4,
    }

    conversation_mocks["get_current_user_id"].return_value = (
        "user_id", "tenant_id")
    conversation_mocks["branch_conversation"].return_value = dummy_response

    request_obj = BranchConversationRequest(conversation_id=7, turn_index=2)

    result = await branch_conversation_endpoint(request_obj, authorization=mock_auth_header)

    assert result.code == 0
    assert result.data == dummy_response
    conversation_mocks["branch_conversation"].assert_called_once_with(
        7, 2, "user_id")


@pytest.mark.asyncio
async def test_branch_conversation_invalid_turn(conversation_mocks):
    """Invalid turn indexes are rejected with a client error"""
    conversation_mocks["get_current_user_id"].return_value = (
        "user_id", "tenant_id")
    conversation_mocks["branch_conversation"].side_effect = ValueError(
        "turn_index must be a 1-based turn number")

    request_obj = BranchConversationRequest(conversation_id=7, turn_index=0)

    with pytest.raises(HTTPException) as exc_info:
        await branch_conversation_endpoint(request_obj, authorization="Bearer test-token")

    assert exc_info.value.status_code == 400
    conversation_mocks["branch_conversation"].assert_called_once()


@pytest.mark.asyncio
async def test_branch_conversation_not_found(conversation_mocks):
    """Domain not-found errors from the service map to 404"""
    from contracts.errors.exceptions import ConversationNotFoundError

    conversation_mocks["get_current_user_id"].return_value = (
        "user_id", "tenant_id")
    conversation_mocks["branch_conversation"].side_effect = ConversationNotFoundError(
        "Conversation does not exist or has been deleted")

    request_obj = BranchConversationRequest(conversation_id=7, turn_index=2)

    with pytest.raises(HTTPException) as exc_info:
        await branch_conversation_endpoint(request_obj, authorization="Bearer test-token")

    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_branch_conversation_expired_token(conversation_mocks):
    """Expired sessions are rejected with 401"""
    from contracts.errors.exceptions import TokenExpiredError

    conversation_mocks["get_current_user_id"].side_effect = TokenExpiredError(
        "expired")

    request_obj = BranchConversationRequest(conversation_id=7, turn_index=2)

    with pytest.raises(HTTPException) as exc_info:
        await branch_conversation_endpoint(request_obj, authorization="Bearer test-token")

    assert exc_info.value.status_code == 401


@pytest.mark.asyncio
async def test_branch_conversation_failure(conversation_mocks):
    """Unexpected service errors return a sanitized 500 without database diagnostics."""
    conversation_mocks["get_current_user_id"].return_value = (
        "user_id", "tenant_id")
    conversation_mocks["branch_conversation"].side_effect = Exception(
        "Database error: SELECT * FROM private_table; connection password=secret")

    request_obj = BranchConversationRequest(conversation_id=7, turn_index=2)

    with pytest.raises(HTTPException) as exc_info:
        await branch_conversation_endpoint(request_obj, authorization="Bearer test-token")

    assert exc_info.value.status_code == 500
    assert exc_info.value.detail == "Failed to branch conversation"
    assert "private_table" not in exc_info.value.detail
    assert "secret" not in exc_info.value.detail


@pytest.mark.asyncio
@pytest.mark.parametrize("target", [
    {"source_message_id": 123},
    {"answer_index": 2},
    {"source_message_id": 123, "answer_index": 2},
])
async def test_branch_conversation_forwards_selected_answer(conversation_mocks, target):
    conversation_mocks["get_current_user_id"].return_value = ("user_id", "tenant_id")
    conversation_mocks["branch_conversation"].return_value = {"conversation_id": 42}
    request_obj = BranchConversationRequest(conversation_id=7, turn_index=2, **target)
    result = await branch_conversation_endpoint(request_obj, authorization="Bearer test-token")
    assert result.data == {"conversation_id": 42}
    conversation_mocks["branch_conversation"].assert_called_once_with(7, 2, "user_id", **target)
