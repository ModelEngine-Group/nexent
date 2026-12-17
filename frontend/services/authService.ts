// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
/**
 * Authentication service
 *
 * After HttpOnly cookie migration:
 * - Tokens are managed by Gateway via HttpOnly cookies (Set-Cookie on login/refresh)
 * - Frontend only stores user display info in localStorage
 * - expires_at is readable from a non-HttpOnly cookie
 */
import { API_ENDPOINTS } from "@/services/api";
import {
  sessionService,
  withLocalSessionLock,
} from "@/services/sessionService";

import { Session, SessionResponse, AuthInfoResponse } from "@/types/auth";
import { ASSET_OWNER_TENANT_ID, STATUS_CODES, USER_ROLES } from "@/const/auth";

import { generateAvatarUrl } from "@/lib/auth";
import { fetchWithAuth } from "@/lib/auth";
import { authFlowState } from "@/lib/authFlow";
import {
  removeSessionFromStorage,
  getSessionScope,
  getSessionFromStorage,
  saveSessionToStorage,
  saveUserToStorage,
  removeUserFromStorage,
  checkSessionValid,
} from "@/lib/session";
import log from "@/lib/logger";
import { ErrorCode } from "@/const/errorCode";
import { getI18nErrorMessage } from "@/const/errorMessageI18n";

/** Map legacy empty tenant_id to the asset-owner virtual tenant for API consumers. */
function resolveTenantIdForClient(
  tenantId?: string | null,
  userRole?: string
): string | undefined {
  if (tenantId && tenantId.trim() !== "") {
    return tenantId.trim();
  }
  if (userRole === USER_ROLES.ASSET_OWNER) {
    return ASSET_OWNER_TENANT_ID;
  }
  return undefined;
}

export const authService = {
  getSession: async (): Promise<Session | null> => {
    try {
      const sessionObj = getSessionFromStorage();
      if (!sessionObj) return null;

      try {
        const response = await fetchWithAuth(API_ENDPOINTS.user.session);

        if (!response.ok) {
          log.warn(
            "Session verification failed, HTTP status code:",
            response.status
          );

          if (response.status === STATUS_CODES.UNAUTHORIZED_HTTP) {
            return null;
          }

          log.warn(
            "Backend session verification failed, but will continue using local session"
          );
          return sessionObj;
        }

        return sessionObj;
      } catch (error) {
        log.error("Error verifying session:", error);

        if (
          error instanceof Error &&
          "code" in error &&
          (error as any).code === STATUS_CODES.TOKEN_EXPIRED
        ) {
          return null;
        }

        log.warn(
          "Backend session verification failed, but will continue using local session"
        );
        return sessionObj;
      }
    } catch (error) {
      log.error("Failed to get session:", error);
      return null;
    }
  },

  revoke: async (): Promise<{
    error: { message: string; code?: string | number } | null;
  }> => {
    const scope = getSessionScope();
    try {
      await withLocalSessionLock(async () => {
        if (getSessionScope() !== scope) return;
        // fetchWithAuth routes a 401 through the unified session-expiry flow
        // so a rejected deletion can never be reported as success.
        await fetchWithAuth(API_ENDPOINTS.user.revoke, { method: "POST" });
      });
    } catch (error) {
      log.error("Account revoke failed:", error);
      return {
        error: {
          message:
            error instanceof Error
              ? error.message
              : "Account revocation failed",
          code: (error as { code?: string | number })?.code,
        },
      };
    }

    // Only a confirmed deletion clears the local session.
    if (getSessionScope() === scope) removeSessionFromStorage();
    return { error: null };
  },

  checkAuthServiceAvailable: async (): Promise<boolean> => {
    try {
      const response = await fetch(API_ENDPOINTS.user.serviceHealth, {
        method: "GET",
      });

      return response.status === STATUS_CODES.SUCCESS;
    } catch (error) {
      return false;
    }
  },

  signIn: async (
    identifier: string,
    password: string
  ): Promise<SessionResponse> => {
    const account = identifier.trim();
    try {
      const response = await fetch(API_ENDPOINTS.user.signin, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          ...(account.includes("@")
            ? { email: account }
            : { username: account }),
          password,
        }),
      });

      const data = await response.json();

      if (!response.ok) {
        return {
          error: {
            message: data.detail || data.message || "Login failed",
            code: response.status,
            data: data.data || null,
          },
        };
      }

      const avatar_url = generateAvatarUrl(data.data.user.email);

      const user = {
        id: data.data.user.id,
        email: data.data.user.email,
        role: data.data.user.role,
        roles: data.data.user.roles ?? [data.data.user.role],
        roleNames: data.data.user.role_names ?? {},
        mustChangePassword: data.data.user.must_change_password,
        avatarUrl: avatar_url,
      };

      // Save user display info to localStorage
      saveUserToStorage(user);

      // Tokens are already set as HttpOnly cookies by Gateway.
      // Build session from the expires_at returned in the (sanitized) response.
      const session: Session = {
        expires_at: data.data.session.expires_at,
      };

      return { data: { session, user }, error: null };
    } catch (error) {
      log.error("Login failed:", error);
      return {
        error: {
          message:
            error instanceof Error
              ? error.message
              : "Network error, please try again later",
          code:
            error instanceof Error && "code" in error
              ? (error as any).code
              : STATUS_CODES.SERVER_ERROR,
        },
      };
    }
  },

  signUp: async (
    email: string,
    password: string,
    inviteCode: string,
    autoLogin: boolean = true,
    username?: string
  ): Promise<SessionResponse> => {
    try {
      const response = await fetch(API_ENDPOINTS.user.signup, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          email,
          password,
          invite_code: inviteCode,
          auto_login: autoLogin,
          username,
        }),
      });

      const data = await response.json();

      if (!response.ok) {
        const errorPayload =
          data?.detail && typeof data.detail === "object" ? data.detail : data;
        return {
          error: {
            message:
              typeof errorPayload?.message === "string"
                ? errorPayload.message
                : typeof data?.detail === "string"
                  ? data.detail
                  : "Registration failed",
            code: errorPayload?.code || response.status,
            data: data.data || null,
            details: errorPayload?.details || null,
          },
        };
      }

      if (!autoLogin) {
        return { data: { session: null }, error: null };
      }

      const avatar_url = generateAvatarUrl(email);

      // If no session returned from signup, try explicit sign-in
      if (!data.data.session || !data.data.session.expires_at) {
        const loginResponse = await fetch(API_ENDPOINTS.user.signin, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
          },
          body: JSON.stringify({ email, password }),
        });

        const loginData = await loginResponse.json();

        if (!loginResponse.ok) {
          return { data: { session: null }, error: null };
        }

        const user = {
          id: loginData.data.user.id,
          email: loginData.data.user.email,
          role: loginData.data.user.role,
          roles: loginData.data.user.roles ?? [loginData.data.user.role],
          roleNames: loginData.data.user.role_names ?? {},
          avatarUrl: avatar_url,
        };
        saveUserToStorage(user);

        const session: Session = {
          expires_at: loginData.data.session.expires_at,
        };

        return { data: { session, user }, error: null };
      } else {
        const userData = data.data.user;
        const user = {
          id: userData?.id || "",
          email: userData?.email || email,
          role: userData?.role || "USER",
          roles: userData?.roles ?? [userData?.role || "USER"],
          roleNames: userData?.role_names ?? {},
          avatarUrl: avatar_url,
        };
        saveUserToStorage(user);

        const session: Session = {
          expires_at: data.data.session.expires_at,
        };

        return { data: { session, user }, error: null };
      }
    } catch (error) {
      log.error("Registration failed:", error);
      return {
        error: {
          message: "Network error, please try again later",
          code: STATUS_CODES.SERVER_ERROR,
        },
      };
    }
  },

  signOut: async (): Promise<{ error: null }> => {
    authFlowState.beginExplicitLogout();
    const scope = getSessionScope();
    try {
      const response = await withLocalSessionLock(async () => {
        if (getSessionScope() !== scope) return null;
        return fetch(API_ENDPOINTS.user.logout, {
          method: "POST",
          keepalive: true,
        });
      });
      const data = await response?.json().catch(() => null);
      if (getSessionScope() !== scope) {
        authFlowState.endExplicitLogout();
        return { error: null };
      }
      const casLogoutUrl = data?.data?.cas_logout_url;

      // Gateway clears the session cookies. Remove local user info as well.
      removeSessionFromStorage();
      if (casLogoutUrl && typeof window !== "undefined") {
        window.location.href = casLogoutUrl;
      } else {
        authFlowState.endExplicitLogout();
      }

      return { error: null };
    } catch (error) {
      log.error("Logout failed:", error);

      if (getSessionScope() === scope) removeSessionFromStorage();
      authFlowState.endExplicitLogout();

      return { error: null };
    }
  },

  getCurrentUserId: async (): Promise<string | null> => {
    try {
      const response = await fetchWithAuth(API_ENDPOINTS.user.currentUserId);

      if (!response.ok) {
        log.warn("Failed to get user ID, HTTP status code:", response.status);
        return null;
      }

      const data = await response.json();

      if (!data.data) {
        return null;
      }

      return data.data.user_id;
    } catch (error) {
      log.error("Failed to get user ID:", error);
      return null;
    }
  },

  getCurrentUserInfo: async (): Promise<AuthInfoResponse | null> => {
    try {
      const response = await fetchWithAuth(API_ENDPOINTS.user.currentUserInfo);
      if (!response.ok) {
        log.warn("Failed to get user Info, HTTP status code:", response.status);
        return null;
      }

      const data = await response.json();

      if (!data.data) {
        return null;
      }
      const userData = {
        user: {
          id: data.data.user.user_id,
          groupIds: data.data.user.group_ids,
          tenantId: resolveTenantIdForClient(
            data.data.user.tenant_id,
            data.data.user.user_role
          ),
          email: data.data.user.user_email,
          username: data.data.user.username,
          role: data.data.user.user_role,
          roles: data.data.user.roles ?? [data.data.user.user_role],
          roleNames: data.data.user.role_names ?? {},
          authProvider: data.data.user.auth_provider,
          mustChangePassword: data.data.user.must_change_password,
          avatarUrl: data.data.user.avatarUrl,
          permissions: data.data.user.permissions.map((permission: string) =>
            permission.toLowerCase()
          ),
          hiddenTabs: data.data.user.hiddenTabs ?? [],
          accessiblePages: data.data.user.accessiblePages.map(
            (pageId: string) => pageId.toLowerCase()
          ),
        },
      };
      return userData as AuthInfoResponse;
    } catch (error) {
      log.error("Failed to get user Info:", error);
      return null;
    }
  },

  refreshToken: async (): Promise<boolean> => {
    if (!checkSessionValid()) return false;

    const newSession = await sessionService.refreshToken();
    return newSession !== null;
  },

  updateUsername: async (username: string): Promise<void> => {
    await fetchWithAuth(API_ENDPOINTS.user.updateUsername, {
      method: "PUT",
      body: JSON.stringify({ username }),
    });
  },

  updatePassword: async (
    oldPassword: string,
    newPassword: string
  ): Promise<{
    error: string | null;
    errorCode?: string;
    session?: Session;
  }> => {
    try {
      const response = await fetchWithAuth(API_ENDPOINTS.user.updatePassword, {
        method: "PUT",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          old_password: oldPassword,
          new_password: newPassword,
        }),
      });
      const data = await response.json();
      // The Web proxy replaces the cookies for the reissued session. Mirror
      // signIn by storing the returned expiry metadata locally.
      const session: Session | undefined = data?.data?.session?.expires_at
        ? { expires_at: data.data.session.expires_at }
        : undefined;
      if (session) {
        saveSessionToStorage(session);
      }
      return { error: null, session };
    } catch (error: any) {
      log.error("Update password failed:", error);

      const errorCode = error?.code;

      if (errorCode === ErrorCode.INVALID_CREDENTIALS) {
        return {
          errorCode: ErrorCode.INVALID_CREDENTIALS,
          error:
            error?.message ||
            getI18nErrorMessage(ErrorCode.INVALID_CREDENTIALS),
        };
      }
      if (errorCode === ErrorCode.PASSWORD_WEAK) {
        return {
          errorCode: ErrorCode.PASSWORD_WEAK,
          error: error?.message || getI18nErrorMessage(ErrorCode.PASSWORD_WEAK),
        };
      }
      if (errorCode === ErrorCode.PASSWORD_SAME_AS_OLD) {
        return {
          errorCode: ErrorCode.PASSWORD_SAME_AS_OLD,
          error:
            error?.message ||
            getI18nErrorMessage(ErrorCode.PASSWORD_SAME_AS_OLD),
        };
      }

      return {
        errorCode: ErrorCode.USER_UPDATE_FAILED,
        error: getI18nErrorMessage(ErrorCode.USER_UPDATE_FAILED),
      };
    }
  },
};
