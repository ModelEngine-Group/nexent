# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from typing import Any, Dict, List, Optional
from typing import Annotated, Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, StringConstraints, field_validator, model_validator

from contracts.roles import normalize_roles


# User authentication related request models
class UserSignUpRequest(BaseModel):
    """User registration request model"""

    email: EmailStr
    username: Optional[str] = None
    password: str = Field(..., min_length=8)
    invite_code: str = Field(..., min_length=1)
    auto_login: Optional[bool] = True  # Whether to return session after signup

    @field_validator("invite_code")
    @classmethod
    def validate_invite_code(cls, value: str) -> str:
        """Reject empty or whitespace-only invitation codes."""
        normalized = value.strip()
        if not normalized:
            raise ValueError("Invitation code is required")
        return normalized


class UserSignInRequest(BaseModel):
    """User login request model"""

    email: Optional[EmailStr] = None
    username: Optional[str] = None
    password: str

    def login_identifier_error(self) -> str | None:
        if (self.email is None) == (self.username is None):
            return "Provide exactly one login identifier"
        return None


class UpdateOwnUsernameRequest(BaseModel):
    """Change the authenticated account's login name."""

    model_config = ConfigDict(extra="forbid")

    username: str


class OAuthCompleteRequest(BaseModel):
    """Complete a pending OAuth signup."""

    email: Optional[EmailStr] = None
    username: Optional[str] = None
    password: str = Field(..., min_length=6)
    invite_code: str = Field(..., min_length=1)


class UpdatePasswordRequest(BaseModel):
    """Password update request model for changing user password"""

    old_password: str = Field(
        ..., min_length=1, description="Current password for verification"
    )
    new_password: str = Field(
        ..., min_length=8, description="New password to set (min 8 characters)"
    )


class UserUpdateRequest(BaseModel):
    """User update request model"""

    username: Optional[str] = Field(None, min_length=1, max_length=50)
    email: Optional[EmailStr] = None
    role: Optional[str] = Field(None, pattern="^(ADMIN|DEV|USER|OPS)$")
    roles: Optional[List[str]] = None

    @model_validator(mode="after")
    def validate_role_input(self):
        if self.role is not None and self.roles is not None:
            raise ValueError("Use either role or roles, not both")
        if self.roles is not None:
            self.roles = list(normalize_roles(self.roles, ordinary_only=True))
        return self


class UserDeleteRequest(BaseModel):
    """User delete request model"""

    new_owner_id: Optional[str] = None


class ApiUserBatchCreateRequest(BaseModel):
    """Request model for creating API-only users in one transaction."""

    role: str = Field("USER", min_length=1, max_length=30)
    group_id: Optional[int] = Field(None, ge=1)
    count: int = Field(1, ge=1, le=100)


class ApiKeyTargetRequest(BaseModel):
    """Identify a tenant user by exactly one supported field."""

    user_id: Optional[str] = Field(None, min_length=1, max_length=100)
    email: Optional[EmailStr] = None

    @model_validator(mode="after")
    def validate_single_target(self):
        if bool(self.user_id) == bool(self.email):
            raise ValueError("Exactly one of user_id or email must be provided")
        return self


class OAuthProviderDefinition(BaseModel):
    name: str
    display_name: str
    icon: str

    authorize_url: str
    authorize_method: str = "GET"
    authorize_params: Dict[str, str] = {}
    authorize_fragment: str = ""
    authorize_param_map: Dict[str, str] = {
        "client_id": "client_id",
        "redirect_uri": "redirect_uri",
        "scope": "scope",
        "state": "state",
    }
    encode_redirect_uri: bool = False

    token_url: str
    token_method: str = "POST"
    token_params_map: Dict[str, str] = {
        "client_id": "client_id",
        "client_secret": "client_secret",
        "code": "code",
        "grant_type": "grant_type",
    }
    token_extra_params: Dict[str, str] = {}
    token_error_key: Optional[str] = None
    token_error_message_key: Optional[str] = None
    token_response_id_key: Optional[str] = None

    userinfo_url: str
    userinfo_auth_scheme: str = "Bearer"
    userinfo_params: Dict[str, str] = {}
    userinfo_field_map: Dict[str, str] = {
        "id": "id",
        "email": "email",
        "username": "login",
    }
    userinfo_needs_email_fetch: bool = False
    userinfo_email_url: Optional[str] = None

    client_id_env: str
    client_secret_env: str
    enabled_check: Optional[str] = None


# Tenant Management Data Models
# ---------------------------------------------------------------------------
class TenantCreateRequest(BaseModel):
    """Request model for creating a tenant"""

    tenant_name: str = Field(..., min_length=1, description="Tenant display name")
    skill_ids: Optional[List[int]] = Field(
        default=None,
        description="Skill IDs to install for the new tenant (legacy, use skill_names instead)",
    )
    skill_names: Optional[List[str]] = Field(
        default=None,
        description="Skill names to install for the new tenant. "
        "Each name is used to derive a .zip filename from "
        "OFFICIAL_SKILLS_ZIP_PATH and installed via upload.",
    )
    locale: Optional[str] = Field(
        default=None,
        description="Frontend locale when creating the tenant (e.g. 'zh' or 'en').",
    )


class TenantUpdateRequest(BaseModel):
    """Request model for updating tenant information"""

    tenant_name: str = Field(..., min_length=1, description="New tenant display name")


# Pagination request model
class PaginationRequest(BaseModel):
    """Request model for pagination parameters"""

    page: int = Field(1, ge=1, description="Page number")
    page_size: int = Field(20, ge=1, le=100, description="Items per page")


# Group Management Data Models
# ---------------------------------------------------------------------------
# A group name is stored in a column of this length and is shown inside the
# slash-separated location of a group in the tree, so it is bounded and may
# not contain the path separator. Surrounding whitespace is never part of it.
GROUP_NAME_MAX_LENGTH = 100
GROUP_NAME_PATH_SEPARATOR = "/"


def normalize_group_name(group_name: Any) -> str:
    """
    Return a group name without surrounding whitespace.

    This is the one definition of an acceptable group name. The request models
    apply the same rules through their field constraints and validators, and
    the group write applies it again for callers that do not come through HTTP.

    Args:
        group_name (Any): Name as supplied by the caller

    Returns:
        str: The trimmed name

    Raises:
        ValueError: When the name is not text, is empty after trimming, is
            longer than GROUP_NAME_MAX_LENGTH or contains the path separator
    """
    if not isinstance(group_name, str):
        raise ValueError("Group name must be text")
    name = group_name.strip()
    if not name:
        raise ValueError("Group name cannot be empty")
    if len(name) > GROUP_NAME_MAX_LENGTH:
        raise ValueError(f"Group name cannot exceed {GROUP_NAME_MAX_LENGTH} characters")
    if GROUP_NAME_PATH_SEPARATOR in name:
        raise ValueError(f"Group name cannot contain '{GROUP_NAME_PATH_SEPARATOR}'")
    return name


def _trim_group_name(value: Any) -> Any:
    """Request-model validator: surrounding whitespace is removed before the length limits apply."""
    return value.strip() if isinstance(value, str) else value


def _reject_group_name_separator(value: Optional[str]) -> Optional[str]:
    """Request-model validator: a name may not contain the separator of the tree location."""
    if value is not None and GROUP_NAME_PATH_SEPARATOR in value:
        raise ValueError(f"Group name cannot contain '{GROUP_NAME_PATH_SEPARATOR}'")
    return value


class GroupCreateRequest(BaseModel):
    """Request model for creating a group"""

    tenant_id: str = Field(
        ..., min_length=1, description="Tenant ID where the group belongs"
    )
    group_name: str = Field(
        ...,
        min_length=1,
        max_length=GROUP_NAME_MAX_LENGTH,
        description=(
            "Group display name without surrounding whitespace; 1 to "
            f"{GROUP_NAME_MAX_LENGTH} characters and no '{GROUP_NAME_PATH_SEPARATOR}'"
        ),
    )
    group_description: Optional[str] = Field(
        None, description="Optional group description"
    )
    parent_group_id: Optional[int] = Field(
        None, description="Parent group ID; omit or null to create a top-level group"
    )
    user_ids: Optional[List[str]] = Field(
        None, description="User IDs to join the new group in the same transaction"
    )

    _trim_group_name = field_validator("group_name", mode="before")(_trim_group_name)
    _reject_separator = field_validator("group_name")(_reject_group_name_separator)


class GroupTreeRequest(BaseModel):
    """Request model for fetching the full group tree of a tenant"""

    tenant_id: str = Field(..., description="Tenant ID to fetch the group tree for")


class GroupMoveRequest(BaseModel):
    """Request model for moving a group under a new parent"""

    parent_group_id: Optional[int] = Field(
        ..., description="New parent group ID; explicit null moves the group to top level"
    )


class GroupBatchDeleteRequest(BaseModel):
    """Request model for deleting several groups in one call"""

    group_ids: List[int] = Field(
        ..., min_length=1, description="Group IDs to delete; whole active subtrees are removed"
    )
    expected_group_ids: Optional[List[int]] = Field(
        None,
        description="Optional confirmed deletion scope (whole subtree, roots included); "
        "when provided and it differs from the collected targets the delete is refused",
    )
    expected_member_binding_count: Optional[int] = Field(
        None,
        ge=0,
        description="Optional confirmed member binding count; when provided and it differs "
        "from the actual count the delete is refused",
    )


class GroupDeleteImpactRequest(BaseModel):
    """Request model for previewing the cascade impact of deleting several groups"""

    group_ids: List[int] = Field(
        ..., min_length=1, description="Group IDs to preview; whole active subtrees are counted"
    )


class GroupBatchMoveRequest(BaseModel):
    """Request model for moving several groups under one new parent"""

    group_ids: List[int] = Field(
        ..., min_length=1, description="Group IDs to move; each keeps its own subtree"
    )
    parent_group_id: Optional[int] = Field(
        ..., description="New parent group ID; explicit null moves them to top level"
    )


class GroupUpdateRequest(BaseModel):
    """Request model for updating group information"""

    group_name: Optional[str] = Field(
        None,
        min_length=1,
        max_length=GROUP_NAME_MAX_LENGTH,
        description=(
            "New group display name without surrounding whitespace; 1 to "
            f"{GROUP_NAME_MAX_LENGTH} characters and no '{GROUP_NAME_PATH_SEPARATOR}'"
        ),
    )
    group_description: Optional[str] = Field(None, description="New group description")

    _trim_group_name = field_validator("group_name", mode="before")(_trim_group_name)
    _reject_separator = field_validator("group_name")(_reject_group_name_separator)


class GroupListRequest(BaseModel):
    """Request model for listing groups"""

    tenant_id: str = Field(..., description="Tenant ID to filter groups")
    page: Optional[int] = Field(
        None,
        ge=1,
        description="Page number for pagination. If not provided, returns all data",
    )
    page_size: Optional[int] = Field(
        None,
        ge=1,
        le=100,
        description="Number of items per page. If not provided, returns all data",
    )
    sort_by: Optional[str] = Field("created_at", description="Field to sort by")
    sort_order: Optional[str] = Field("desc", description="Sort order (asc or desc)")
    search: Optional[str] = Field(None, max_length=200, description="Search group name")


class UserListRequest(BaseModel):
    """Request model for listing users"""

    tenant_id: str = Field(..., description="Tenant ID to filter users")
    page: Optional[int] = Field(
        None,
        ge=1,
        description="Page number for pagination. If not provided, returns all data",
    )
    page_size: Optional[int] = Field(
        None,
        ge=1,
        le=100,
        description="Number of items per page. If not provided, returns all data",
    )
    sort_by: Optional[str] = Field("created_at", description="Field to sort by")
    sort_order: Optional[str] = Field("desc", description="Sort order (asc or desc)")
    search: Optional[str] = Field(None, max_length=200, description="Search user email")
    roles: Optional[List[str]] = Field(None, description="Filter by user roles")
    group_ids: Optional[List[int]] = Field(None, description="Filter by user group IDs")


class GroupUserRequest(BaseModel):
    """Request model for adding/removing user from group"""

    user_id: str = Field(..., min_length=1, description="User ID to add/remove")
    group_ids: Optional[List[int]] = Field(
        None, description="List of group IDs (for batch operations)"
    )


class GroupMembersUpdateRequest(BaseModel):
    """Request model for batch updating group members"""

    user_ids: List[str] = Field(
        ..., description="List of user IDs to set as group members"
    )


class GroupMembersBatchRemoveRequest(BaseModel):
    """Request model for removing several members from one group in one call"""

    user_ids: List[str] = Field(
        ..., min_length=1, description="User IDs to remove from the group"
    )


class SetDefaultGroupRequest(BaseModel):
    """Request model for setting tenant's default group"""

    default_group_id: int = Field(
        ..., ge=1, description="Group ID to set as default for the tenant"
    )


# Invitation Management Data Models
# ---------------------------------------------------------------------------
class InvitationCreateRequest(BaseModel):
    """Request model for creating invitation code"""

    tenant_id: str = Field(
        ..., min_length=1, description="Tenant ID where the invitation belongs"
    )
    code_type: Optional[str] = None
    roles: Optional[List[str]] = None
    invitation_code: Optional[str] = Field(
        None, description="Custom invitation code (auto-generated if not provided)"
    )
    group_ids: Optional[List[int]] = Field(None, description="Associated group IDs")
    capacity: int = Field(default=1, ge=1, description="Maximum usage capacity")
    expiry_date: Optional[str] = Field(None, description="Expiry date in ISO format")

    @model_validator(mode="after")
    def validate_invitation_roles(self):
        if self.roles is not None:
            self.roles = list(normalize_roles(self.roles, ordinary_only=True))
        elif self.code_type is None:
            raise ValueError("Invitation roles are required")
        return self


class InvitationUpdateRequest(BaseModel):
    """Request model for updating invitation code"""

    capacity: Optional[int] = Field(None, ge=1, description="New capacity")
    expiry_date: Optional[str] = Field(None, description="New expiry date")
    group_ids: Optional[List[int]] = Field(None, description="New group IDs")

    @model_validator(mode="before")
    @classmethod
    def reject_role_mutation(cls, value):
        if isinstance(value, dict) and ("roles" in value or "code_type" in value):
            raise ValueError("Invitation roles are immutable")
        return value


class InvitationResponse(BaseModel):
    """Response model for invitation information"""

    invitation_id: int = Field(..., description="Invitation ID")
    invitation_code: str = Field(..., description="Invitation code")
    code_type: str = Field(..., description="Code type")
    group_ids: Optional[List[int]] = Field(None, description="Associated group IDs")
    capacity: int = Field(..., description="Usage capacity")
    expiry_date: Optional[str] = Field(None, description="Expiry date")
    status: str = Field(..., description="Current status")
    created_at: Optional[str] = Field(None, description="Creation timestamp")
    updated_at: Optional[str] = Field(None, description="Last update timestamp")


class InvitationListRequest(BaseModel):
    """Request model for listing invitation codes"""

    tenant_id: Optional[str] = Field(
        None, description="Tenant ID to filter by (optional)"
    )
    page: int = Field(1, ge=1, description="Page number for pagination")
    page_size: int = Field(20, ge=1, le=100, description="Number of items per page")
    sort_by: Optional[str] = Field(
        None, description="Sort field (create_time, update_time, etc.)"
    )
    sort_order: Optional[str] = Field(None, description="Sort order (asc, desc)")


class InvitationUseResponse(BaseModel):
    """Response model for invitation usage"""

    invitation_record_id: int = Field(..., description="Usage record ID")
    invitation_code: str = Field(..., description="Used invitation code")
    user_id: str = Field(..., description="User who used the code")
    invitation_id: int = Field(..., description="Invitation ID")
    code_type: str = Field(..., description="Code type")
    group_ids: Optional[List[int]] = Field(None, description="Associated group IDs")


class RoleListRequest(BaseModel):
    """Request model for listing roles."""

    tenant_id: str = Field(..., min_length=1, description="Tenant ID")
    search: Optional[str] = Field(None, description="Search by role name")
    role_type: str = Field("all", pattern="^(all|builtin|custom)$", description="Role type filter")
    page: Optional[int] = Field(None, ge=1)
    page_size: Optional[int] = Field(None, ge=1, le=100)
    sort_by: Optional[str] = Field(None, pattern="^(user_count|create_time|update_time)$")
    sort_order: str = Field("asc", pattern="^(asc|desc)$")


class RoleCreateRequest(BaseModel):
    """Request model for creating a custom role."""

    tenant_id: str = Field(..., min_length=1)
    role_name: str = Field(..., max_length=50)
    description: Optional[str] = Field(None, max_length=200)
    permissions: List[str] = Field(default_factory=list)
    menus: List[str] = Field(default_factory=list)
    hidden_tabs: List[str] = Field(default_factory=list)
    user_ids: List[str] = Field(default_factory=list)


class RoleUpdateRequest(BaseModel):
    """Request model for updating a custom role."""

    tenant_id: str = Field(..., min_length=1)
    role_name: Optional[str] = Field(None, max_length=50)
    description: Optional[str] = Field(None, max_length=200)
    permissions: Optional[List[str]] = None
    menus: Optional[List[str]] = None
    hidden_tabs: Optional[List[str]] = None


class RoleUserBindingRequest(BaseModel):
    """Request model for adding members to a role."""

    tenant_id: str = Field(..., min_length=1)
    user_ids: List[str] = Field(..., min_length=1)
MAX_BULK_USERS = 500


class ManagedUserSelection(BaseModel):
    tenant_id: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    user_ids: Annotated[list[Annotated[str, StringConstraints(min_length=1, max_length=100)]],
                        Field(min_length=1, max_length=MAX_BULK_USERS)]


class PasswordResetVerification(BaseModel):
    password: SecretStr


class PasswordResetProof(BaseModel):
    proof: SecretStr


class PasswordResetRequest(PasswordResetProof):
    password: SecretStr
