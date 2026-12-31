# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from management.db.conversation.repository import get_conversation_list_page
from management.db.conversation import repository as conversation_repository
import asyncio
import json
import logging

from contracts.conversation.messages import MessageSource
from agentos.knowledge.protocol import validate_knowledge_source_reference

from nexent.core.agents.prompt.user_context import (
    strip_current_time_prefix,
)
from datetime import datetime
from typing import Any, Dict, List, Optional

from nexent.monitor import get_monitoring_manager, set_monitoring_context, set_monitoring_operation

from contracts.constants.constants import LANGUAGE
from contracts.constants.constants import MODEL_CONFIG_MAPPING
from contracts.constants.constants import MESSAGE_ROLE, DEFAULT_EN_TITLE, DEFAULT_ZH_TITLE
from contracts.agent.requests import AgentRequest
from contracts.conversation.messages import (
    MESSAGE_ANNOTATIONS_UNIT_TYPE,
    MESSAGE_EDIT_ORIGIN_UNIT_TYPE,
    MessageRequest,
    MessageUnit,
    encode_history_cursor,
    normalize_message_annotations,
    parse_message_annotation_unit,
)
from contracts.errors.exceptions import AppException, ConversationNotFoundError, ValidationError
from contracts.constants.constants import CHAT_MODE_VALUES
from management.db.conversation.repository import (
    branch_conversation,
    create_conversation,
    create_conversation_message,
    create_message_unit,
    create_source_image,
    create_source_search,
    delete_conversation,
    delete_conversations_batch,
    get_conversation,
    get_conversation_history,
    get_historical_context,
    get_latest_assistant_message_id,
    get_latest_user_message_id,
    get_message_id_by_index,
    get_source_images_by_conversation,
    get_source_images_by_message,
    get_source_searches_by_conversation,
    get_source_searches_by_message,
    rename_conversation,
    save_history_summary,
    update_conversation_agent_id,
    update_conversation_chat_mode,
    update_conversation_knowledge_scope,
    replace_conversation_workbench_config,
    replace_conversation_workbench_and_metadata,
    update_conversation_message_content,
    update_conversation_message_status,
    update_message_minio_files,
    update_message_opinion,
    update_message_unit_content,
    update_message_unit_status,
)
from infrastructure.rdb.conversation_projection import (
    persist_assistant_run_batch as persist_assistant_run_batch_db,
)
# Public read facade consumed by Agent subscriptions; these are intentional re-exports.
from management.db.conversation.repository import (  # noqa: F401
    get_last_unit_for_message,
    get_latest_assistant_message,
)
from infrastructure.rdb.model_records import get_model_by_model_id
from agentos.protocol import ChatOptions
from management.services.model.runtime_api import invoke_chat_prompt
from management.db.conversation.repository import append_conversation_user_message, resolve_conversation_retry_user
from management.services.configuration.tenant.settings import tenant_config_manager
from nexent.core.agents.prompt.auxiliary import compose_auxiliary_prompt
from nexent.core.models.response_text import remove_think_blocks
from nexent.core.agents.output.native_events import is_runtime_event
from management.services.conversation.history_projection import normalize_nexent_history, project_runtime_history
from infrastructure.workbench_credentials import public_workbench_config

logger = logging.getLogger("conversation_management_service")
monitoring_manager = get_monitoring_manager()


def save_message(request: MessageRequest, user_id: str, tenant_id: str,
                  status: str = 'completed', *, message_source: MessageSource = MessageSource.CHAT,
                  execution_identity=None, streaming_owner: str | None = None) -> int:
    """
    Insert only the ConversationMessage row for a new message.

    Args:
        request: MessageRequest object containing:
            - conversation_id: Required, conversation ID
            - message_idx: Message index (integer type)
            - role: Message role
            - message: List of message units (the string/final_answer unit, if any,
              is used to populate message_content; all units are then persisted
              via separate ``save_message_unit`` calls)
            - minio_files: List of object_names for files stored in minio
        user_id: Identifier of the user creating the message
        tenant_id: Identifier of the tenant
        status: Lifecycle status of the message
            (pending / streaming / completed / failed / stopped)

    Returns:
        int: Newly created message_id

    Raises:
        Exception: If conversation_id is missing or the insert fails
    """
    if tenant_id is None or user_id is None:
        logging.warning("Missing tenant_id or user_id to save message")

    message_data = request.model_dump()

    conversation_id = message_data.get('conversation_id')
    if not conversation_id:
        raise Exception(
            "conversation_id is required, please call /conversation/create to create a conversation first")

    message_units = message_data.get('message') or []
    string_content = None
    for unit in message_units:
        if unit.get('type') in ('string', 'final_answer'):
            string_content = unit.get('content')
            break

    if string_content is None and message_units:
        string_content = ""

    message_data_copy = {
        'conversation_id': conversation_id,
        'message_idx': message_data['message_idx'],
        'role': message_data['role'],
        'content': string_content or "",
        'minio_files': message_data.get('minio_files'),
    }
    if message_data.get('clarification_response') is not None:
        message_data_copy['clarification_response'] = message_data['clarification_response']
    options = {"execution_identity": execution_identity} if execution_identity is not None else {}
    if streaming_owner is not None:
        options["streaming_owner"] = streaming_owner
    if message_data.get('annotations') is not None:
        message_data_copy['annotations'] = message_data['annotations']
    return create_conversation_message(
        message_data_copy, user_id, status=status, message_source=message_source, **options,
    )


def save_message_unit(message_id: int, conversation_id: int, unit_index: int,
                      unit_type: str, unit_content: Any,
                      user_id: Optional[str] = None,
                      unit_status: str = 'completed',
                      tool_call_id: Optional[str] = None,
                      invocation_id: Optional[str] = None) -> int:
    """
    Insert exactly one ConversationMessageUnit row.

    Args:
        message_id: Parent message ID
        conversation_id: Conversation ID
        unit_index: Sequence number for frontend display sorting
        unit_type: Type of the unit (e.g. "model_output_code", "final_answer")
        unit_content: Complete content of the unit
        user_id: Identifier of the user creating the unit
        unit_status: Lifecycle status (streaming / completed)
        tool_call_id: Unique ID of the originating tool invocation. None for
            units that are not tied to a specific tool call.
        invocation_id: Identifies which sub-agent invocation produced this unit.
            Used by the frontend history adapter to route deep-thinking /
            reasoning chunks into the correct nested sub-agent card.

    Returns:
        int: Newly created unit_id
    """
    return create_message_unit(
        message_id=message_id,
        conversation_id=conversation_id,
        unit_index=unit_index,
        unit_type=unit_type,
        unit_content=unit_content,
        user_id=user_id,
        unit_status=unit_status,
        tool_call_id=tool_call_id,
        invocation_id=invocation_id,
    )


def persist_assistant_run_batch(
    message_id: int,
    conversation_id: int,
    message_content: str,
    terminal_status: str,
    message_units: List[Dict[str, Any]],
    search_records: List[Dict[str, Any]],
    image_urls: List[str],
    skill_files: List[Dict[str, Any]],
    automation_proposals: List[Dict[str, Any]],
    user_id: str,
    tenant_id: str,
    projection_run_id: str | None = None,
) -> Dict[int, int]:
    """Persist one assistant run and its related records atomically."""
    projection_options = {"projection_run_id": projection_run_id} if projection_run_id is not None else {}
    return persist_assistant_run_batch_db(
        message_id=message_id,
        conversation_id=conversation_id,
        message_content=message_content,
        terminal_status=terminal_status,
        message_units=message_units,
        search_records=search_records,
        image_urls=image_urls,
        skill_files=skill_files,
        automation_proposals=automation_proposals,
        user_id=user_id,
        tenant_id=tenant_id,
        **projection_options,
    )


def persist_history_summary_candidate(
    conversation_id: int, candidate: Any, user_id: str, tenant_id: str,
) -> int:
    """Backend persistence boundary injected into the SDK context runtime."""
    def field(name: str, default: Any = None) -> Any:
        return candidate.get(name, default) if isinstance(candidate, dict) \
            else getattr(candidate, name, default)

    return save_history_summary(
        conversation_id=conversation_id,
        user_id=user_id,
        tenant_id=tenant_id,
        summary=field("summary"),
        covered_through_message_id=field("covered_through_message_id"),
        previous_summary_unit_id=field("previous_summary_unit_id"),
        trigger=field("trigger"),
        history_tokens_before=field("history_tokens_before"),
        history_tokens_after=field("history_tokens_after"),
        compaction_attempts=field("compaction_attempts"),
        compaction_trigger_threshold_tokens=field("compaction_trigger_threshold_tokens"),
        compaction_target_tokens=field("compaction_target_tokens"),
    )


def load_historical_context(
    conversation_id: int, current_user_message_id: int,
    user_id: str, tenant_id: str,
) -> Optional[Dict[str, Any]]:
    """Load only the authorized checkpoint and completed turns needed by SDK."""
    return get_historical_context(
        conversation_id=conversation_id,
        current_user_message_id=current_user_message_id,
        user_id=user_id,
        tenant_id=tenant_id,
    )


def get_current_run_user_message_id(conversation_id: int, user_id: str) -> Optional[int]:
    """Resolve the persisted boundary for the run that was just saved."""
    return get_latest_user_message_id(conversation_id, user_id)


def update_message_status(message_id: int, status: str, user_id: str) -> None:
    """Update the lifecycle status of a conversation message."""
    update_conversation_message_status(message_id, status, user_id=user_id)


def update_unit_status(unit_id: int, status: str, user_id: str) -> None:
    """Update the unit_status field of a message unit."""
    update_message_unit_status(unit_id, status, user_id=user_id)


def update_unit_content(unit_id: int, content: str, user_id: str) -> None:
    """Update the unit_content field of a message unit."""
    update_message_unit_content(unit_id, content, user_id=user_id)


def update_message_content(message_id: int, content: str, user_id: str) -> None:
    """Update the message_content field of a conversation message."""
    update_conversation_message_content(message_id, content, user_id=user_id)


def save_source_image(image_data: Dict[str, Any]) -> int:
    """
    Persist a single image source reference for a message.

    Args:
        image_data: Dictionary with message_id, conversation_id, image_url

    Returns:
        int: Newly created image_id, or -1 if duplicate
    """
    return create_source_image(image_data)


def save_source_search(search_data: Dict[str, Any], user_id: Optional[str] = None) -> int:
    """
    Persist a single search source reference for a message.

    Args:
        search_data: Dictionary of search result fields
        user_id: Identifier of the user creating the search record

    Returns:
        int: Newly created search_id
    """
    return create_source_search(search_data, user_id=user_id)


def save_conversation_user(request: AgentRequest, user_id: str, tenant_id: str) -> None:
    """Reserve one user turn and bind its committed identity to trajectory capture."""
    request.__dict__.pop("_trajectory_message_receipt", None)
    source = MessageSource(getattr(request, "_message_source", MessageSource.CHAT))
    retry_id = getattr(request, "retry_user_message_id", None)
    if type(retry_id) is int:
        message_id, message_index = resolve_conversation_retry_user(
            request.conversation_id, user_id, retry_id, request.retry_message_index,
            strip_current_time_prefix(request.query), request.minio_files,
        )
    else:
        edited_from = getattr(request, "edited_from_message_id", None)
        annotations = normalize_message_annotations(getattr(request, "annotations", None))
        message_id, message_index = append_conversation_user_message(
            request.conversation_id, strip_current_time_prefix(request.query), request.minio_files, user_id,
            **({"message_source": source} if source != MessageSource.CHAT else {}),
            **({"annotations": annotations} if annotations is not None else {}),
            **({"edited_from_message_id": edited_from} if edited_from is not None else {}),
            **({"clarification_response": request.clarification_response.model_dump(mode="json")}
               if getattr(request, "clarification_response", None) is not None else {}),
        )
    request._runtime_user_message_id = message_id
    request._runtime_user_message_index = message_index
    if type(message_id) is int and 0 < message_id <= 2147483647:
        request.__dict__["_trajectory_message_receipt"] = {
            "message_id": str(message_id),
            "tenant_id": tenant_id,
            "user_id": user_id,
            "conversation_id": str(request.conversation_id),
        }


def save_conversation_assistant(request: AgentRequest, messages: List[str], user_id: str, tenant_id: str):
    """
    Batch-persist the assistant-side message and all of its units.

    Kept for backwards compatibility and debug flows. The streaming agent run
    persists units incrementally via ``save_message_unit`` instead of going
    through this function. New callers should use ``save_message`` +
    ``save_message_unit`` directly.

    Raises ``NotImplementedError`` because the incremental streaming flow
    replaces this path; calling it would double-write the assistant message.
    """
    raise NotImplementedError(
        "save_conversation_assistant has been replaced by the incremental "
        "save_message / save_message_unit flow used by _stream_agent_chunks."
    )


async def call_llm_for_title(
    question: str,
    tenant_id: str,
    language: str = LANGUAGE["ZH"],
    model_id: Optional[int] = None,
    *,
    user_id: str,
) -> str:
    """Generate a title through the signed Runtime model interface."""
    default_title = DEFAULT_EN_TITLE if language == LANGUAGE["EN"] else DEFAULT_ZH_TITLE
    if model_id is not None:
        model_config = get_model_by_model_id(model_id, tenant_id)
        if not model_config:
            raise ValidationError("Selected model is unavailable")
        if model_config.get("model_type") != "llm":
            raise ValidationError("Selected model is not an LLM model")
    else:
        model_config = tenant_config_manager.get_model_config(
            key=MODEL_CONFIG_MAPPING["llm"], tenant_id=tenant_id,
        )
        model_id = (model_config or {}).get("model_id")
        if not model_id:
            return default_title

    display_name = model_config.get("display_name") or ""
    set_monitoring_context(tenant_id=tenant_id, user_id=user_id)
    set_monitoring_operation("title_generation", display_name=display_name or None)
    prompt = compose_auxiliary_prompt(language, "chat_title", {"question": question})
    content = await invoke_chat_prompt(
        model_id=model_id,
        system_prompt=prompt.system,
        user_prompt=prompt.user,
        user_id=user_id,
        tenant_id=tenant_id,
        options=ChatOptions(temperature=0.7, top_p=0.95),
    )
    title = remove_think_blocks(content.strip()) if content and content.strip() else default_title
    logger.info("title_generation: %s -> %s", display_name or "unknown", title)
    return title


def update_conversation_title(conversation_id: int, title: str, user_id: str = None,
                              *, expected_snapshot: Optional[Dict[str, Any]] = None) -> bool:
    """
    Update conversation title

    Args:
        conversation_id: Conversation ID
        title: New title
        user_id: Reserved parameter, user ID
    Returns:
        bool: Whether the update was successful
    """
    kwargs = {"expected_snapshot": expected_snapshot} if expected_snapshot is not None else {}
    success = rename_conversation(conversation_id, title, user_id, **kwargs)
    if not success and expected_snapshot is None:
        raise ConversationNotFoundError(
            f"Conversation {conversation_id} does not exist or has been deleted"
        )
    return success


def create_new_conversation(
    title: str,
    user_id: str,
    agent_id: Optional[int] = None,
    chat_mode: Optional[str] = None,
    knowledge_scope: Optional[Dict[str, Any]] = None,
    runtime_metadata: Optional[Dict[str, Any]] = None,
    workbench_config: Optional[Dict[str, Any]] = None,
    target: Optional[Dict[str, Any]] = None,
    model_parameter_preferences: Optional[Dict[str, Any]] = None,
    selected_model_id: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Create a new conversation

    Args:
        title: Conversation title
        user_id: User ID
        agent_id: Agent used by the latest run in this conversation
        chat_mode: Initial UI chat mode

    Returns:
        Dict containing conversation data
    """
    try:
        create_kwargs = {
            "agent_id": agent_id,
            "chat_mode": chat_mode,
        }
        if target is not None:
            create_kwargs["target"] = target
        if knowledge_scope is not None:
            create_kwargs["knowledge_scope"] = knowledge_scope
        if runtime_metadata is not None:
            create_kwargs["runtime_metadata"] = runtime_metadata
        if workbench_config is not None:
            create_kwargs["workbench_config"] = workbench_config
        if selected_model_id is not None:
            create_kwargs["selected_model_id"] = selected_model_id
        if model_parameter_preferences:
            create_kwargs["model_parameter_preferences"] = model_parameter_preferences
        conversation_data = create_conversation(title, user_id, **create_kwargs)
        return conversation_data
    except AppException:
        raise
    except Exception as e:
        logging.error(f"Failed to create conversation: {str(e)}")
        raise Exception(str(e))


def branch_conversation_service(
    conversation_id: int,
    turn_index: int,
    user_id: str,
    source_message_id: Optional[int] = None,
    answer_index: Optional[int] = None,
    first_user_message_id: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Branch a conversation into a new one up to and including the given turn

    Args:
        conversation_id: Source conversation ID
        turn_index: 1-based Q&A turn (inclusive) marking the branch point
        user_id: User ID that must own the source conversation
        source_message_id: Exact persisted answer in the requested turn
        answer_index: 1-based runtime answer version when no persisted ID is available

    Returns:
        Dict[str, Any]: New conversation data

    Raises:
        ConversationNotFoundError: When the source conversation does not exist
    """
    if turn_index < 1:
        raise ValueError("turn_index must be a 1-based turn number")
    try:
        target = {}
        if source_message_id is not None:
            target["source_message_id"] = source_message_id
        if answer_index is not None:
            target["answer_index"] = answer_index
        if first_user_message_id is not None:
            target["first_user_message_id"] = first_user_message_id
        conversation_data = branch_conversation(
            conversation_id, turn_index, user_id=user_id, **target
        )
        if conversation_data is None:
            raise ConversationNotFoundError(
                "Conversation does not exist or has been deleted"
            )
        return conversation_data
    except (AppException, ConversationNotFoundError, ValueError):
        raise
    except Exception as e:
        logging.error(f"Failed to branch conversation: {str(e)}")
        raise Exception(str(e))


def update_conversation_workbench_config_service(
    conversation_id: int,
    config: Dict[str, Any],
    expected_version: int,
    user_id: str,
    only_if_changed: bool = False,
) -> Dict[str, Any]:
    """Validate and atomically replace a conversation Workbench declaration."""

    from contracts.agent.requests import WorkbenchSessionConfig

    normalized = WorkbenchSessionConfig.model_validate(config).model_dump(mode="json")
    return replace_conversation_workbench_config(
        conversation_id=conversation_id,
        user_id=user_id,
        config=normalized,
        expected_version=expected_version,
        only_if_changed=only_if_changed,
    )


def update_conversation_workbench_and_metadata_service(
    conversation_id: int,
    config: Dict[str, Any],
    expected_config_version: int,
    metadata: Dict[str, Any],
    expected_metadata_version: Optional[int],
    user_id: str,
) -> Dict[str, Any]:
    """Validate Workbench config and commit it with runtime metadata atomically."""

    from contracts.agent.requests import WorkbenchSessionConfig

    normalized = WorkbenchSessionConfig.model_validate(config).model_dump(mode="json")
    return replace_conversation_workbench_and_metadata(
        conversation_id=conversation_id,
        user_id=user_id,
        config=normalized,
        expected_config_version=expected_config_version,
        metadata=metadata,
        expected_metadata_version=expected_metadata_version,
    )


def get_conversation_service(
    conversation_id: int,
    user_id: str,
    tenant_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Return a conversation only within the requesting user and tenant scope."""
    return get_conversation(
        conversation_id=conversation_id,
        user_id=user_id,
        tenant_id=tenant_id,
    )


def update_conversation_agent_id_service(conversation_id: int, agent_id: int, user_id: str) -> bool:
    """
    Update the latest agent associated with a conversation.
    """
    try:
        success = update_conversation_agent_id(conversation_id, agent_id, user_id)
        if not success:
            raise Exception(f"Conversation {conversation_id} does not exist or has been deleted")
        return True
    except Exception as e:
        logging.error(f"Failed to update conversation agent: {str(e)}")
        raise Exception(str(e))


def update_conversation_chat_mode_service(
    conversation_id: int,
    chat_mode: str,
    user_id: str,
) -> bool:
    """
    Persist the UI chat mode (planning / execution) for a conversation.

    The frontend calls this whenever the user toggles the mode so that
    switching back to the conversation later can restore the same toggle
    without re-inferring it from stored message units.
    """
    if chat_mode not in CHAT_MODE_VALUES:
        raise ValueError(
            f"Invalid chat_mode '{chat_mode}'. Allowed values: {sorted(CHAT_MODE_VALUES)}"
        )
    try:
        success = update_conversation_chat_mode(
            conversation_id=conversation_id,
            chat_mode=chat_mode,
            user_id=user_id,
        )
        if not success:
            raise Exception(
                f"Conversation {conversation_id} does not exist or has been deleted"
            )
        return True
    except ValueError:
        raise
    except Exception as e:
        logging.error(f"Failed to update conversation chat mode: {str(e)}")
        raise Exception(str(e))


def _resolve_knowledge_scope_for_update(
    knowledge_scope: Dict[str, Any],
    **kwargs,
):
    """Load the scope resolver lazily to avoid service import cycles."""
    from contracts.knowledge.scope import ConversationKnowledgeScopeRequest
    from management.services.knowledge_base.scope import resolve_knowledge_scope

    return resolve_knowledge_scope(
        scope=ConversationKnowledgeScopeRequest.model_validate(knowledge_scope),
        **kwargs,
    )


def update_conversation_knowledge_scope_service(
    conversation_id: int,
    knowledge_scope: Optional[Dict[str, Any]],
    user_id: str,
    tenant_id: str,
    expected_workbench_config_version: Optional[int] = None,
) -> Dict[str, Any]:
    """Validate, preview, and replace a user-owned conversation knowledge scope."""
    conversation = get_conversation(
        conversation_id=conversation_id,
        user_id=user_id,
        tenant_id=tenant_id,
    )
    if conversation is None:
        raise ConversationNotFoundError(
            f"Conversation {conversation_id} does not exist or is not accessible"
        )
    canonical = conversation.get("workbench_config")
    if isinstance(canonical, dict):
        from management.services.agent.workbench import assert_workbench_version

        assert_workbench_version(conversation, expected_workbench_config_version)
        next_config = {**public_workbench_config(canonical), "knowledge_scope": knowledge_scope}
        updated = update_conversation_workbench_config_service(
            conversation_id=conversation_id,
            config=next_config,
            expected_version=expected_workbench_config_version,
            user_id=user_id,
        )
        return {
            **updated,
            "desired_scope": knowledge_scope,
            "effective_preview": None,
            "warnings": [],
        }
    effective_preview = None
    warnings: List[Dict[str, Any]] = []
    if knowledge_scope is not None and conversation.get("agent_id") is not None:
        resolved = _resolve_knowledge_scope_for_update(
            knowledge_scope=knowledge_scope,
            agent_id=int(conversation["agent_id"]),
            tenant_id=tenant_id,
            user_id=user_id,
            version_no=None,
            is_debug=False,
        )
        unavailable = [
            warning
            for warning in resolved.warnings
            if warning.get("code") == "KNOWLEDGE_SCOPE_ITEM_UNAVAILABLE"
        ]
        if unavailable:
            sources = ", ".join(
                sorted({str(warning.get("source")) for warning in unavailable})
            )
            raise ValidationError(
                f"Some selected knowledge bases are unavailable or inaccessible: {sources}."
            )
        warnings = resolved.warnings
        effective_preview = {
            "local": {
                "disabled": resolved.local_disabled,
                "knowledge_ids": resolved.local_knowledge_ids,
                "display_names": resolved.local_display_names,
            },
            "aidp": {
                "disabled": resolved.aidp_disabled,
                "kds_ids": resolved.aidp_kds_ids,
                "display_names": resolved.aidp_display_names,
                **(
                    {"metadata_filter": resolved.aidp_metadata_filter}
                    if resolved.aidp_metadata_filter.get("enabled")
                    else {}
                ),
            },
        }
    elif knowledge_scope is not None:
        warnings.append({
            "code": "KNOWLEDGE_SCOPE_AGENT_UNASSIGNED",
            "count": 1,
        })

    success = update_conversation_knowledge_scope(
        conversation_id=conversation_id,
        knowledge_scope=knowledge_scope,
        user_id=user_id,
    )
    if not success:
        raise ConversationNotFoundError(
            f"Conversation {conversation_id} does not exist or is not accessible"
        )
    return {
        "desired_scope": knowledge_scope,
        "effective_preview": effective_preview,
        "warnings": warnings,
    }


def rename_conversation_service(conversation_id: int, name: str, user_id: str,
                                *, only_if_default_title: bool = False) -> bool:
    """
    Rename a conversation

    Args:
        conversation_id: Conversation ID
        name: New conversation title
        user_id: User ID

    Returns:
        bool: Whether the rename was successful
    """
    try:
        if only_if_default_title:
            initial = get_conversation(conversation_id, user_id=user_id)
            if initial is None:
                raise ConversationNotFoundError("Conversation does not exist or has been deleted")
            if initial["conversation_title"] not in {DEFAULT_EN_TITLE, DEFAULT_ZH_TITLE}:
                return False
            snapshot = {"conversation_title": initial["conversation_title"],
                        "title_version": initial["title_version"]}
            return rename_conversation(conversation_id, name, user_id, expected_snapshot=snapshot)
        success = rename_conversation(conversation_id, name, user_id)
        if not success:
            raise Exception(f"Conversation {conversation_id} does not exist or has been deleted")
        return True
    except Exception as e:
        logging.error(f"Failed to rename conversation: {str(e)}")
        raise Exception(str(e))


async def delete_conversation_service(conversation_id: int, user_id: str, tenant_id: str) -> bool:
    """
    Delete specified conversation

    Args:
        conversation_id: Conversation ID to delete
        user_id: User ID

    Returns:
        bool: Whether the deletion was successful
    """
    try:
        from management.services.automation.service import agent_automation_facade
        await agent_automation_facade.on_conversation_deleted(conversation_id, user_id, tenant_id)
    except Exception as automation_error:
        logging.warning(
            "Failed to cleanup automation task for conversation %s: %s",
            conversation_id,
            automation_error,
        )

    success = delete_conversation(conversation_id, user_id)
    if not success:
        # The repository applies a created_by ownership filter: no row
        # means not owned or already deleted. Raise the typed domain
        # exception so the shared northbound registry maps it to 404
        # instead of collapsing into a generic 500.
        raise ConversationNotFoundError(f"Conversation {conversation_id} does not exist or has been deleted")

    return True


async def delete_conversations_batch_service(conversation_ids: List[int], user_id: str, tenant_id: str) -> Dict[str, Any]:
    """
    Batch-delete conversations owned by the user.

    Cancels automation runs and soft-deletes automation tasks bound to each
    conversation before removing the conversations. Cleanup is best-effort:
    per-conversation failures are logged but do not block deletion.

    Args:
        conversation_ids: Conversation IDs to delete
        user_id: User ID (ownership filter)

    Returns:
        Dict with deleted_count and failed_ids (ids the user does not own or
        that were already deleted)
    """
    try:
        try:
            from management.services.automation.service import agent_automation_facade
            async def cleanup(conversation_id):
                try:
                    await agent_automation_facade.on_conversation_deleted(conversation_id, user_id, tenant_id)
                except Exception as automation_error:
                    logging.warning(
                        "Failed to cleanup automation task for conversation %s: %s",
                        conversation_id,
                        automation_error,
                    )

            batch_size = 8
            for start in range(0, len(conversation_ids), batch_size):
                await asyncio.gather(*(cleanup(cid) for cid in conversation_ids[start:start + batch_size]))
        except Exception as automation_error:
            logging.warning(
                "Failed to setup automation cleanup for batch delete: %s",
                automation_error,
            )

        deleted_ids = delete_conversations_batch(conversation_ids, user_id)
        deleted_set = set(deleted_ids)
        failed_ids = [cid for cid in conversation_ids if cid not in deleted_set]

        return {"deleted_count": len(deleted_ids), "failed_ids": failed_ids}
    except Exception as e:
        logging.exception("Failed to batch delete conversations")
        raise RuntimeError(str(e))


def _build_streaming_message(message_records: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """
    Build streaming state from the latest assistant message with status='streaming'.
    This is used by the frontend to recover streaming state when the user returns to
    a conversation tab after switching away.

    Args:
        message_records: Raw message records from get_conversation_history

    Returns:
        Optional[Dict]: Contains streaming message info for recovery, or None if no streaming message
    """
    for msg in reversed(message_records):
        if msg.get('status') == 'streaming' and msg.get('role') == MESSAGE_ROLE["ASSISTANT"]:
            raw_units = msg.get('units') or []
            units, _ = normalize_nexent_history([
                {**u, "type": u.get("unit_type"), "content": u.get("unit_content", "")}
                for u in raw_units
            ], "streaming")
            units = [{**u, "unit_type": u["type"], "unit_content": u["content"]} for u in units]
            last_unit = units[-1] if units else None
            return {
                'message_id': msg['message_id'],
                'message_index': msg['message_index'],
                'status': msg['status'],
                'message_content': msg.get('message_content', ''),
                'last_unit': last_unit,
                'units': units,
            }
    return None


def get_conversation_history_service(
    conversation_id: int,
    user_id: str,
    *,
    turn_limit: int | None = None,
    before_turn: int | None = None,
    after_turn: int | None = None,
    assistant_message_id: int | None = None,
    around_message_id: int | None = None,
) -> List[Dict[str, Any]]:
    """
    Get complete history of specified conversation

    Args:
        conversation_id: Conversation ID
        user_id: User ID

    Returns:
        Dict containing conversation history data
    """
    try:
        # Get original conversation history data
        scope = {}
        if turn_limit is not None:
            scope.update(turn_limit=turn_limit, before_turn=before_turn)
        if after_turn is not None:
            scope["after_turn"] = after_turn
        if assistant_message_id is not None:
            scope["assistant_message_id"] = assistant_message_id
        if around_message_id is not None:
            scope["around_message_id"] = around_message_id
        history_data = get_conversation_history(conversation_id, user_id, **scope)

        if not history_data:
            logging.debug(
                f"No history data found for conversation_id: {conversation_id}")
            return []

        # Collect search content, grouped by unit_id
        search_by_unit_id = {}
        # Collect data for message-level search field
        search_by_message = {}
        for record in history_data['search_records']:
            unit_id = record['unit_id']
            message_id = record['message_id']

            # Process published_date, ensure it's a datetime object
            published_date = None
            if record['published_date'] is not None:
                if isinstance(record['published_date'], datetime):
                    published_date = record['published_date'].strftime(
                        "%Y-%m-%d")
                elif isinstance(record['published_date'], str):
                    published_date = record['published_date']

            # Build search content
            search_item = {"title": record["source_title"], "text": record["source_content"],
                           "source_type": record["source_type"], "url": record["source_location"],
                           "filename": record["source_title"] if record["source_type"] == "file" else None,
                           "published_date": published_date, "score": record["score_overall"],
                           "cite_index": record["cite_index"], "search_type": record["search_type"],
                           "tool_sign": record["tool_sign"], "score_details": {}}

            search_item["score_details"].update(record.get("aidp_source_reference") or {})
            search_item.update(validate_knowledge_source_reference(record.get("knowledge_reference")) or {})
            if record.get("aidp_metadata") is not None:
                search_item["score_details"]["metadata"] = record["aidp_metadata"]

            if record["score_accuracy"] is not None:
                search_item["score_details"]["accuracy"] = record["score_accuracy"]
            if record["score_semantic"] is not None:
                search_item["score_details"]["semantic"] = record["score_semantic"]
            if record.get("retrieval_highlight_terms"):
                search_item["score_details"]["retrieval_highlight_terms"] = record[
                    "retrieval_highlight_terms"
                ]

            # Group by unit_id (for frontend matching by unit_id)
            if unit_id is not None:
                if unit_id not in search_by_unit_id:
                    search_by_unit_id[unit_id] = []
                search_by_unit_id[unit_id].append(search_item)

            # Group by message_id (for message-level search field)
            if message_id not in search_by_message:
                search_by_message[message_id] = []
            search_by_message[message_id].append(search_item)

        # Collect image content - grouped by message_id, with URL deduplication
        image_by_message = {}
        for record in history_data['image_records']:
            message_id = record['message_id']
            if message_id not in image_by_message:
                image_by_message[message_id] = []
            # Only add if not already present (by URL)
            if record['image_url'] not in image_by_message[message_id]:
                image_by_message[message_id].append(record['image_url'])

        # Sort by message index and build final message list, including images and search content
        messages = []

        for msg in history_data['message_records']:
            message_id = msg['message_id']
            role = msg['role']
            message_content = msg['message_content']
            # Initialize for all message types
            message_units = msg['units'] or []

            if role == MESSAGE_ROLE["USER"]:
                # User message: directly use message_content as message field value
                message_item = {
                    'role': role,
                    'message': message_content,
                    'message_id': message_id,
                    'create_time': msg.get('create_time'),
                    'opinion_flag': None
                }
                for unit in message_units:
                    if unit.get('unit_type') == 'clarification_response':
                        try:
                            response = json.loads(unit['unit_content'])
                            if isinstance(response, dict):
                                message_item['clarification_response'] = response
                        except (ValueError, TypeError):
                            logger.warning("Skipping invalid clarification response message_id=%s", message_id)
                    elif unit.get('unit_type') == MESSAGE_EDIT_ORIGIN_UNIT_TYPE:
                        try:
                            origin = json.loads(unit.get('unit_content'))
                        except (ValueError, TypeError):
                            continue
                        if type(origin) is int and origin > 0:
                            message_item['edited_from_message_id'] = origin
                    elif unit.get('unit_type') == MESSAGE_ANNOTATIONS_UNIT_TYPE:
                        annotations = parse_message_annotation_unit(unit.get('unit_content'))
                        if annotations is not None:
                            message_item['annotations'] = [
                                item.model_dump(mode="json") for item in annotations
                            ]

                # Add minio_files field (if any)
                if 'minio_files' in msg and msg['minio_files']:
                    message_item['minio_files'] = msg['minio_files']
            else:
                # Assistant message: message is an array, need to process search_content_placeholder
                config = history_data.get("workbench_config")
                if (history_data.get("agent_system_key") == "nl2skill_main"
                        or isinstance(config, dict) and config.get("mode") == "skill_create"):
                    from management.services.conversation.skill_history import project_skill_history_units

                    message_units = project_skill_history_units(message_units)
                message_content, message_units, invalid_runtime_answer = project_runtime_history(
                    message_content, message_units
                )
                processed_units = []
                turn_metrics = None
                for unit in message_units:
                    unit_id = unit.get('unit_id')
                    unit_type = unit.get('unit_type')
                    if unit_type == 'history_summary_pending':
                        continue
                    unit_content = unit.get('unit_content')

                    if unit_type == "turn_metrics_pending":
                        continue
                    if unit_type == "turn_metrics":
                        try:
                            turn_metrics = json.loads(unit_content)
                        except (TypeError, ValueError):
                            logger.warning("Invalid turn metrics unit_id=%s", unit_id)
                        continue

                    if unit_type == 'history_summary':
                        try:
                            summary_payload = json.loads(unit_content)
                            covered_message_id = int(
                                summary_payload['covered_through_message_id'])
                        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
                            logger.warning(
                                "Skipping invalid history summary unit_id=%s",
                                unit_id,
                            )
                            continue
                        if summary_payload.get("trigger") in {"deferred_completed_turn", "provider_overflow_recovery"}:
                            # The adopting reply owns the visible history_summary_display unit.
                            continue
                        if covered_message_id != int(message_id):
                            logger.warning(
                                "Skipping misplaced history summary unit_id=%s "
                                "message_id=%s coverage=%s",
                                unit_id,
                                message_id,
                                covered_message_id,
                            )
                            continue

                    if unit_type == 'search_content_placeholder' and unit_id:
                        placeholder_content = {
                            "placeholder": True,
                            "unit_id": unit_id
                        }
                        processed_units.append({
                            'type': 'search_content_placeholder',
                            'content': json.dumps(placeholder_content, ensure_ascii=False),
                            'unit_index': unit.get('unit_index'),
                            'unit_status': unit.get('unit_status'),
                            'tool_call_id': unit.get('tool_call_id'),
                            'invocation_id': unit.get('invocation_id'),
                        })
                    else:
                        processed_unit = {
                            'type': unit_type,
                            'content': unit_content,
                            'unit_index': unit.get('unit_index'),
                            'unit_status': unit.get('unit_status'),
                            'tool_call_id': unit.get('tool_call_id'),
                            'invocation_id': unit.get('invocation_id'),
                        }
                        if unit_type in ('tool', 'tool-call') and isinstance(unit_content, str):
                            try:
                                tool_data = json.loads(unit_content)
                            except (json.JSONDecodeError, TypeError):
                                tool_data = None
                            if (isinstance(tool_data, dict) and 'content' in tool_data
                                    and not is_runtime_event(tool_data)):
                                processed_unit['content'] = tool_data.get('content', '')
                                processed_unit['tool_name'] = tool_data.get('tool_name')
                                processed_unit['tool_arguments'] = tool_data.get('tool_arguments')
                                if 'role' in tool_data:
                                    processed_unit['role'] = tool_data['role']
                        processed_units.append(processed_unit)

                # Add final_answer type message unit only if not already present
                has_final_answer = any(u.get('type') == 'final_answer' for u in processed_units)
                if not has_final_answer:
                    processed_units.append({
                        'type': 'final_answer',
                        'content': message_content
                    })

                processed_units, public_status = normalize_nexent_history(processed_units, msg.get("status"))
                if public_status == "failed":
                    invalid_runtime_answer = True

                message_item = {
                    'role': role,
                    'message': processed_units,
                    'message_id': message_id,
                    'create_time': msg.get('create_time'),
                    'opinion_flag': msg['opinion_flag']
                }

                if isinstance(turn_metrics, dict):
                    message_item["turn_metrics"] = turn_metrics

                # Add minio_files field (if any, e.g., skill-generated attachments)
                if 'minio_files' in msg and msg['minio_files']:
                    message_item['minio_files'] = msg['minio_files']

            message_item["status"] = msg.get("status", "completed")
            if role != MESSAGE_ROLE["USER"] and invalid_runtime_answer:
                message_item["status"] = "failed"

            # Keep the logical message position so clients can distinguish a
            # regenerated branch from a separate turn with identical text.
            if msg.get('message_index') is not None:
                message_item['message_index'] = msg['message_index']

            # Add image content (if any)
            if message_id in image_by_message:
                message_item['picture'] = image_by_message[message_id]

            # Add search content (for frontend right panel display)
            if message_id in search_by_message:
                message_item['search'] = search_by_message[message_id]

            # Add searchByUnitId for precise matching in frontend
            message_unit_search = {}
            for unit_id, search_results in search_by_unit_id.items():
                # Only include unit_id belonging to the current message
                for unit in message_units:
                    if unit.get('unit_id') == unit_id:
                        message_unit_search[str(unit_id)] = search_results
                        break

            if message_unit_search:
                message_item['searchByUnitId'] = message_unit_search

            messages.append(message_item)

        # Build final result
        formatted_history = {
            # Convert to string
            'conversation_id': str(history_data['conversation_id']),
            'conversation_title': history_data.get('conversation_title'),
            'agent_id': history_data.get('agent_id'),
            'target': history_data.get('target'),
            'agent_system_key': history_data.get('agent_system_key'),
            'chat_mode': history_data.get('chat_mode') or 'execution',
            'knowledge_scope': history_data.get('knowledge_scope'),
            'runtime_metadata': history_data.get('runtime_metadata') or {},
            'runtime_metadata_version': int(history_data.get('runtime_metadata_version') or 0),
            'workbench_config': history_data.get('workbench_config'),
            'workbench_config_version': int(history_data.get('workbench_config_version') or 0),
            'create_time': history_data['create_time'],
            'message': messages
        }

        if history_data.get("first_turn_pending"):
            formatted_history["first_turn_pending"] = True

        # Add streaming_message if there's an in-progress assistant message
        streaming_message = _build_streaming_message(history_data['message_records'])
        if streaming_message:
            formatted_history['streaming_message'] = streaming_message
        if around_message_id is not None or (turn_limit is not None and after_turn is None):
            next_turn = history_data.get("next_before_turn")
            formatted_history["next_cursor"] = (
                encode_history_cursor(conversation_id, next_turn) if next_turn is not None else None
            )
        if around_message_id is not None or after_turn is not None:
            next_turn = history_data.get("next_after_turn")
            formatted_history["newer_cursor"] = (
                encode_history_cursor(conversation_id, next_turn) if next_turn is not None else None
            )

        return [formatted_history]

    except Exception as e:
        logging.error(f"Failed to get conversation history: {str(e)}")
        raise Exception(str(e))


def get_sources_service(conversation_id: Optional[int], message_id: Optional[int], source_type: str = "all", user_id: str = "") -> Dict[str, Any]:
    """
    Get message source information (images and search results)

    Args:
        conversation_id: Optional conversation ID
        message_id: Optional message ID
        source_type: Source type, default is "all", options are "image", "search", or "all"
        user_id: User ID

    Returns:
        Dict containing source information
    """
    try:
        if not conversation_id and not message_id:
            return {
                "code": 400,
                "message": "Must provide conversation_id or message_id parameter",
                "data": None
            }

        # If conversation ID is provided
        if conversation_id:
            conversation = get_conversation(conversation_id, user_id)
            if not conversation:
                return {
                    "code": 404,
                    "message": f"Conversation {conversation_id} does not exist",
                    "data": None
                }

        result = {"searches": [], "images": []}

        # Get image sources
        if source_type in ["image", "all"]:
            images = []
            if message_id:
                image_records = get_source_images_by_message(
                    message_id, user_id)
            elif conversation_id:
                image_records = get_source_images_by_conversation(
                    conversation_id, user_id)

            for image in image_records:
                images.append(image["image_url"])

            result["images"] = images

        # Get search sources
        if source_type in ["search", "all"]:
            searches = []
            search_records = []
            if message_id:
                search_records = get_source_searches_by_message(
                    message_id, user_id)
            elif conversation_id:
                search_records = get_source_searches_by_conversation(
                    conversation_id, user_id)

            for record in search_records:
                search_item = {
                    "title": record["source_title"],
                    "text": record["source_content"],
                    "source_type": record["source_type"],
                    "url": record["source_location"],
                    "filename": record["source_title"] if record["source_type"] == "file" else None,
                    "published_date": record["published_date"].strftime("%Y-%m-%d") if record[
                        "published_date"] else None,
                    "score": record["score_overall"],
                    "cite_index": record.get("cite_index"),
                    "search_type": record.get("search_type"),
                    "tool_sign": record.get("tool_sign"),
                }

                search_item["score_details"] = {}
                search_item["score_details"].update(record.get("aidp_source_reference") or {})
                search_item.update(validate_knowledge_source_reference(record.get("knowledge_reference")) or {})
                if record.get("aidp_metadata") is not None:
                    search_item["score_details"]["metadata"] = record["aidp_metadata"]
                if record["score_accuracy"] is not None:
                    search_item["score_details"]["accuracy"] = record["score_accuracy"]
                if record["score_semantic"] is not None:
                    search_item["score_details"]["semantic"] = record["score_semantic"]
                if record.get("retrieval_highlight_terms"):
                    search_item["score_details"]["retrieval_highlight_terms"] = record[
                        "retrieval_highlight_terms"
                    ]

                if conversation_id and not message_id:
                    search_item["message_id"] = record["message_id"]

                searches.append(search_item)

            result["searches"] = searches

        return {
            "code": 0,
            "message": "success",
            "data": result
        }

    except Exception as e:
        logging.error(f"Failed to get message sources: {str(e)}")
        return {
            "code": 500,
            "message": str(e),
            "data": None
        }


@monitoring_manager.monitor_endpoint("conversation.generate_title", include_params=False)
async def generate_conversation_title_service(conversation_id: int, question: str, user_id: str, tenant_id: str,
                                              language: str = LANGUAGE["ZH"],
                                              model_id: Optional[int] = None) -> str:
    """
    Generate conversation title from user question

    This function is called immediately after user sends a message,
    generating title from the question instead of waiting for full conversation.

    Args:
        conversation_id: Conversation ID
        question: User's question content
        user_id: User ID
        tenant_id: Tenant ID
        language: Language code ('zh' for Chinese, 'en' for English)
        model_id: Optional tenant-scoped LLM model ID

    Returns:
        str: Generated title
    """
    monitoring_manager.set_span_attributes(**monitoring_manager.build_openinference_attributes(
        span_kind="CHAIN",
        input_value=question,
        session_id=conversation_id,
        attributes={"langfuse.trace.name": "生成会话标题", "tenant.id": tenant_id},
    ))
    try:
        initial = get_conversation(conversation_id, user_id=user_id, tenant_id=tenant_id)
        if initial is None:
            raise ConversationNotFoundError("Conversation does not exist or has been deleted")
        snapshot = {"conversation_title": initial["conversation_title"],
                    "title_version": initial["title_version"]}
        title = await call_llm_for_title(question, tenant_id, language, model_id, user_id=user_id)

        # A manual rename during the model call wins. No database lock is held
        # while waiting for the external model, and the response returns the
        # effective stored title rather than the rejected generated candidate.
        if not update_conversation_title(conversation_id, title, user_id, expected_snapshot=snapshot):
            current = get_conversation(conversation_id, user_id=user_id, tenant_id=tenant_id)
            if current is None:
                raise ConversationNotFoundError("Conversation does not exist or has been deleted")
            title = current["conversation_title"]
        monitoring_manager.set_openinference_output(title)

        return title

    except (ValidationError, ConversationNotFoundError):
        raise
    except Exception as e:
        logging.error(f"Failed to generate conversation title: {str(e)}")
        raise Exception(str(e))


def update_message_opinion_service(message_id: int, opinion: Optional[str]) -> bool:
    """
    Update message like/dislike status

    Args:
        message_id: Message ID
        opinion: Opinion value ('Y' or 'N' or None)

    Returns:
        bool: Whether the update was successful
    """
    success = update_message_opinion(message_id, opinion)
    if not success:
        raise ConversationNotFoundError("Message does not exist or has been deleted")
    return True


async def get_message_id_by_index_impl(conversation_id: int, message_index: int) -> Optional[int]:
    message_id = get_message_id_by_index(conversation_id, message_index)
    if message_id is None:
        raise ConversationNotFoundError("Message not found.")
    return message_id


def save_skill_files_to_conversation(
    conversation_id: int,
    skill_file_uploads: List[Dict[str, Any]],
    user_id: str,
) -> bool:
    """
    Append skill file upload records to the latest assistant message in a conversation.

    This persists generated documents (e.g., DOCX, XLSX created by skills) to the
    conversation history so they appear in subsequent GET /conversation/{id} calls.

    Args:
        conversation_id: Target conversation ID
        skill_file_uploads: List of upload metadata dicts (e.g., from upload_fileobj)
        user_id: User ID for ownership validation

    Returns:
        bool: True if files were saved, False if no assistant message was found
    """
    if not skill_file_uploads:
        return False

    try:
        message_id = get_latest_assistant_message_id(conversation_id, user_id)
        if message_id is None:
            logging.warning(
                "[skill-file] no assistant message found for conversation=%s, "
                "cannot persist skill file uploads",
                conversation_id,
            )
            return False

        success = update_message_minio_files(message_id, skill_file_uploads)
        if success:
            logging.info(
                "[skill-file] persisted %d file(s) to message_id=%s conversation=%s",
                len(skill_file_uploads),
                message_id,
                conversation_id,
            )
        return success
    except Exception:
        logging.exception(
            "[skill-file] failed to persist skill file uploads for conversation=%s",
            conversation_id,
        )
        return False


def list_conversation_questions(conversation_id, user_id, limit, before):
    return conversation_repository.list_conversation_questions(conversation_id, user_id, limit, before)


def get_conversation_question_preview(conversation_id, user_id, message_id):
    return conversation_repository.get_conversation_question_preview(conversation_id, user_id, message_id)


def conversation_history_page(user_id, today_start_ms, week_start_ms, limit, offset, conversation_type, cursor):
    """Keep absent filters out of the legacy offset query and preserve the keyset cursor."""
    return get_conversation_list_page(
        user_id=user_id,
        today_start_ms=today_start_ms,
        week_start_ms=week_start_ms,
        limit=limit,
        offset=offset,
        **({"conversation_type": conversation_type} if conversation_type is not None else {}),
        **({"cursor": cursor} if cursor is not None else {}),
    )
