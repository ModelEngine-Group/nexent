// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"use client";
import { isOperationsOnly, isSuperAdmin, isTenantAdmin } from "@/lib/roles";

import {
  useState,
  useEffect,
  useLayoutEffect,
  useCallback,
  useMemo,
  useContext,
} from "react";
import { useQuery } from "@tanstack/react-query";
import { useRouter, usePathname } from "next/navigation";
import { User, AuthInfoResponse, AuthorizationContextType } from "@/types/auth";

import { authService } from "@/services/authService";
import { authEvents, authzEventUtils } from "@/lib/authEvents";
import { AUTH_EVENTS } from "@/const/auth";
import { OPS_PAGES } from "@/const/navigationPages";
import { getEffectiveRoutePath } from "@/lib/auth";
import { useDeployment } from "@/components/providers/deploymentProvider";
import { filterEmptyTabRoutes } from "@/lib/resourceTabs";
import {
  redirectToRequiredPasswordChange,
  REQUIRED_PASSWORD_CHANGE_PATH,
} from "@/lib/passwordChange";
import { resolveAccessibleRoutes } from "@/lib/navigationPages";
import log from "@/lib/logger";
import { checkSessionValid } from "@/lib/session";
import { useGroupList } from "@/hooks/group/useGroupList";
import { NotFoundRouteContext } from "@/lib/notFoundRoute";

/**
 * Custom hook for authorization management
 * Handles user permissions, accessible routes, and React Query caching
 */
export function useAuthorization(): AuthorizationContextType {
  const router = useRouter();
  const pathname = usePathname();
  const isNotFound = useContext(NotFoundRouteContext);
  const { enableInvitation, enableAidpKnowledge, isSpeedMode } =
    useDeployment();

  // Authorization state
  const [user, setUser] = useState<User | null>(null);
  const [groupIds, setGroupIds] = useState<number[]>([]);
  const [permissions, setPermissions] = useState<string[]>([]);
  const [accessibleRoutes, setAccessibleRoutes] = useState<string[]>([]);
  const [lastCheckedPath, setLastCheckedPath] = useState<string | null>(null);
  const [isAuthzReady, setIsAuthzReady] = useState(false);

  // Authz prompt modal state
  const [isAuthzPromptModalOpen, setIsAuthzPromptModalOpen] = useState(false);

  // Query for current user authorization info
  const {
    isFetching: isLoading,
    error,
    refetch,
  } = useQuery({
    queryKey: ["currentUserInfo"],
    queryFn: async (): Promise<AuthInfoResponse> => {
      const result = await authService.getCurrentUserInfo();
      if (
        !result?.user ||
        !Array.isArray(result.user.permissions) ||
        !Array.isArray(result.user.accessiblePages) ||
        !result.user.accessiblePages.every(
          (pageId) => typeof pageId === "string"
        )
      ) {
        throw new Error("Invalid authorization response");
      }
      return result;
    },
    enabled: false,
    staleTime: 5 * 60 * 1000,
    gcTime: 10 * 60 * 1000,
    // Prevent unnecessary refetches when disabled
    refetchInterval: false,
    refetchOnWindowFocus: false,
    refetchOnMount: false,
    refetchOnReconnect: false,
  });

  // Apply authorization data to state
  const applyAuthzData = useCallback(
    (data: AuthInfoResponse) => {
      const { user: userData } = data;
      if (!userData) {
        log.warn("No user data in authorization response");
        return false;
      }

      const { permissions, accessiblePages, groupIds, ...userInfo } = userData;
      if (!permissions || !accessiblePages) {
        log.warn("Missing permissions or accessiblePages", {
          hasPermissions: !!permissions,
          hasAccessiblePages: !!accessiblePages,
        });
        return false;
      }

      const accessibleRoutes = filterEmptyTabRoutes(
        resolveAccessibleRoutes(accessiblePages),
        (code) => permissions.includes(code),
        {
          enableInvitation,
          enableAidpKnowledge,
          isSpeedMode,
          tenantAdmin: isTenantAdmin(userInfo),
          ownTenant: true,
          hiddenTabs: userInfo.hiddenTabs,
        }
      );
      setUser(userInfo as User);
      setGroupIds(groupIds);
      setPermissions(permissions);
      setAccessibleRoutes(accessibleRoutes);
      setIsAuthzReady(true);

      authzEventUtils.emitPermissionsReady({
        ...userInfo,
        permissions,
        accessibleRoutes,
      });

      return true;
    },
    [enableInvitation, enableAidpKnowledge, isSpeedMode]
  );

  // Clear authorization data from state
  const clearAuthzData = useCallback(() => {
    setUser(null);
    setGroupIds([]);
    setPermissions([]);
    setAccessibleRoutes([]);
    setIsAuthzReady(false);
  }, []);

  // Fetch authorization data
  const fetchAuthzData = useCallback(() => {
    return refetch()
      .then((result) => {
        if (result.data && (result.status === "success" || result.isSuccess)) {
          applyAuthzData(result.data);
        }
        return result;
      })
      .catch((err) => {
        log.error("Failed to fetch authorization data:", err);
      });
  }, [refetch, applyAuthzData]);

  // Initialize authorization on mount
  useEffect(() => {
    // On page refresh, if there is a valid session in storage,
    // proactively load authorization info so that user/permissions are ready.
    if (checkSessionValid()) {
      log.info(
        "Valid session detected on mount, fetching authorization info..."
      );
      fetchAuthzData();
    }
  }, [fetchAuthzData]);

  // Listen for authentication events
  useEffect(() => {
    // Handle login success - fetch authorization data
    const handleLoginSuccess = () => {
      log.info("Login success: fetching authorization info...");
      fetchAuthzData();
    };

    // Handle logout - clear authorization data
    const handleLogout = () => {
      log.info("User logged out: clearing authorization data...");
      clearAuthzData();
    };

    // Handle session expired - clear authorization data
    const handleSessionExpired = () => {
      log.info("Session expired: clearing authorization data...");
      clearAuthzData();
    };

    const cleanupLogin = authEvents.on(
      AUTH_EVENTS.LOGIN_SUCCESS,
      handleLoginSuccess
    );
    const cleanupLogout = authEvents.on(AUTH_EVENTS.LOGOUT, handleLogout);
    const cleanupSessionExpired = authEvents.on(
      AUTH_EVENTS.SESSION_EXPIRED,
      handleSessionExpired
    );

    return () => {
      cleanupLogin();
      cleanupLogout();
      cleanupSessionExpired();
    };
  }, [fetchAuthzData, clearAuthzData]);

  // Authz prompt modal control functions
  const openAuthzPromptModal = useCallback(
    () => setIsAuthzPromptModalOpen(true),
    []
  );
  const closeAuthzPromptModal = useCallback(
    () => setIsAuthzPromptModalOpen(false),
    []
  );

  // Check if current route has access
  const cleanPath = getEffectiveRoutePath(pathname);

  // Share pages are always accessible to any logged-in user (covers /share/...).
  const isSharePage =
    !isOperationsOnly(user) && cleanPath.startsWith("/share/");

  // Personal profile is a self-service page available to every signed-in role.
  const isUserProfilePage = cleanPath === "/users";
  const isSystemConfigAlias =
    cleanPath === "/system-config" &&
    accessibleRoutes.includes(OPS_PAGES.configuration.path);
  const isSystemConfigRoute =
    cleanPath === OPS_PAGES.configuration.path || isSystemConfigAlias;

  // Support prefix matching so nested routes such as /evaluation/{id} are
  // covered by /evaluation.
  const isWithinAccessiblePrefix = accessibleRoutes.some(
    (route) =>
      route !== "/" &&
      !(
        route === "/knowledges" && cleanPath.startsWith("/knowledges/ontology")
      ) &&
      cleanPath.startsWith(route + "/")
  );

  const hasRouteAccess =
    cleanPath === "/" ||
    isSharePage ||
    isUserProfilePage ||
    isSystemConfigAlias ||
    accessibleRoutes.includes(cleanPath) ||
    isWithinAccessiblePrefix;
  const hasAccess =
    hasRouteAccess && (!isSystemConfigRoute || isSuperAdmin(user));

  // Route guard
  useLayoutEffect(() => {
    if (user?.mustChangePassword) {
      redirectToRequiredPasswordChange();
      return;
    }
    if (cleanPath === REQUIRED_PASSWORD_CHANGE_PATH) return;
    if (isNotFound) {
      setIsAuthzPromptModalOpen(false);
      return;
    }
    if (isOperationsOnly(user) && cleanPath === "/") {
      router.replace(OPS_PAGES.dashboard.path);
      return;
    }
    if (isSharePage) {
      return;
    }

    if (
      isLoading ||
      !user ||
      accessibleRoutes.length === 0 ||
      pathname === lastCheckedPath
    ) {
      return;
    }

    if (!hasAccess) {
      log.warn("Access denied to route:", {
        pathname: cleanPath,
        accessibleRoutes,
      });
      const redirect = setTimeout(() => {
        if (user) {
          openAuthzPromptModal();
        }
        router.replace("/");
      }, 0);
      return () => clearTimeout(redirect);
    }

    setTimeout(() => setLastCheckedPath(pathname), 0);
  }, [
    pathname,
    isNotFound,
    isLoading,
    user,
    accessibleRoutes,
    lastCheckedPath,
    hasAccess,
    cleanPath,
    isSharePage,
    router,
    openAuthzPromptModal,
  ]);

  // Permission checking utilities
  const hasPermission = useCallback(
    (permission: string): boolean => {
      return permissions.includes(permission);
    },
    [permissions]
  );

  const hasAnyPermission = useCallback(
    (requiredPermissions: string[]): boolean => {
      return requiredPermissions.some((p) => permissions.includes(p));
    },
    [permissions]
  );

  const canAccessRoute = useCallback(
    (route: string): boolean => {
      if (
        route === OPS_PAGES.configuration.path ||
        route === "/system-config"
      ) {
        return (
          accessibleRoutes.includes(OPS_PAGES.configuration.path) &&
          isSuperAdmin(user)
        );
      }
      return accessibleRoutes.includes(route);
    },
    [accessibleRoutes, user]
  );

  // Internal group list query - fetches all groups for the user's tenant
  const { data: allGroupsData } = useGroupList(
    isOperationsOnly(user) || user?.mustChangePassword
      ? null
      : (user?.tenantId ?? null)
  );
  const allGroupIds = useMemo(
    () => allGroupsData?.groups.map((g) => g.group_id) ?? [],
    [allGroupsData]
  );

  const getAccessibleGroupIds = useCallback((): number[] => {
    const canSelectAllGroups = isTenantAdmin(user);
    return canSelectAllGroups
      ? allGroupIds
      : allGroupIds.filter((id) => groupIds.includes(id));
  }, [allGroupIds, groupIds, user]);

  return {
    user,
    groupIds,
    permissions,
    accessibleRoutes,
    isLoading,
    error: error as Error | null,
    // Background permission refreshes retain the established route access.
    isAuthorized: !!user && hasAccess,
    isAuthzReady,
    refetch: fetchAuthzData,
    hasPermission,
    hasAnyPermission,
    canAccessRoute,
    getAccessibleGroupIds,
    isAuthzPromptModalOpen,
    openAuthzPromptModal,
    closeAuthzPromptModal,
  };
}
