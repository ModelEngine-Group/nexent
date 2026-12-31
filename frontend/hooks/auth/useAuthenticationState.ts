// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"use client";

import { useState, useEffect, useCallback } from "react";
import { useTranslation } from "react-i18next";
import { App } from "antd";

import { useQueryClient } from "@tanstack/react-query";
import { authService } from "@/services/authService";
import { casService } from "@/services/casService";
import { forcedLoginService } from "@/services/forcedLoginService";
import {
  getSessionFromStorage,
  removeSessionFromStorage,
  getSessionScope,
  checkSessionValid,
  getTokenExpiresAt,
} from "@/lib/session";
import { getEffectiveRoutePath } from "@/lib/auth";
import { redirectToRequiredPasswordChange } from "@/lib/passwordChange";
import {
  buildAuthenticationReturnPath,
  isAnonymousConversationSharePath,
} from "@/lib/agentUsageGuide";
import { Session, AuthenticationStateReturn } from "@/types/auth";
import { STATUS_CODES } from "@/const/auth";
import { authEventUtils } from "@/lib/authEvents";
import log from "@/lib/logger";

/**
 * Custom hook for authentication state management
 * Handles JWT tokens, login/logout, session restoration, and modal states
 */
export function useAuthenticationState(): AuthenticationStateReturn {
  const { t } = useTranslation("common");
  const { message } = App.useApp();
  const queryClient = useQueryClient();

  // Authentication state
  const [isAuthenticated, setIsAuthenticated] = useState<boolean>(false);
  const [isAuthChecking, setIsAuthChecking] = useState<boolean>(true);
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [session, setSession] = useState<Session | null>(null);
  const [authServiceUnavailable, setAuthServiceUnavailable] =
    useState<boolean>(false);

  useEffect(() => {
    const storedSession = checkSessionValid() ? getSessionFromStorage() : null;
    setSession(storedSession);
    setIsAuthenticated(!!storedSession);
    setIsAuthChecking(false);
  }, []);

  useEffect(() => {
    if (isAuthenticated) {
      forcedLoginService.resetOAuthAutoLoginSuppression();
    }
  }, [isAuthenticated]);

  useEffect(() => {
    if (isAuthChecking || isAuthenticated) return;
    if (typeof window === "undefined") return;

    const pathname = window.location.pathname;
    const effectivePath = getEffectiveRoutePath(pathname);
    if (effectivePath === "/oauth/complete") return;
    if (isAnonymousConversationSharePath(effectivePath)) return;

    forcedLoginService.redirectIfNeeded(
      buildAuthenticationReturnPath(pathname, window.location.search)
    );
  }, [isAuthChecking, isAuthenticated]);

  useEffect(() => {
    if (!isAuthenticated) return;

    let timeoutId: ReturnType<typeof setTimeout> | null = null;
    let cancelled = false;

    casService.getConfig().then((config) => {
      if (cancelled || !config.enabled || config.login_mode === "disabled")
        return;
      const expiresAt = getTokenExpiresAt();
      if (!expiresAt) return;

      const renewAtMs = expiresAt * 1000 - config.renew_before_seconds * 1000;
      const delayMs = Math.max(0, renewAtMs - Date.now());
      timeoutId = setTimeout(async () => {
        const ok = await casService.renewInIframe(config.renew_timeout_seconds);
        if (!ok || cancelled) return;
        const renewedSession = getSessionFromStorage();
        if (renewedSession) {
          setSession(renewedSession);
          setIsAuthenticated(true);
          authEventUtils.emitTokenRefreshed();
        }
      }, delayMs);
    });

    return () => {
      cancelled = true;
      if (timeoutId) clearTimeout(timeoutId);
    };
  }, [isAuthenticated, session?.expires_at]);

  const clearLocalSession = useCallback(() => {
    removeSessionFromStorage();
    setSession(null);
    setIsAuthenticated(false);
  }, []);

  // Login method
  const login = useCallback(
    async (
      email: string,
      password: string,
      options: { showSuccessMessage?: boolean } = {}
    ) => {
      const { showSuccessMessage = true } = options;

      setIsLoading(true);

      try {
        // First check auth service availability
        const isAuthServiceAvailable =
          await authService.checkAuthServiceAvailable();
        if (!isAuthServiceAvailable) {
          const error = new Error(t("auth.authServiceUnavailable"));
          (error as any).code = STATUS_CODES.AUTH_SERVICE_UNAVAILABLE;
          setAuthServiceUnavailable(true);
          throw error;
        }

        setAuthServiceUnavailable(false);

        const { data, error } = await authService.signIn(email, password);

        if (error) {
          log.error("Login failed: ", error.message);
          throw error;
        }

        if (data?.session) {
          // Update authentication state
          setSession(data.session);
          setIsAuthenticated(true);

          if (data.user?.mustChangePassword) {
            redirectToRequiredPasswordChange();
            return;
          }

          // Delay to ensure UI updates
          setTimeout(() => {
            if (showSuccessMessage) {
              message.success(t("auth.loginSuccess"));
            }

            authEventUtils.emitLoginSuccess();
          }, 150);
        }
      } catch (error: any) {
        log.error("Error during login process:", error.message);
        throw error;
      } finally {
        setIsLoading(false);
      }
    },
    []
  );

  // Register method
  const register = useCallback(
    async (
      email: string,
      password: string,
      inviteCode: string,
      username?: string
    ) => {
      setIsLoading(true);

      try {
        const { data, error } = await authService.signUp(
          email,
          password,
          inviteCode,
          true,
          username
        );

        if (error) {
          log.error("Registration failed: ", error.message);
          throw error;
        }

        if (data?.session) {
          setSession(data.session);
          setIsAuthenticated(true);

          setTimeout(() => {
            message.success(t("auth.registerSuccessAutoLogin"));

            // Emit register success event to close register modal
            authEventUtils.emitRegisterSuccess();
            // Emit login success event for permission fetching
            authEventUtils.emitLoginSuccess();
          }, 150);
        }
      } catch (error: any) {
        log.error("Error during registration process:", error.message);
        throw error;
      } finally {
        setIsLoading(false);
      }
    },
    []
  );

  // Logout method
  const logout = useCallback(async (options: { silent?: boolean } = {}) => {
    const { silent = false } = options;
    const scope = getSessionScope();

    try {
      setIsLoading(true);

      if (!silent) {
        // Call logout API
        await authService.signOut();
      }

      if (getSessionScope() !== scope) return;
      // Clear local session
      removeSessionFromStorage();
      setSession(null);
      setIsAuthenticated(false);

      queryClient.clear();
      if (!silent) {
        message.success(t("auth.logoutSuccess"));
      }

      // Emit logout event
      authEventUtils.emitLogout();
    } catch (error: any) {
      log.error("Logout failed:", error?.message || error);
      if (getSessionScope() !== scope) return;
      // Even if API call fails, clear local session
      removeSessionFromStorage();
      setSession(null);
      setIsAuthenticated(false);

      queryClient.clear();
      if (!silent) {
        message.error(t("auth.logoutFailed"));
      }
    } finally {
      setIsLoading(false);
    }
  }, []);

  // Revoke method
  const revoke = useCallback(async () => {
    try {
      setIsLoading(true);

      const { error } = await authService.revoke();
      if (error) throw new Error(error.message);

      clearLocalSession();
      message.success(t("auth.revokeSuccess"));
      queryClient.clear();

      authEventUtils.emitLogout();
    } catch (error: any) {
      log.error("Revoke failed:", error?.message || error);
      // Propagate the failure so callers never report a rejected deletion
      // as a successful one; the caller surfaces the failure message.
      throw error;
    } finally {
      setIsLoading(false);
    }
  }, [clearLocalSession]);

  return {
    // Authentication state
    isAuthenticated,
    isAuthChecking,
    isLoading,
    session,
    authServiceUnavailable,

    // Methods
    login,
    register,
    logout,
    clearLocalSession,
    revoke,
  };
}
