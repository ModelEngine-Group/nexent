# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from contracts.conversation.messages import ConversationModelPreferencePatch, ConversationModelSelectionPatch, ConversationTarget, BranchConversationRequest, BatchDeleteConversationRequest, ConversationRequest, ConversationResponse, GenerateTitleRequest, MessageIdRequest, OpinionRequest, RenameRequest
from contracts.knowledge.scope import ConversationKnowledgeScopeUpdateRequest
from contracts.agent.requests import WorkbenchConfigUpdateRequest
from contracts.errors.exceptions import FirstTurnPendingError
from contracts.errors.exceptions import ModelOutletConflictError, ModelOutletValidationError, AppException, ConversationNotFoundError, ValidationError, TokenExpiredError, AgentDraftEditError, WorkbenchConfigVersionConflict, WorkbenchError
import logging
from http import HTTPStatus
from typing import Annotated, Any, Dict, Literal, Optional

from fastapi import APIRouter, Header, HTTPException, Path, Query, Request
from starlette.concurrency import run_in_threadpool
from contracts.conversation.messages import decode_history_cursor, encode_history_cursor
from contracts.constants.environment import ENABLE_AGENT_WORKBENCH

from management.services.conversation.service import conversation_history_page
from management.services.conversation.service import (
    get_conversation_question_preview,
    list_conversation_questions,
)
from management.services.conversation.service import (
    branch_conversation_service,
    create_new_conversation,
    delete_conversation_service,
    delete_conversations_batch_service,
    generate_conversation_title_service,
    get_conversation_history_service,
    get_sources_service,
    rename_conversation_service,
    update_conversation_knowledge_scope_service,
    update_conversation_workbench_config_service,
    update_message_opinion_service,
    get_message_id_by_index_impl,
)
from management.services.conversation.agent_history import (
    list_agent_group_conversation_ids,
    list_agent_group_conversations,
    list_agent_groups,
)
from permission.authentication.session import get_current_user_id, get_current_user_info
from contracts.agent.clarification import ClarificationResponse
from contracts.errors.exceptions import UnauthorizedError
from management.services.conversation.creation_mode import confirm_creation_mode


router = APIRouter(prefix="/conversation")


@router.post("/{conversation_id}/creation_mode_responses", response_model=ConversationResponse)
def confirm_creation_mode_endpoint(
    conversation_id: Annotated[int, Path(gt=0, le=2147483647)],
    response: "ClarificationResponse",
    authorization: Optional[str] = Header(None),
):
    """Record an owned AI confirmation without running a model or creating resources."""
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        data = confirm_creation_mode(conversation_id, response, user_id, tenant_id)
        return ConversationResponse(code=0, message="success", data=data)
    except (TokenExpiredError, UnauthorizedError) as exc:
        raise HTTPException(status_code=401, detail="Please login first") from exc
    except ConversationNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Workbench conversation not found") from exc
    except (ValidationError, AppException) as exc:
        raise HTTPException(status_code=422, detail="Creation confirmation is invalid or no longer available") from exc
    except Exception as exc:
        logging.getLogger(__name__).exception("Failed to record creation confirmation")
        raise HTTPException(status_code=500, detail="Failed to record creation confirmation") from exc


@router.get("/agent_groups", response_model=ConversationResponse)
async def list_agent_groups_endpoint(
    request: Request,
    authorization: Optional[str] = Header(None),
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
    cursor: Annotated[Optional[str], Query(max_length=2048)] = None,
    search: Annotated[str, Query(max_length=200)] = "",
    include_agent_id: list[int] = Query(default=[]),
    include_other: bool = False,
    view: Optional[str] = None,
    target_user_id: Optional[str] = None,
    tenant_id: Optional[str] = None,
    category: Literal["agent_chat", "workbench"] = "agent_chat",
):
    """Return paginated Agent-chat groups and pinned groups outside the page."""
    if view is not None or target_user_id is not None or tenant_id is not None or (cursor and len(cursor) > 512):
        raise HTTPException(status_code=422, detail="Invalid conversation directory parameters")
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        if len(include_agent_id) > 100 or any(agent_id <= 0 for agent_id in include_agent_id):
            raise ValueError("Invalid included Agent groups")
        data = list_agent_groups(
            user_id,
            tenant_id,
            limit,
            cursor,
            search,
            include_agent_id,
            include_other,
        )
        return ConversationResponse(code=0, message="success", data=data)
    except ValueError as exc:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc)) from exc
    except TokenExpiredError as exc:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        logging.exception("Failed to list Agent conversation groups")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            detail="Failed to list Agent conversation groups",
        ) from exc


@router.get("/agent_groups/{group_key}/conversations", response_model=ConversationResponse)
async def list_agent_group_conversations_endpoint(
    request: Request,
    group_key: str,
    authorization: Optional[str] = Header(None),
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
    cursor: Annotated[Optional[str], Query(max_length=2048)] = None,
    search: Annotated[str, Query(max_length=200)] = "",
    view: Optional[str] = None,
    target_user_id: Optional[str] = None,
    tenant_id: Optional[str] = None,
    category: Literal["agent_chat", "workbench"] = "agent_chat",
):
    """Return a paginated Agent-chat history group without message bodies."""
    if view is not None or target_user_id is not None or tenant_id is not None or (cursor and len(cursor) > 512):
        raise HTTPException(status_code=422, detail="Invalid conversation directory parameters")
    try:
        user_id, _ = get_current_user_id(authorization)
        data = list_agent_group_conversations(user_id, group_key, limit, cursor, search)
        return ConversationResponse(code=0, message="success", data=data)
    except ValueError as exc:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc)) from exc
    except TokenExpiredError as exc:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        logging.exception("Failed to list Agent group conversations")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            detail="Failed to list Agent group conversations",
        ) from exc


@router.get("/agent_groups/{agent_id}/conversation_ids", response_model=ConversationResponse)
async def list_agent_group_conversation_ids_endpoint(
    agent_id: Annotated[int, Path(gt=0, le=2147483647)],
    authorization: Optional[str] = Header(None),
):
    """Return all active conversation IDs for one Agent, scoped to its owner."""
    try:
        user_id, _ = get_current_user_id(authorization)
        data = list_agent_group_conversation_ids(user_id, agent_id)
        return ConversationResponse(code=0, message="success", data=data)
    except ValueError as exc:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc)) from exc
    except TokenExpiredError as exc:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        logging.exception("Failed to list Agent conversation IDs")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            detail="Failed to list Agent conversation IDs",
        ) from exc


@router.put("/create", response_model=ConversationResponse)
async def create_new_conversation_endpoint(request: ConversationRequest, authorization: Optional[str] = Header(None)):
    """
    Create a new conversation

    Args:
        request: ConversationRequest object containing:
            - title: Conversation title, default is "New Conversation"
        authorization: Authorization header

    Returns:
        ConversationResponse object containing:
            - conversation_id: Conversation ID
            - conversation_title: Conversation title
            - create_time: Creation timestamp (milliseconds)
            - update_time: Update timestamp (milliseconds)
    """
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        conversation_data = create_new_conversation(request.title, user_id)
        return ConversationResponse(code=0, message="success", data=conversation_data)
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except AppException:
        raise
    except Exception as e:
        logging.error(f"Failed to create conversation: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/creator_histories", response_model=ConversationResponse)
async def list_creator_histories_endpoint(
    kind: Literal["agent", "skill"],
    target_id: Annotated[int, Query(gt=0, le=2147483647)],
    authorization: Optional[str] = Header(None),
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """List the current user's creation conversations for one tenant-owned target."""
    from management.services.conversation.creator.histories import list_creator_histories
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        data = list_creator_histories(kind=kind, target_id=target_id, user_id=user_id,
                                     tenant_id=tenant_id, offset=offset, limit=limit)
        return ConversationResponse(code=0, message="success", data=data)
    except TokenExpiredError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except WorkbenchError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code}) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/list", response_model=ConversationResponse)
async def list_conversations_endpoint(
    today_start_ms: Annotated[int, Query(ge=0)],
    week_start_ms: Annotated[int, Query(ge=0)],
    authorization: Optional[str] = Header(None),
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[Optional[int], Query(ge=1, le=100)] = None,
    conversation_type: Annotated[Optional[str], Query(pattern="^(agent_chat|workbench)$")] = None,
    cursor: Annotated[Optional[str], Query(max_length=512)] = None,
):
    """
    Get all conversation list

    Args:
        authorization: Authorization header

    Returns:
        ConversationResponse object containing conversation list
    """
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        if not user_id:
            raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail="Unauthorized access, Please login first")
        conversations = conversation_history_page(
            user_id, today_start_ms, week_start_ms, limit, offset, conversation_type, cursor,
        )
        return ConversationResponse(code=0, message="success", data=conversations)
    except ValueError as exc:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc)) from exc
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logging.error(f"Failed to get conversation list: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/rename", response_model=ConversationResponse)
async def rename_conversation_endpoint(request: RenameRequest, authorization: Optional[str] = Header(None)):
    """
    Rename a conversation

    Args:
        request: RenameRequest object containing:
            - conversation_id: Conversation ID
            - name: New conversation title
        authorization: Authorization header

    Returns:
        ConversationResponse object
    """
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        kwargs = {"only_if_default_title": True} if request.only_if_default_title else {}
        renamed = rename_conversation_service(request.conversation_id, request.name, user_id, **kwargs)
        return ConversationResponse(code=0, message="success", data=renamed)
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logging.error(f"Failed to rename conversation: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/branch", response_model=ConversationResponse)
async def branch_conversation_endpoint(
    request: BranchConversationRequest, authorization: Optional[str] = Header(None)
):
    """
    Branch a conversation into a new one up to and including the given turn

    Args:
        request: BranchConversationRequest object containing:
            - conversation_id: Source conversation ID
            - turn_index: 1-based Q&A turn (inclusive) marking the branch point
        authorization: Authorization header

    Returns:
        ConversationResponse object containing:
            - conversation_id: New conversation ID
            - conversation_title: New conversation title (suffixed with the branch marker)
            - branched_message_count: Number of copied messages
    """
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        target = {
            key: value
            for key, value in request.model_dump(
                include={"source_message_id", "answer_index", "first_user_message_id"}
            ).items()
            if value is not None
        }
        branched = branch_conversation_service(
            request.conversation_id, request.turn_index, user_id, **target
        )
        return ConversationResponse(code=0, message="success", data=branched)
    except ValueError as exc:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc)) from exc
    except ConversationNotFoundError as exc:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc)) from exc
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except AppException:
        raise
    except HTTPException:
        raise
    except Exception as e:
        logging.exception(f"Failed to branch conversation: {str(e)}")
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            detail="Failed to branch conversation",
        ) from e


@router.delete("/{conversation_id}", response_model=ConversationResponse)
async def delete_conversation_endpoint(conversation_id: int, authorization: Optional[str] = Header(None)):
    """
    Delete specified conversation

    Args:
        conversation_id: Conversation ID to delete
        authorization: Authorization header

    Returns:
        ConversationResponse object
    """
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        await delete_conversation_service(conversation_id, user_id, tenant_id)
        return ConversationResponse(code=0, message="success", data=True)
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logging.error(f"Failed to delete conversation: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/batch-delete", response_model=ConversationResponse)
async def delete_conversations_batch_endpoint(
    request: BatchDeleteConversationRequest, authorization: Annotated[Optional[str], Header()] = None
):
    """
    Batch-delete conversations owned by the current user

    Args:
        request: BatchDeleteConversationRequest containing conversation_ids
        authorization: Authorization header

    Returns:
        ConversationResponse with deleted_count and failed_ids
    """
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        result = await delete_conversations_batch_service(request.conversation_ids, user_id, tenant_id)
        return ConversationResponse(code=0, message="success", data=result)
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logging.exception("Failed to batch delete conversations")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/{conversation_id}", response_model=ConversationResponse)
async def get_conversation_history_endpoint(
    conversation_id: int,
    authorization: Optional[str] = Header(None),
    turn_limit: Annotated[int | None, Query(ge=1, le=100)] = None,
    cursor: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    around_message_id: Annotated[int | None, Query(gt=0, lt=2**31)] = None,
    newer_cursor: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
):
    """
    Get complete history or opt in to a page of conversation turns.

    Args:
        conversation_id: Conversation ID
        authorization: Authorization header

    Returns:
        ConversationResponse object containing conversation history
    """
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        if around_message_id is not None:
            if cursor is not None or newer_cursor is not None or turn_limit is not None:
                raise HTTPException(status_code=400, detail="Choose a cursor page or a question window")
            history_data = await run_in_threadpool(
                get_conversation_history_service, conversation_id, user_id, around_message_id=around_message_id,
            )
            if not history_data:
                raise HTTPException(status_code=404, detail="Question not found")
            return ConversationResponse(code=0, message="success", data=history_data)
        if newer_cursor is not None:
            if cursor is not None:
                raise HTTPException(status_code=400, detail="Choose one pagination direction")
            try:
                after_turn = decode_history_cursor(conversation_id, newer_cursor)
            except ValueError as exc:
                raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc)) from exc
            history_data = await run_in_threadpool(
                get_conversation_history_service, conversation_id, user_id,
                turn_limit=turn_limit or 20, after_turn=after_turn,
            )
            return ConversationResponse(code=0, message="success", data=history_data)
        if cursor is not None:
            try:
                before_turn = decode_history_cursor(conversation_id, cursor)
            except ValueError as exc:
                raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc)) from exc
            turn_limit = turn_limit or 20
        else:
            before_turn = None
        if turn_limit is None:
            history_data = get_conversation_history_service(conversation_id, user_id)
        else:
            history_data = await run_in_threadpool(
                get_conversation_history_service, conversation_id, user_id,
                turn_limit=turn_limit, before_turn=before_turn,
            )
        return ConversationResponse(code=0, message="success", data=history_data)
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logging.error(f"Failed to get conversation history: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/{conversation_id}/questions", response_model=ConversationResponse)
def get_conversation_questions_endpoint(
    conversation_id: int,
    authorization: Optional[str] = Header(None),
    limit: Annotated[int, Query(ge=1, le=60)] = 40,
    cursor: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
):
    """Return a page of question summaries independent of message history."""
    try:
        user_id, _ = get_current_user_id(authorization)
    except UnauthorizedError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    try:
        before = decode_history_cursor(conversation_id, cursor) if cursor is not None else None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    items, boundary = list_conversation_questions(conversation_id, user_id, limit, before)
    return ConversationResponse(code=0, message="success", data={
        "items": items,
        "next_cursor": encode_history_cursor(conversation_id, boundary) if boundary is not None else None,
    })


@router.get("/{conversation_id}/questions/{message_id}/preview", response_model=ConversationResponse)
def get_conversation_question_preview_endpoint(
    conversation_id: int,
    message_id: Annotated[int, Path(gt=0, lt=2**31)],
    authorization: Optional[str] = Header(None),
):
    """Return a bounded excerpt from the question's stored final reply."""
    try:
        user_id, _ = get_current_user_id(authorization)
        excerpt = get_conversation_question_preview(conversation_id, user_id, message_id)
    except UnauthorizedError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except ConversationNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Question not found") from exc
    return ConversationResponse(code=0, message="success", data={"reply_excerpt": excerpt})


@router.put("/{conversation_id}/knowledge-scope", response_model=ConversationResponse)
async def update_conversation_knowledge_scope_endpoint(
    conversation_id: int,
    request: ConversationKnowledgeScopeUpdateRequest,
    authorization: Optional[str] = Header(None),
):
    """Replace the desired knowledge scope for an existing conversation."""
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        scope = request.scope.model_dump(mode="json") if request.scope is not None else None
        version_kwargs = {}
        if request.expected_workbench_config_version is not None:
            version_kwargs["expected_workbench_config_version"] = request.expected_workbench_config_version
        result = update_conversation_knowledge_scope_service(
            conversation_id=conversation_id,
            knowledge_scope=scope,
            user_id=user_id,
            tenant_id=tenant_id,
            **version_kwargs,
        )
        return ConversationResponse(
            code=0,
            message="success",
            data=result,
        )
    except ConversationNotFoundError as exc:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc)) from exc
    except FirstTurnPendingError as exc:
        raise HTTPException(status_code=exc.http_status, detail={"code": "FIRST_TURN_PENDING"}) from exc
    except WorkbenchConfigVersionConflict as exc:
        raise HTTPException(
            status_code=HTTPStatus.CONFLICT,
            detail={
                "code": "WORKBENCH_CONFIG_VERSION_CONFLICT",
                "current_version": exc.current_version,
            },
        ) from exc
    except ValidationError as exc:
        raise HTTPException(
            status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except HTTPException:
        raise
    except TokenExpiredError as exc:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc))
    except Exception as exc:
        logging.error("Failed to update conversation knowledge scope: %s", exc)
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(exc)) from exc


@router.patch("/{conversation_id}/workbench-config", response_model=ConversationResponse)
async def update_conversation_workbench_config_endpoint(
    conversation_id: int,
    request: WorkbenchConfigUpdateRequest,
    authorization: Optional[str] = Header(None),
):
    """Replace canonical Workbench config using its independent optimistic lock."""
    if not ENABLE_AGENT_WORKBENCH:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail={"code": "WORKBENCH_DISABLED"})

    try:
        user_id, _ = get_current_user_id(authorization)
        result = update_conversation_workbench_config_service(
            conversation_id=conversation_id,
            config=request.config.model_dump(mode="json"),
            expected_version=request.expected_version,
            user_id=user_id,
        )
        return ConversationResponse(code=0, message="success", data=result)
    except ConversationNotFoundError as exc:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc)) from exc
    except FirstTurnPendingError as exc:
        raise HTTPException(status_code=exc.http_status, detail={"code": "FIRST_TURN_PENDING"}) from exc
    except WorkbenchConfigVersionConflict as exc:
        raise HTTPException(
            status_code=HTTPStatus.CONFLICT,
            detail={
                "code": "WORKBENCH_CONFIG_VERSION_CONFLICT",
                "current_version": exc.current_version,
            },
        ) from exc
    except WorkbenchError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code}) from exc
    except (ValueError, ValidationError) as exc:
        raise HTTPException(
            status_code=HTTPStatus.UNPROCESSABLE_ENTITY, detail={"code": "WORKBENCH_CONFIG_INVALID"}
        ) from exc


@router.get("/{conversation_id}/model_preferences", response_model=ConversationResponse)
async def get_conversation_model_preferences(conversation_id: int, authorization: Optional[str] = Header(None)):
    from nexent.core.concurrency import run_blocking
    from management.services.conversation.model_preferences import read_model_preferences

    user_id, _ = get_current_user_id(authorization)
    try:
        result = await run_blocking("conversation-model-preferences-read", read_model_preferences, conversation_id, user_id)
        return ConversationResponse(code=0, message="success", data=result)
    except ConversationNotFoundError:
        raise HTTPException(status_code=404, detail="CONVERSATION_NOT_FOUND") from None


@router.patch("/{conversation_id}/model_preferences", response_model=ConversationResponse)
async def patch_conversation_model_selection(conversation_id: int, request: ConversationModelSelectionPatch,
    authorization: Optional[str] = Header(None)):
    from nexent.core.concurrency import run_blocking
    from management.services.conversation.model_preferences import patch_model_selection
    from contracts.errors.exceptions import ForbiddenError, RunModelControlsError

    user_id, tenant_id = get_current_user_id(authorization)
    try:
        result = await run_blocking("conversation-model-selection-update", patch_model_selection,
            conversation_id, request, user_id, tenant_id)
        return ConversationResponse(code=0, message="success", data=result)
    except ConversationNotFoundError:
        raise HTTPException(status_code=404, detail="CONVERSATION_NOT_FOUND") from None
    except FirstTurnPendingError as exc:
        raise HTTPException(status_code=exc.http_status, detail={"code": "FIRST_TURN_PENDING"}) from exc
    except ModelOutletConflictError:
        raise HTTPException(status_code=409, detail={"code": "MODEL_PREFERENCE_VERSION_CONFLICT"}) from None
    except ForbiddenError:
        raise HTTPException(status_code=403, detail="MODEL_SELECTION_FORBIDDEN") from None
    except RunModelControlsError as error:
        status = {"model_not_available": 404, "model_unavailable": 409, "model_type_invalid": 400}.get(error.code, 422)
        raise HTTPException(status_code=status, detail={"code": error.code}) from None


@router.get("/{conversation_id}/model_preferences/{model_id}", response_model=ConversationResponse)
async def get_conversation_model_preference_view(conversation_id: int, model_id: int, authorization: Optional[str] = Header(None)):
    from nexent.core.concurrency import run_blocking
    from management.services.conversation.model_preferences import read_model_preference_view

    user_id, tenant_id = get_current_user_id(authorization)
    try:
        result = await run_blocking("conversation-model-preference-view", read_model_preference_view,
            conversation_id, model_id, user_id, tenant_id)
        return ConversationResponse(code=0, message="success", data=result)
    except ConversationNotFoundError:
        raise HTTPException(status_code=404, detail="CONVERSATION_NOT_FOUND") from None
    except ModelOutletValidationError as error:
        raise HTTPException(status_code=422, detail={"code": error.category, "field": error.path}) from None


@router.patch("/{conversation_id}/model_preferences/{model_id}", response_model=ConversationResponse)
async def patch_conversation_model_preferences(conversation_id: int, model_id: int,
    request: ConversationModelPreferencePatch, authorization: Optional[str] = Header(None)):
    from nexent.core.concurrency import run_blocking
    from management.services.conversation.model_preferences import patch_model_preferences

    user_id, tenant_id = get_current_user_id(authorization)
    try:
        result = await run_blocking("conversation-model-preferences-update", patch_model_preferences,
            conversation_id, model_id, request, user_id, tenant_id)
        return ConversationResponse(code=0, message="success", data=result)
    except ConversationNotFoundError:
        raise HTTPException(status_code=404, detail="CONVERSATION_NOT_FOUND") from None
    except FirstTurnPendingError as exc:
        raise HTTPException(status_code=exc.http_status, detail={"code": "FIRST_TURN_PENDING"}) from exc
    except ModelOutletConflictError:
        raise HTTPException(status_code=409, detail={"code": "MODEL_PREFERENCE_VERSION_CONFLICT"}) from None
    except ModelOutletValidationError as error:
        raise HTTPException(status_code=422, detail={"code": error.category, "field": error.path}) from None


@router.post("/sources", response_model=Dict[str, Any])
async def get_sources_endpoint(request: Dict[str, Any], authorization: Optional[str] = Header(None)):
    """
    Get message source information (images and search results)

    Args:
        request: Request body containing optional fields:
            - conversation_id: Conversation ID
            - message_id: Message ID
            - type: Source type, default is "all", options are "image", "search", or "all"
        authorization: Authorization header

    Returns:
        Dict containing source information
    """
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        conversation_id = request.get("conversation_id")
        message_id = request.get("message_id")
        source_type = request.get("type", "all")
        return get_sources_service(conversation_id, message_id, source_type, user_id)
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except Exception as e:
        logging.error(f"Failed to get message sources: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/generate_title", response_model=ConversationResponse)
async def generate_conversation_title_endpoint(
    request: GenerateTitleRequest, http_request: Request, authorization: Optional[str] = Header(None)
):
    """
    Generate conversation title from user question

    This endpoint generates title immediately after user sends a message,
    using only the question content instead of waiting for full conversation.

    Args:
        request: GenerateTitleRequest object containing:
            - conversation_id: Conversation ID
            - question: User's question content
        http_request: http request containing language info
        authorization: Authorization header

    Returns:
        ConversationResponse object containing generated title
    """
    try:
        user_id, tenant_id, language = get_current_user_info(authorization=authorization, request=http_request)
        title = await generate_conversation_title_service(
            request.conversation_id,
            request.question,
            user_id,
            tenant_id=tenant_id,
            language=language,
            model_id=request.model_id,
        )
        return ConversationResponse(code=0, message="success", data=title)
    except TokenExpiredError as e:
        logging.warning("Session expired")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except ValidationError as exc:
        raise HTTPException(
            status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except Exception as e:
        logging.error(f"Failed to generate conversation title: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/message/update_opinion", response_model=ConversationResponse)
async def update_opinion_endpoint(request: OpinionRequest, authorization: Optional[str] = Header(None)):
    """
    Update message like/dislike status

    Args:
        request: OpinionRequest object containing message_id and opinion
        authorization: Authorization header

    Returns:
        ConversationResponse object
    """
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        source = update_message_opinion_service(request, user_id, tenant_id)
        if source:
            from management.services.conversation.reply_wakeup import notify_reply
            notify_reply(source, user_id, tenant_id)
        return ConversationResponse(code=0, message="success", data=True)
    except (AppException, TokenExpiredError, UnauthorizedError):
        raise
    except ConversationNotFoundError as exc:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc)) from exc
    except Exception as e:
        logging.error(f"Failed to update message like/dislike: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/message/id", response_model=ConversationResponse)
async def get_message_id_endpoint(request: MessageIdRequest):
    """
    Get message ID by conversation ID and message index

    Args:
        request: MessageIdRequest object containing:
            - conversation_id: Conversation ID
            - message_index: Message index

    Returns:
        ConversationResponse object containing message_id
    """
    try:
        message_id = await get_message_id_by_index_impl(request.conversation_id, request.message_index)
        return ConversationResponse(code=0, message="success", data=message_id)
    except ConversationNotFoundError as exc:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc)) from exc
    except Exception as e:
        logging.error(f"Failed to get message ID: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail=str(e))


@router.patch("/{conversation_id}/target")
async def bind_creation_target_endpoint(conversation_id: int, target: ConversationTarget, authorization: Optional[str] = Header(None)):
    """Bind a saved creator resource without changing executor identity or history."""
    from management.services.conversation.creator.targets import bind_creator_target
    user_id, tenant_id = get_current_user_id(authorization)
    try:
        result = bind_creator_target(conversation_id, target.model_dump(), user_id, tenant_id)
        return {"code": 0, "data": {"target": result}, "message": "success"}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except AgentDraftEditError as exc:
        status = 404 if exc.code == "agent_not_found" else 403
        raise HTTPException(status_code=status, detail={"code": exc.code}) from exc
    except WorkbenchError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code}) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
