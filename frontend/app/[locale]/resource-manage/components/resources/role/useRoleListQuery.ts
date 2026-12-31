// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type Dispatch,
  type SetStateAction,
} from "react";

import {
  keepPreviousData,
  useQuery,
  useQueryClient,
  type UseQueryResult,
} from "@tanstack/react-query";
import { App } from "antd";
import { useTranslation } from "react-i18next";

import { roleLabelKey } from "@/lib/roles";
import {
  getPermissionCatalog,
  getRoleOptions,
  listRoles,
  type PermissionAction,
  type PermissionPage,
  type RoleSummary,
} from "@/services/roleService";

import type { RoleTagLabels } from "./UserPicker";
import {
  INITIAL_ROLE_LIST_PARAMS,
  isCustomRoleId,
  type RoleListParams,
} from "./roleConstants";
import { buildCatalogIndex, roleNameFor, type CatalogIndex } from "./roleUtils";

const NO_PAGES: PermissionPage[] = [];
const NO_ACTIONS: PermissionAction[] = [];
const NO_ROLES: RoleSummary[] = [];

/** Report a failed query once per error, as the imperative loader did. */
function useErrorToast(error: unknown, fallbackKey: string, raw = true) {
  const { message } = App.useApp();
  const { t } = useTranslation();
  const reported = useRef<unknown>(null);
  useEffect(() => {
    if (!error) {
      reported.current = null;
      return;
    }
    if (reported.current === error) return;
    reported.current = error;
    message.error(
      raw ? (error as Error)?.message || t(fallbackKey) : t(fallbackKey)
    );
  }, [error, fallbackKey, raw, message, t]);
}

export interface RoleListQuery {
  params: RoleListParams;
  setParams: Dispatch<SetStateAction<RoleListParams>>;
  search: string;
  setSearch: (value: string) => void;
  rolesQuery: UseQueryResult<{ data: RoleSummary[]; total: number }>;
  customCountQuery: UseQueryResult<number>;
  catalogQuery: UseQueryResult<{
    pages: PermissionPage[];
    actions: PermissionAction[];
  }>;
  roles: RoleSummary[];
  total: number;
  customCount: number;
  catalog: PermissionPage[];
  catalogActions: PermissionAction[];
  index: CatalogIndex;
  roleTags: RoleTagLabels;
  /** Show page 1; a page change fetches by itself, page 1 needs a refetch. */
  reloadFirstPage: () => Promise<void>;
  refreshRoleConsumers: () => void;
  runSearch: () => void;
  /** Clear the input and any applied keyword, returning to page 1. */
  clearSearch: () => void;
}

/** Server state of the role list: paging, filters, catalog and role options. */
export function useRoleListQuery(
  tenantId: string,
  onRolesChanged?: () => void
): RoleListQuery {
  const queryClient = useQueryClient();
  const { t } = useTranslation();
  const [params, setParams] = useState<RoleListParams>(
    INITIAL_ROLE_LIST_PARAMS
  );
  const [search, setSearchValue] = useState("");

  // Switching tenant restarts from the first page without keyword or type.
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setParams((previous) =>
      previous.page === 1 &&
      previous.keyword === "" &&
      previous.roleType === "all"
        ? previous
        : { ...previous, page: 1, keyword: "", roleType: "all" }
    );
  }, [tenantId]);

  const rolesQuery = useQuery({
    queryKey: ["roles", tenantId, params],
    queryFn: () =>
      listRoles(tenantId, {
        search: params.keyword || undefined,
        roleType: params.roleType,
        page: params.page,
        pageSize: params.pageSize,
        sortBy: params.sortBy,
        sortOrder: params.sortOrder,
      }),
    enabled: !!tenantId,
    placeholderData: keepPreviousData,
    retry: false,
  });
  const customCountQuery = useQuery({
    queryKey: ["roles", tenantId, "custom-count"],
    queryFn: async () =>
      (
        await listRoles(tenantId, {
          roleType: "custom",
          page: 1,
          pageSize: 1,
        })
      ).total ?? 0,
    enabled: !!tenantId,
    retry: false,
  });
  const catalogQuery = useQuery({
    queryKey: ["permission-catalog"],
    queryFn: getPermissionCatalog,
    staleTime: Infinity,
    retry: false,
  });
  const roleOptionsQuery = useQuery({
    queryKey: ["role-options", tenantId],
    queryFn: () => getRoleOptions(tenantId),
    enabled: !!tenantId,
    retry: false,
  });
  useErrorToast(rolesQuery.error, "tenantResources.roles.loadFailed");
  useErrorToast(catalogQuery.error, "tenantResources.roles.loadFailed", false);

  const roles = rolesQuery.data?.data ?? NO_ROLES;
  const catalog = catalogQuery.data?.pages ?? NO_PAGES;
  const roleOptions = roleOptionsQuery.data ?? NO_ROLES;
  const index = useMemo(() => buildCatalogIndex(catalog), [catalog]);

  const roleTags = useMemo<RoleTagLabels>(
    () => ({
      labelFor: (role, names) => {
        const key = roleLabelKey(role);
        return key ? t(key) : roleNameFor(role, names, roleOptions);
      },
      isCustom: isCustomRoleId,
    }),
    [t, roleOptions]
  );

  const refreshRoleConsumers = () => {
    // Keep cached filters and pages in sync, including tabs already visited.
    for (const key of ["users", "invitations"]) {
      void queryClient.invalidateQueries({
        queryKey: [key, tenantId],
        refetchType: "none",
      });
    }
    void queryClient.invalidateQueries({
      queryKey: ["tenant-api-keys", tenantId],
    });
    onRolesChanged?.();
  };

  const reloadFirstPage = async () => {
    if (params.page === 1) {
      await rolesQuery.refetch();
      return;
    }
    setParams((previous) => ({ ...previous, page: 1 }));
  };

  /** Enter restarts from page 1, with or without a changed keyword. */
  const runSearch = () => {
    if (search === params.keyword && params.page === 1) {
      void rolesQuery.refetch();
      return;
    }
    setParams((previous) => ({ ...previous, page: 1, keyword: search }));
  };

  /** The clear icon drops the applied keyword instead of only the input text. */
  const clearSearch = () => {
    setSearchValue("");
    setParams((previous) =>
      previous.keyword === "" && previous.page === 1
        ? previous
        : { ...previous, page: 1, keyword: "" }
    );
  };

  /** Emptying the box (for example with Backspace) behaves like its clear icon. */
  const setSearch = (value: string) => {
    if (value === "") {
      clearSearch();
      return;
    }
    setSearchValue(value);
  };

  return {
    params,
    setParams,
    search,
    setSearch,
    rolesQuery,
    customCountQuery,
    catalogQuery,
    roles,
    total: rolesQuery.data?.total ?? roles.length,
    customCount: customCountQuery.data ?? 0,
    catalog,
    catalogActions: catalogQuery.data?.actions ?? NO_ACTIONS,
    index,
    roleTags,
    reloadFirstPage,
    refreshRoleConsumers,
    runSearch,
    clearSearch,
  };
}
