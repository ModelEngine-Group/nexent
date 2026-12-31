# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import logging
from contracts.errors.exceptions import NoInviteCodeException, IncorrectInviteCodeException, UserRegistrationException, AppException, UnauthorizedError, TenantResourceLimitError, ValidationError, tenant_resource_limit_error_payload
from contracts.errors.codes import ErrorCode
from permission.authentication.session import extract_bearer_token

from http import HTTPStatus
from typing import Optional

from dotenv import load_dotenv
from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response

from contracts.constants.constants import ASSET_OWNER_SIGNUP_USE_OAUTH_DETAIL, INVITATION_REGISTRATION_DISABLED_DETAIL
from management.services.identity.cas import build_logout_url, CasAuthenticationError
from permission.authentication.session import validate_token, get_session_by_authorization, extract_session_id_from_authorization, get_current_user_context, get_current_user_id
from management.services.identity.authentication import check_auth_service_health, signup_user_with_invitation, signin_user, refresh_user_token, get_user_info, create_token, list_tokens_by_user, delete_token, update_password, get_provider_username, update_own_username
from management.services.identity.users import delete_user_and_cleanup
from web.server.security_audit import record_security_event
from contracts.errors.codes import ErrorCode
from permission.authentication.session import extract_bearer_token
from contracts.errors.exceptions import AccountConflictError, AppException, IncorrectInviteCodeException, InviteCodeExhaustedException, InviteCodeExpiredException, NoInviteCodeException, TenantResourceLimitError, UnauthorizedError, UserRegistrationException, ValidationError, tenant_resource_limit_error_payload
from contracts.access.identity import UpdatePasswordRequest, UserSignInRequest, UserSignUpRequest
from permission.authorization.roles import is_tenant_admin
from contracts.errors.exceptions import (
    AccountConflictError, InvalidUsernameError,
    UsernameConflictError,
)
from contracts.access.identity import UpdateOwnUsernameRequest, UpdatePasswordRequest, UserSignInRequest, UserSignUpRequest
from contracts.access.roles import has_any_role
from management.services.identity.local_session import InvalidRefreshRequestId, RefreshConflict
from permission.identity.token_codec import is_local_session_id
from management.services.identity.local_session import revoke_login_session

load_dotenv()
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("user_management_app")
router = APIRouter(prefix="/user", tags=["user"])


@router.get("/service_health")
async def service_health():
    """Service health check"""
    try:
        await check_auth_service_health()

        return JSONResponse(status_code=HTTPStatus.OK, content={"message": "Auth service is available"})
    except ConnectionError as e:
        logging.error(f"Auth service health check failed: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail="Auth service is unavailable")
    except Exception as e:
        logging.error(f"Auth service health check failed: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Auth service is unavailable")


@router.post("/signup")
async def signup(request: UserSignUpRequest, http_request: Request):
    """User registration"""
    try:
        user_data = await signup_user_with_invitation(
            email=request.email,
            password=request.password,
            invite_code=request.invite_code,
            auto_login=request.auto_login,
            **({"username": request.username} if request.username is not None else {}),
        )
        success_message = (
            "🎉 User account registered successfully! Please start experiencing the AI assistant service."
        )
        signup_user_info = (user_data or {}).get("user") or {}
        record_security_event(
            "user_signup",
            request=http_request,
            user_id=signup_user_info.get("id"),
            user_email=signup_user_info.get("email") or request.email,
            details={"registration_type": (user_data or {}).get("registration_type", "")},
        )
        return JSONResponse(status_code=HTTPStatus.OK, content={"message": success_message, "data": user_data})
    except NoInviteCodeException as e:
        logging.error(f"User registration failed by invite code: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="INVITE_CODE_NOT_CONFIGURED")
    except InviteCodeExhaustedException as e:
        logging.warning("User registration rejected: invite code usage limit reached")
        return JSONResponse(status_code=HTTPStatus.BAD_REQUEST, content=e.to_dict())
    except InviteCodeExpiredException as e:
        logging.warning("User registration rejected: invite code expired")
        return JSONResponse(status_code=HTTPStatus.BAD_REQUEST, content=e.to_dict())
    except IncorrectInviteCodeException as e:
        logging.warning(f"User registration rejected by invite code: {str(e)}")
        rejection = AppException(ErrorCode.TENANT_INVITE_CODE_INVALID)
        return JSONResponse(status_code=HTTPStatus.BAD_REQUEST, content=rejection.to_dict())
    except TenantResourceLimitError as e:
        logging.warning("User registration rejected by resource limit: %s", e)
        return JSONResponse(
            status_code=HTTPStatus.TOO_MANY_REQUESTS,
            content=tenant_resource_limit_error_payload(e),
        )
    except ValidationError as e:
        detail = str(e)
        if detail == ASSET_OWNER_SIGNUP_USE_OAUTH_DETAIL:
            logging.warning("User registration rejected: asset owner invite requires OAuth")
        elif detail == INVITATION_REGISTRATION_DISABLED_DETAIL:
            logging.warning("User registration rejected: invitation registration is disabled")
            raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=detail)
        else:
            logging.warning(f"User registration rejected by validation: {detail}")
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=detail)
    except UserRegistrationException as e:
        logging.error(
            f"User registration failed by registration service: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
                            detail="REGISTRATION_SERVICE_ERROR")
    except UsernameConflictError as e:
        raise HTTPException(status_code=HTTPStatus.CONFLICT, detail=str(e))
    except AccountConflictError:
        raise HTTPException(status_code=HTTPStatus.CONFLICT, detail="EMAIL_ALREADY_EXISTS")
    except AppException:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail="WEAK_PASSWORD")
    except Exception as e:
        logging.error(f"User registration failed, unknown error: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="UNKNOWN_ERROR")


@router.post("/signin")
async def signin(request: UserSignInRequest, http_request: Request):
    """User login"""
    if error := request.login_identifier_error():
        raise HTTPException(status_code=HTTPStatus.UNPROCESSABLE_ENTITY, detail=error)
    try:
        signin_content = await signin_user(
            email=request.email, password=request.password,
            **({"username": request.username} if request.username is not None else {}),
        )
        signin_data = (signin_content or {}).get("data") or {}
        signin_user_info = signin_data.get("user") or {}
        record_security_event("user_signin", request=http_request,
                              user_id=signin_user_info.get("id"),
                              user_email=signin_user_info.get("email") or request.email)
        return JSONResponse(status_code=HTTPStatus.OK,
                            content=signin_content)
    except UnauthorizedError as e:
        logging.error(f"User login failed: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail="Email or password error")
    except ValidationError as e:
        logging.warning(f"User login rejected by feature flag: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(e))
    except Exception as e:
        logging.error(f"User login failed, unknown error: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Login failed")


@router.post("/refresh_token")
async def user_refresh_token(request: Request):
    """Refresh token"""
    authorization = request.headers.get("Authorization")
    if not authorization:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail="No authorization token provided")
    try:
        session_data = await request.json()
        refresh_token = session_data.get("refresh_token") if isinstance(session_data, dict) else None
        if not refresh_token:
            raise ValueError("No refresh token provided")
        session_info = await refresh_user_token(
            extract_bearer_token(authorization), refresh_token, request.headers.get("X-Refresh-Request-Id"),
        )
        if session_info is None:
            return Response(status_code=HTTPStatus.NO_CONTENT)
        return JSONResponse(status_code=HTTPStatus.OK,
                            content={"message": "Token refresh successful", "data": {"session": session_info}})
    except UnauthorizedError as e:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except RefreshConflict as e:
        raise HTTPException(status_code=HTTPStatus.CONFLICT, detail=str(e))
    except InvalidRefreshRequestId:
        raise HTTPException(status_code=HTTPStatus.UNPROCESSABLE_ENTITY, detail="Invalid refresh request identifier")
    except ValueError:
        raise HTTPException(status_code=HTTPStatus.UNPROCESSABLE_ENTITY, detail="No refresh token provided")
    except Exception as e:
        logger.error("Refresh failed (%s)", type(e).__name__)
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Refresh token failed")


@router.post("/logout")
async def logout(request: Request):
    """User logout"""
    authorization = request.headers.get("Authorization")
    try:
        # Make logout idempotent: if no token or token expired, still return success
        session_id = None
        cas_logout_url = ""
        # Audit-only identity resolution: failure never affects the logout flow.
        logout_user_id, logout_tenant_id = None, None
        if authorization:
            try:
                logout_user_id, logout_tenant_id = get_current_user_id(authorization)
            except Exception:
                pass
        if authorization:
            session_id = extract_session_id_from_authorization(authorization) if logout_user_id else None
            if revoke_login_session(session_id, logout_user_id):
                try:
                    cas_logout_url = build_logout_url()
                except CasAuthenticationError as cas_err:
                    logging.warning(f"CAS logout URL is unavailable: {str(cas_err)}")
        record_security_event("user_logout", request=request,
                              user_id=logout_user_id, tenant_id=logout_tenant_id,
                              session_id=session_id)
        return JSONResponse(status_code=HTTPStatus.OK,
                            content={
                                "message": "Logout successful",
                                "data": {
                                    "cas_logout_url": cas_logout_url
                                }
                            })

    except Exception as e:
        logging.error(f"User logout failed: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Logout failed!")


@router.get("/session")
async def get_session(request: Request):
    """Get current user session"""
    authorization = request.headers.get("Authorization")
    if not authorization:
        # Treat as not logged in when missing token
        return JSONResponse(status_code=HTTPStatus.OK, content={"message": "User not logged in", "data": None})
    try:
        data = await get_session_by_authorization(authorization)
        return JSONResponse(status_code=HTTPStatus.OK, content={"message": "Session is valid", "data": data})
    except UnauthorizedError as e:
        logging.error(f"Get user session unauthorized: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail="User not logged in or session invalid")
    except Exception as e:
        logging.error(f"error in get user session, {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Get user session failed")


@router.get("/current_user_info")
async def get_user_information(request: Request):
    """Get current user information including user ID, group IDs, tenant ID, and role"""
    authorization = request.headers.get("Authorization")
    if not authorization:
        # Treat as not logged in when missing token
        return JSONResponse(status_code=HTTPStatus.OK, content={"message": "User not logged in", "data": None})

    try:
        # Use the unified token validation function to get user ID
        is_valid, user = validate_token(authorization)
        if not is_valid or not user:
            raise UnauthorizedError("User not logged in or session invalid")

        user_id = user.id

        # Get user information
        user_info = await get_user_info(user_id)
        if not user_info:
            raise UnauthorizedError("User information not found")

        session_id = extract_session_id_from_authorization(authorization)
        is_cas_user = bool(session_id) and not is_local_session_id(session_id)
        user_info["user"]["auth_provider"] = "cas" if is_cas_user else "local"
        if is_cas_user and not user_info["user"].get("username"):
            user_info["user"]["username"] = get_provider_username(user_id, "cas")

        return JSONResponse(status_code=HTTPStatus.OK, content={"message": "Success", "data": user_info})

    except UnauthorizedError as e:
        logging.error(f"Get user information unauthorized: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail="User not logged in or session invalid")
    except Exception as e:
        logging.error(f"Get user information failed: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Get user information failed")


@router.put("/username")
async def update_username_endpoint(
    request: UpdateOwnUsernameRequest, authorization: Optional[str] = Header(None)
):
    """Allow authenticated users to change only their own Nexent username."""
    try:
        user_id, _ = get_current_user_id(authorization)
        username = await update_own_username(user_id, request.username)
        return {"data": {"username": username}}
    except UnauthorizedError as e:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except InvalidUsernameError as e:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(e))
    except UsernameConflictError as e:
        raise HTTPException(status_code=HTTPStatus.CONFLICT, detail=str(e))


@router.get("/current_user_id")
async def get_user_id(request: Request):
    """Get current user ID, return None if not logged in"""
    authorization = request.headers.get("Authorization")
    if not authorization:
        # Treat as not logged in when missing token, return 200 with null user_id
        return JSONResponse(
            status_code=HTTPStatus.OK, content={"message": "User not logged in", "data": {"user_id": None}}
        )
    try:
        # Use the unified token validation function (validates the local JWT and active account)
        is_valid, user = validate_token(authorization)
        if is_valid and user:
            return JSONResponse(
                status_code=HTTPStatus.OK,
                content={"message": "Get user ID successfully", "data": {"user_id": user.id}},
            )

        # Token invalid or expired - do not trust unsigned JWT, return 401
        logging.warning("Get user ID failed: token validation failed")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail="User not logged in or session invalid")
    except HTTPException:
        raise
    except Exception as e:
        logging.error(f"Get user ID failed: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Get user ID failed")


@router.post("/revoke")
async def revoke_user_account(request: Request):
    """Delete current regular user's account and purge related data.

    Notes:
    - Tenant admin (role=admin) is not allowed to be revoked via this endpoint.
    - Idempotent: local deletions are soft deletes; local identity may already be disabled.
    """
    authorization = request.headers.get("Authorization")
    if not authorization:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail="No authorization token provided")
    try:
        # Identify current user and tenant
        user_id, tenant_id = get_current_user_id(authorization)

        # Determine role via token validation
        is_valid, user = validate_token(authorization)
        if not is_valid or not user:
            raise UnauthorizedError("User not logged in or session invalid")

        # Resolve authoritative roles, including a non-primary ADMIN grant.
        _, _, user_role = get_current_user_context(authorization)

        # Disallow admin revocation by this endpoint
        if is_tenant_admin(user_role):
            raise HTTPException(status_code=HTTPStatus.FORBIDDEN,
                                detail="Admin account cannot be deleted via this endpoint")

        # Orchestrate revoke for regular user
        await delete_user_and_cleanup(user_id=user_id, tenant_id=tenant_id)

        record_security_event("account_revoke", request=request, user_id=user_id, tenant_id=tenant_id)
        return JSONResponse(status_code=HTTPStatus.OK, content={"message": "User account revoked"})
    except UnauthorizedError as e:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logging.error(f"User revoke failed: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="User revoke failed")


@router.post("/tokens")
async def create_token_endpoint(http_request: Request, authorization: Optional[str] = Header(None)):
    """Create a new token for the authenticated user.

    The user_id is extracted from the Authorization header (JWT token).
    Returns the complete token including the secret key.
    """
    try:
        if not authorization:
            raise HTTPException(
                status_code=HTTPStatus.UNAUTHORIZED, detail="Unauthorized: No authorization header found"
            )

        user_id, tenant_id = get_current_user_id(authorization)
        if not user_id:
            raise HTTPException(
                status_code=HTTPStatus.UNAUTHORIZED, detail="Unauthorized: missing user_id in JWT token"
            )

        result = create_token(str(user_id))
        record_security_event(
            "token_create",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={"token_id": (result or {}).get("token_id")},
        )
        return JSONResponse(status_code=HTTPStatus.OK, content={"message": "success", "data": result})
    except HTTPException as e:
        raise e
    except Exception as e:
        logging.error(f"Failed to create token: {str(e)}", exc_info=e)
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Internal Server Error")


@router.get("/tokens")
async def list_tokens_endpoint(
    user_id: str = Query(..., description="User ID to query tokens for"), authorization: Optional[str] = Header(None)
):
    """List all tokens for the specified user.

    Each item carries ``masked_access_key`` for display and ``access_key``
    for copying, together with ``can_copy``. The real key is present in
    ``access_key`` only when ``can_copy`` is true, so a client can render a
    masked key while still copying the complete one.
    """
    try:
        if not authorization:
            raise HTTPException(
                status_code=HTTPStatus.UNAUTHORIZED, detail="Unauthorized: No authorization header found"
            )

        request_user_id, _, requester_role = get_current_user_context(authorization)
        if not request_user_id:
            raise HTTPException(
                status_code=HTTPStatus.UNAUTHORIZED, detail="Unauthorized: missing user_id in JWT token"
            )

        # Only allow users to list their own tokens
        if str(request_user_id) != user_id:
            raise HTTPException(
                status_code=HTTPStatus.FORBIDDEN, detail="Forbidden: cannot list tokens for other users"
            )

        tokens = list_tokens_by_user(user_id, requester_role)
        return JSONResponse(status_code=HTTPStatus.OK, content={"message": "success", "data": tokens})
    except HTTPException as e:
        raise e
    except Exception as e:
        logging.error(f"Failed to list tokens: {str(e)}", exc_info=e)
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Internal Server Error")


@router.delete("/tokens/{token_id}")
async def delete_token_endpoint(token_id: int, http_request: Request, authorization: Optional[str] = Header(None)):
    """Soft delete a token.

    Only the owner of the token can delete it.
    """
    try:
        if not authorization:
            raise HTTPException(
                status_code=HTTPStatus.UNAUTHORIZED, detail="Unauthorized: No authorization header found"
            )

        user_id, tenant_id = get_current_user_id(authorization)
        if not user_id:
            raise HTTPException(
                status_code=HTTPStatus.UNAUTHORIZED, detail="Unauthorized: missing user_id in JWT token"
            )

        success = delete_token(token_id, str(user_id))
        if not success:
            raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail="Token not found or not owned by user")

        record_security_event(
            "token_delete", request=http_request, user_id=user_id, tenant_id=tenant_id, details={"token_id": token_id}
        )
        return JSONResponse(status_code=HTTPStatus.OK, content={"message": "success", "data": {"token_id": token_id}})
    except HTTPException as e:
        raise e
    except Exception as e:
        logging.error(f"Failed to delete token: {str(e)}", exc_info=e)
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Internal Server Error")


@router.put("/password")
async def update_password_endpoint(
    request: UpdatePasswordRequest, http_request: Request, authorization: Optional[str] = Header(None)
):
    """Update current user's password.

    This endpoint requires the user to provide their current password for verification
    before setting a new password.
    """
    try:
        if not authorization:
            raise HTTPException(
                status_code=HTTPStatus.UNAUTHORIZED, detail="Unauthorized: No authorization token provided"
            )

        user_id, tenant_id = get_current_user_id(authorization)
        if not user_id:
            raise HTTPException(
                status_code=HTTPStatus.UNAUTHORIZED, detail="Unauthorized: missing user_id in JWT token"
            )

        session = await update_password(
            user_id=str(user_id), old_password=request.old_password, new_password=request.new_password
        )

        logger.info(f"Password updated successfully for user {user_id}")

        record_security_event("password_update", request=http_request, user_id=user_id, tenant_id=tenant_id)
        # Mirror the signin envelope so the web proxy injects the replacement
        # session cookies and the current client stays signed in.
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={"message": "Password updated successfully", "data": {"session": session}},
        )

    except UnauthorizedError as e:
        logger.warning(f"Password update unauthorized for user: {str(e)}")
        raise AppException(ErrorCode.PROFILE_INVALID_CREDENTIALS, str(e))
    except AppException as e:
        logger.warning(f"Password update business error: {e.error_code} - {str(e)}")
        raise e  # Let app_exception_handler format the response
    except Exception as e:
        logging.error(f"Failed to update password: {str(e)}", exc_info=e)
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Internal Server Error")
