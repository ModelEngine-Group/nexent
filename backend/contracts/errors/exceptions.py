# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Custom exception classes for the application.

This module provides two types of exceptions:

1. New Framework (with ErrorCode):
   from .error_code import ErrorCode
   from .exceptions import AppException

   raise AppException(ErrorCode.COMMON_VALIDATION_ERROR, "Validation failed")
   raise AppException(ErrorCode.MCP_CONNECTION_FAILED, "Connection timeout", details={"host": "localhost"})

2. Legacy Framework (simple exceptions):
   from .exceptions import ValidationError, NotFoundException, MCPConnectionError

   raise ValidationError("Tenant name cannot be empty")
   raise NotFoundException("Tenant 123 not found")
   raise MCPConnectionError("MCP connection failed")

The exception handler automatically maps legacy exception class names to ErrorCode.
"""

from typing import Dict, List, Optional

from contracts.errors.codes import (
    ERROR_CODE_HTTP_STATUS,
    ErrorCode,
    RuntimeMetadataValidationCode,
)
from contracts.errors.messages import ErrorMessage


class RunModelControlsError(ValueError):
    """A safe preflight failure for request-scoped model controls."""

    def __init__(self, code: str, *, agent_id: int | None = None,
                 agent_name: str | None = None, version_no: int | None = None):
        self.code = code
        self.details = None if agent_id is None else {
            "agent_id": agent_id, "agent_name": agent_name or str(agent_id), "version_no": version_no,
        }
        super().__init__(code)

    def to_detail(self) -> dict:
        """Serialize only safe Agent context, preserving legacy code-only errors."""
        return {"code": self.code, **({"details": self.details} if self.details is not None else {})}

    @property
    def status_code(self) -> int:
        return {
            "analysis_model_not_available": 404,
            "model_not_available": 404,
            "model_unavailable": 409,
            "model_type_invalid": 400,
        }.get(self.code, 422)


# ==================== New Framework: AppException with ErrorCode ====================


class AppException(Exception):
    """
    Base application exception with ErrorCode.

    Usage:
        raise AppException(ErrorCode.COMMON_VALIDATION_ERROR, "Validation failed")
        raise AppException(ErrorCode.MCP_CONNECTION_FAILED, "Timeout", details={"host": "x"})
    """

    def __init__(
        self, error_code: ErrorCode, message: str = None, details: dict = None
    ):
        self.error_code = error_code
        self.message = message or ErrorMessage.get_message(error_code)
        self.details = details or {}
        super().__init__(self.message)

    def to_dict(self) -> dict:
        return {
            "code": str(
                self.error_code.value
            ),  # Keep as string to preserve leading zeros
            "message": self.message,
            "details": self.details if self.details else None,
        }

    @property
    def http_status(self) -> int:
        return ERROR_CODE_HTTP_STATUS.get(self.error_code, 500)


def raise_error(error_code: ErrorCode, message: str = None, details: dict = None):
    """Raise an AppException with the given error code."""
    raise AppException(error_code, message, details)


# ==================== Legacy Framework: Simple Exception Classes ====================
# These are simple exceptions that work with the old calling pattern.
# The exception handler automatically maps class names to ErrorCode.
#
# Usage (unchanged from before):
#     raise ValidationError("Invalid input")
#     raise NotFoundException("Resource not found")
#     raise MCPConnectionError("Connection failed")
#
# These do NOT require ErrorCode - they are simple Exception subclasses.
# Exception handler will infer ErrorCode from class name.


class AgentRunException(Exception):
    """Exception raised when agent run fails."""

    pass


class RuntimeServiceUnavailableError(Exception):
    """Raised when northbound cannot connect to the runtime service."""

    pass


class NorthboundStopInProgressError(Exception):
    """The targeted run still occupies its conversation after the Northbound wait."""


class RuntimeServiceTimeoutError(Exception):
    """Raised when a request to the runtime service times out."""

    pass


class AgentBackgroundError(Exception):
    """A scoped background admission or completion cannot proceed."""

    def __init__(self, code: str, status_code: int = 409):
        super().__init__(code)
        self.code = code
        self.status_code = status_code


class RuntimeUpstreamError(Exception):
    """Preserve an explicit error response returned by the runtime service."""

    def __init__(self, status_code: int, content: bytes, headers: dict[str, str]):
        super().__init__(f"Runtime service returned HTTP {status_code}")
        self.status_code = status_code
        self.content = content
        self.headers = headers


class LimitExceededError(Exception):
    """Raised when an outer platform calling too frequently"""

    pass


class UnauthorizedError(Exception):
    """Raised when a user from outer platform is unauthorized."""

    pass


class TokenExpiredError(UnauthorizedError):
    """Raised when the caller's session/JWT/access token is missing, invalid, or expired."""

    pass


class RoleAssignmentConflict(ValueError):
    """An otherwise valid role change violates a membership invariant."""


class ForbiddenError(Exception):
    """Raised when an authenticated user lacks permission."""

    pass


class SignatureValidationError(Exception):
    """Raised when X-Signature header is missing or does not match the expected HMAC value."""

    pass


class MemoryPreparationException(Exception):
    """Raised when memory preprocessing or retrieval fails prior to agent run."""

    pass


class MCPConnectionError(Exception):
    """Raised when MCP connection fails."""

    pass


class MCPNameIllegal(Exception):
    """Raised when MCP name is illegal."""

    pass


class McpNotFoundError(Exception):
    """Raised when MCP resource is not found."""

    pass


class McpValidationError(Exception):
    """Raised when MCP payload or runtime data is invalid."""

    pass


class McpNameConflictError(Exception):
    """Raised when MCP name conflicts with an existing enabled service."""

    pass


class McpPortConflictError(Exception):
    """Raised when an MCP container port conflicts with an existing service or runtime port."""

    pass


class NoInviteCodeException(Exception):
    """Raised when invite code is not found."""

    pass


class IncorrectInviteCodeException(Exception):
    """Raised when invite code is incorrect."""

    pass


class OfficeConversionException(Exception):
    """Raised when Office-to-PDF conversion via data-process service fails."""

    pass


class UnsupportedFileTypeException(Exception):
    """Raised when a file type is not supported for the requested operation."""

    pass


class FileTooLargeException(Exception):
    """Raised when a file exceeds the maximum allowed size for the requested operation."""

    pass


class UserRegistrationException(Exception):
    """Raised when user registration fails."""

    pass


class TimeoutException(Exception):
    """Raised when timeout occurs."""

    pass


class ValidationError(Exception):
    """Raised when validation fails."""

    pass


class RuntimeMetadataValidationError(ValueError):
    """Describe a runtime metadata validation failure without retaining values."""

    def __init__(self, code: RuntimeMetadataValidationCode, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


class RuntimeMetadataVersionConflict(ValueError):
    """Raised when a runtime metadata optimistic-lock check fails."""

    def __init__(self, current_version: int):
        self.current_version = current_version
        super().__init__("Runtime metadata version conflict")


class WorkbenchError(ValidationError, ValueError):
    """Safe Workbench boundary error without resource contents or credentials."""

    def __init__(self, code: str, status_code: int = 422):
        self.code = code
        self.status_code = status_code
        super().__init__(code)


class FirstTurnPendingError(AppException):
    """Conversation configuration is owned by an unconfirmed first turn."""

    def __init__(self):
        super().__init__(ErrorCode.CHAT_FIRST_TURN_PENDING)


class WorkbenchConfigVersionConflict(ValueError):
    """Raised when a Workbench optimistic-lock check fails."""

    def __init__(self, current_version: int, current_config: Optional[dict] = None):
        self.current_version = current_version
        self.current_config = current_config
        super().__init__("Workbench configuration version conflict")


class TenantResourceLimitError(ValidationError, ValueError):
    """Raised when a platform or tenant hard resource limit is reached."""

    code = ErrorCode.TENANT_RESOURCE_EXCEEDED.value

    def __init__(
        self,
        message: str,
        *,
        resource: str | None = None,
        scope: str | None = None,
        limit: int | None = None,
        current_count: int | None = None,
    ):
        self.resource = resource
        self.scope = scope
        self.limit = limit
        self.current_count = current_count
        self.details = self.to_detail()
        super().__init__(message)

    def to_detail(self) -> dict:
        """Return structured quota details for the standard API error contract."""
        return {
            key: value
            for key, value in {
                "resource": self.resource,
                "scope": self.scope,
                "limit": self.limit,
                "current_count": self.current_count,
            }.items()
            if value is not None
        }


def tenant_resource_limit_error_payload(error: TenantResourceLimitError) -> dict:
    """Build the standard API error payload for a tenant resource limit."""
    return {
        "code": ErrorCode.TENANT_RESOURCE_EXCEEDED.value,
        "message": str(error),
        "details": error.to_detail(),
    }


class NotFoundException(Exception):
    """Raised when not found exception occurs."""

    pass


class AgentRelationConflict(ValueError):
    """A collaboration binding changed or is still referenced."""

    def __init__(self, code: str, references: list[dict] | None = None):
        super().__init__(code)
        self.code = code
        self.references = references or []


class AgentRelationValidationError(ValueError):
    """Raised when submitted Agent relationships violate the graph contract."""

    pass


class AgentNotFoundError(NotFoundException, ValueError):
    """Raised when an Agent is absent from the caller's visible query scope."""

    pass


class MEConnectionException(Exception):
    """Raised when ME connection fails."""

    pass


class VoiceServiceException(Exception):
    """Raised when voice service fails."""

    pass


class VoiceConfigException(Exception):
    """Raised when voice configuration is invalid or missing."""

    pass


class STTConnectionException(Exception):
    """Raised when STT service connection fails."""

    pass


class TTSConnectionException(Exception):
    """Raised when TTS service connection fails."""

    pass


class ToolExecutionException(Exception):
    """Raised when mcp tool execution failed."""

    pass


class MCPContainerError(Exception):
    """Raised when MCP container operation fails."""

    pass


class DuplicateError(Exception):
    """Raised when a duplicate resource already exists."""

    pass


class DataMateConnectionError(Exception):
    """Raised when DataMate connection fails or URL is not configured."""

    pass


class SkillDuplicateError(Exception):
    """Raised when importing an agent with skills that have duplicate names in target tenant."""

    def __init__(
        self,
        duplicate_names: List[str],
        skill_conflicts: Optional[List[Dict[str, str]]] = None,
    ):
        self.duplicate_names = duplicate_names
        self.skill_conflicts = skill_conflicts or []
        super().__init__(f"Duplicate skills: {', '.join(duplicate_names)}")


class SkillException(Exception):
    """Raised when skill operations fail."""

    pass


class WorkbenchAgentError(Exception):
    """Stable domain error raised by the system Agent provider."""

    def __init__(
        self,
        code: str,
        *,
        retryable: bool = False,
        message: Optional[str] = None,
    ):
        super().__init__(message or code)
        self.code = code
        self.message_key = code
        self.retryable = retryable
        self.resource_type = "agent"


class QuotaExceededError(Exception):
    """Raised when tenant storage hard limit is exceeded during file upload."""

    def __init__(
        self,
        message: str,
        usage_bytes: int = 0,
        hard_limit_bytes: int = 0,
        exceeded_by_bytes: int = 0,
    ):
        super().__init__(message)
        self.usage_bytes = usage_bytes
        self.hard_limit_bytes = hard_limit_bytes
        self.exceeded_by_bytes = exceeded_by_bytes


class PlatformQuotaConflictError(Exception):
    """Raised when a platform or tenant quota update violates allocation rules."""

    def __init__(self, message: str, error: str, details: dict):
        super().__init__(message)
        self.error = error
        self.details = details


class TagManagementConflictError(Exception):
    """Raised when tag management would violate an active binding or capacity rule."""

    def __init__(self, message: str, details: dict | None = None):
        super().__init__(message)
        self.details = details or {}


class TagManagementNotFoundError(NotFoundException):
    """Raised for absent or cross-tenant tag-management identifiers."""

    pass


class OAuthProviderError(Exception):
    """Raised when OAuth provider configuration is invalid or provider returns an error."""

    pass


class OAuthLinkError(Exception):
    """Raised when linking or unlinking an OAuth account fails."""

    pass


class TaskNotFoundError(Exception):
    """Raised when A2A task is not found (per A2A spec Section 3.4.2)."""

    pass


class UnsupportedOperationError(Exception):
    """Raised when A2A operation is not supported (e.g., task already terminated)."""

    pass


# ==================== Legacy Aliases (same as above, for compatibility) ====================
# These are additional aliases that map to the same simple exception classes above.
# They provide backward compatibility for code that uses these names.

# Common aliases
ParameterInvalidError = ValidationError
ServiceUnavailableError = Exception  # Generic fallback
DatabaseError = Exception  # Generic fallback
TimeoutError = TimeoutException
UnknownError = Exception  # Generic fallback

# Domain specific aliases
UserNotFoundError = NotFoundException
UserAlreadyExistsError = DuplicateError
InvalidCredentialsError = UnauthorizedError

TenantNotFoundError = NotFoundException
TenantDisabledError = Exception  # Generic fallback

AgentDisabledError = Exception  # Generic fallback

ToolNotFoundError = NotFoundException

ConversationNotFoundError = NotFoundException

MemoryNotFoundError = NotFoundException
KnowledgeNotFoundError = NotFoundException

ModelNotFoundError = NotFoundException

# File aliases
FileNotFoundError = NotFoundException
FileUploadFailedError = Exception  # Generic fallback
FileTooLargeError = Exception  # Generic fallback

# External service aliases
DifyServiceException = Exception  # Generic fallback
ExternalAPIError = Exception  # Generic fallback

# OAuth aliases
OAuthProviderNotConfiguredError = OAuthProviderError
OAuthProviderDisabledError = OAuthProviderError
OAuthAccountNotFoundError = NotFoundException

# Signature aliases
# SignatureValidationError already defined above


class ModelProviderError(Exception):
    """A classified provider discovery failure with its upstream status."""

    def __init__(self, upstream_status: int, message: str):
        self.upstream_status = upstream_status
        self.message = message
        super().__init__(f"{upstream_status}: {message}")


class AgentRunAlreadyActiveError(RuntimeError):
    """Raised when a conversation already has an active agent run."""


class AgentRunConcurrencyExceededError(RuntimeError):
    """Raised when an agent has reached its admitted run limit."""


THREAD_POOL_CAPACITY_FULL = "THREAD_POOL_CAPACITY_FULL"
THREAD_POOL_QUEUE_TIMEOUT = "THREAD_POOL_QUEUE_TIMEOUT"
AGENT_QUEUE_TIMEOUT_MESSAGE = "Thread pool queue wait timed out."
AGENT_THREAD_POOL_CAPACITY_MESSAGE = "The thread pool is at capacity."
AGENT_THREAD_POOL_TERMINATION_MESSAGES = {
    THREAD_POOL_CAPACITY_FULL: (
        "The agent task was terminated because the thread pool was full. Please try again shortly."
    ),
    THREAD_POOL_QUEUE_TIMEOUT: (
        "The agent task was terminated because its thread pool queue wait timed out. Please try again shortly."
    ),
}
LEGACY_THREAD_POOL_ERROR_CODES = {
    "RUNTIME_CAPACITY_FULL": THREAD_POOL_CAPACITY_FULL,
    "RUNTIME_QUEUE_TIMEOUT": THREAD_POOL_QUEUE_TIMEOUT,
}


class RuntimeCapacityExceededError(RuntimeError):
    """Raised when Runtime agent worker and queue capacity is full."""

    retry_after_seconds = 1
    code = THREAD_POOL_CAPACITY_FULL

    def __init__(self, message: str = AGENT_THREAD_POOL_CAPACITY_MESSAGE):
        super().__init__(message)


class RuntimeCoordinationUnavailableError(RuntimeError):
    """The authoritative execution state could not be read or written."""


class RuntimeUserMessagePersistenceError(RuntimeError):
    """An admitted Runtime turn could not persist the user message."""


def __getattr__(name):
    if name in {"ModelOutletConflictError", "ModelOutletValidationError"}:
        from nexent.core.model_service.profiles import configuration_errors
        return getattr(configuration_errors, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class ModelOutletDatabaseError(RuntimeError):
    """Safe database diagnostic excluding SQL bound values."""

    def __init__(self):
        super().__init__("MODEL_OUTLET_DATABASE_ERROR")


class ManagementReadBusyError(RuntimeError):
    """A bounded Management read cannot be admitted or started in time."""

    def __init__(self, *, queue_timeout_seconds: float | None = None):
        self.code = "MANAGEMENT_READ_QUEUE_TIMEOUT" if queue_timeout_seconds is not None else "MANAGEMENT_READ_CAPACITY_FULL"
        self.retry_after_seconds = max(1, int((queue_timeout_seconds or 0) + 0.999))
        super().__init__("Management read capacity is temporarily unavailable")


class RuntimeQueueTimeoutError(RuntimeError):
    """Raised when an accepted Runtime agent request expires in the queue."""

    code = THREAD_POOL_QUEUE_TIMEOUT

    def __init__(self, timeout_seconds: float):
        self.timeout_seconds = timeout_seconds
        self.retry_after_seconds = max(1, int(timeout_seconds + 0.999))
        super().__init__(AGENT_QUEUE_TIMEOUT_MESSAGE)


class AgentToolImportError(ValueError):
    """An exported tool is incompatible with the destination catalog."""


class AgentAutomationError(Exception):
    """Base domain exception for agent automation."""

    error_code = "AUTOMATION_ERROR"

    def __init__(self, message: str, details: dict | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}


class AutomationCapabilityNotReadyError(AgentAutomationError):
    error_code = "AUTOMATION_CAPABILITY_NOT_READY"


class AutomationCapabilityUnavailableError(AgentAutomationError):
    error_code = "AUTOMATION_CAPABILITY_UNAVAILABLE"


class AutomationCapabilityBindingInvalidError(AgentAutomationError):
    error_code = "AUTOMATION_CAPABILITY_BINDING_INVALID"


class AutomationScheduleInvalidError(AgentAutomationError):
    error_code = "AUTOMATION_SCHEDULE_INVALID"


class AutomationNotFoundError(AgentAutomationError):
    error_code = "AUTOMATION_TASK_NOT_FOUND"


class AutomationConversationAlreadyBoundError(AgentAutomationError):
    error_code = "AUTOMATION_CONVERSATION_ALREADY_BOUND"


class AgentDraftEditError(Exception):
    """Stable authorization error shared by draft and resource writes."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class ResourceBindingError(Exception):
    """Stable resource validation error used by Tool and Skill writes."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class HistorySummaryPersistenceError(ValueError):
    """Raised when a history-summary candidate violates persistence rules."""


class StorageObjectConflictError(ValueError):
    """Raised when an object identity is already bound to different accounting data."""


class ReviewConflictError(Exception):
    """The submitted review state or revision is no longer current."""


class UnknownMCPArgumentOverrideError(ValueError):
    """Raised for an override outside a bound MCP tool argument declaration."""


class SnapshotCompilationError(Exception):
    """Keep safe compiler diagnostics separate from the original failure cause."""

    def __init__(self, stage: str, cause: Exception):
        self.stage = stage
        self.error_type = type(cause).__name__
        self.category = (
            "dependency_io" if isinstance(cause, OSError) else
            "unresolved" if isinstance(cause, LookupError) else
            "compiler" if isinstance(cause, TypeError) else "contract"
        )
        super().__init__(f"Snapshot compilation failed at {stage} ({self.category}, {self.error_type})")


class AccountConflictError(Exception):
    """An account email or stable identity conflicts with an existing record."""


class UsernameConflictError(AccountConflictError):
    """A login name belongs to another active account."""


class InvalidUsernameError(ValidationError):
    """A login name has an unsupported format."""


def sampling_configuration_error_payload(exception: Optional[BaseException]) -> Optional[dict]:
    """Expose only actionable sampling intent errors, never raw provider details."""
    seen = set()
    while exception is not None and id(exception) not in seen:
        seen.add(id(exception))
        if getattr(exception, "is_sampling_configuration_error", False):
            return {"type": "error", "code": "MODEL_SAMPLING_CONFIG_INVALID",
                    "content": "The model provider rejected temperature or Top P. Restore defaults or change these settings."}
        exception = exception.__cause__ or exception.__context__
    return None
