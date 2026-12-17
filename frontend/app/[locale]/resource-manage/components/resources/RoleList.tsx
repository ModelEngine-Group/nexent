// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import React, { useEffect, useMemo, useState } from "react";
import {
  App,
  Button,
  Checkbox,
  Drawer,
  Input,
  Pagination,
  Popover,
  Spin,
  Steps,
  Table,
  Tag,
  Tooltip,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import { QuestionCircleOutlined, ReloadOutlined } from "@ant-design/icons";
import {
  Copy,
  Edit,
  Plus,
  EyeOff,
  Search,
  Settings,
  Trash2,
  UserMinus,
  UserPlus,
  X,
} from "lucide-react";
import dayjs from "dayjs";
import { useTranslation } from "react-i18next";
import ResizableTableHeader from "@/components/table/ResizableTableHeader";
import {
  createRole,
  deleteRole,
  bindRoleUsers,
  getPermissionCatalog,
  getRoleDetail,
  getRoleOptions,
  getRoleUsers,
  listRoles,
  unbindRoleUser,
  updateRole,
  type PermissionAction,
  type PermissionPage,
  type PermissionPoint,
  type PermissionResource,
  type RoleDetail,
  type RoleSummary,
  type RoleUser,
} from "@/services/roleService";
import { listUsers, type User } from "@/services/userService";
import { useGroupTree } from "@/hooks/group/useGroupTree";
import { buildDisplayNameMap } from "@/hooks/group/groupDisplay";
import { roleLabelKey } from "@/lib/roles";
import { getManagementTabs, getRepositoryTabAccess } from "@/lib/resourceTabs";
import { isTenantAdmin } from "@/lib/roles";
import { useDeployment } from "@/components/providers/deploymentProvider";

interface RoleListProps {
  tenantId: string;
  readOnly?: boolean;
  onRolesChanged?: () => void;
}

const MAX_CUSTOM_ROLES = 50;
const FIXED_PREVIEW_MENU_KEYS = [
  "workbench",
  "agent-chat",
  "auto-task",
] as const;
const FIXED_PREVIEW_LABELS: Record<
  (typeof FIXED_PREVIEW_MENU_KEYS)[number],
  { zh: string; en: string }
> = {
  workbench: { zh: "工作台", en: "Workbench" },
  "agent-chat": { zh: "智能体对话", en: "Agent Chat" },
  "auto-task": { zh: "自动任务", en: "Auto Task" },
};

type MatrixRow =
  | { key: string; kind: "menu"; page: PermissionPage }
  | {
      key: string;
      kind: "resource";
      page: PermissionPage;
      resource: PermissionResource;
    };

const ROLE_COLUMN_KEYS = [
  "role_name",
  "description",
  "type",
  "user_count",
  "create_time",
  "update_time",
  "actions",
] as const;
type RoleColumnKey = (typeof ROLE_COLUMN_KEYS)[number];
const DEFAULT_ROLE_COLUMNS: RoleColumnKey[] = [...ROLE_COLUMN_KEYS];
const REQUIRED_ROLE_COLUMNS: RoleColumnKey[] = ["role_name"];
const ROLE_COLUMN_LABEL_KEYS: Record<RoleColumnKey, string> = {
  role_name: "tenantResources.roles.roleName",
  description: "tenantResources.roles.description",
  type: "tenantResources.roles.type",
  user_count: "tenantResources.roles.memberCountShort",
  create_time: "tenantResources.roles.createTime",
  update_time: "tenantResources.roles.updateTime",
  actions: "common.actions",
};
const INITIAL_COLUMN_WIDTHS: Record<RoleColumnKey, number> = {
  role_name: 180,
  description: 220,
  type: 100,
  user_count: 90,
  create_time: 150,
  update_time: 150,
  actions: 110,
};

function pointAction(code: string): string {
  const index = code.indexOf(":");
  return index >= 0 ? code.slice(index + 1) : code;
}

const BUILTIN_NAME_KEYS: Record<string, string> = {
  ADMIN: "tenantResources.roles.builtin.admin",
  DEV: "tenantResources.roles.builtin.dev",
  USER: "tenantResources.roles.builtin.user",
  OPS: "tenantResources.roles.builtin.ops",
};

function displayRoleName(
  role: RoleSummary,
  t: (key: string) => string
): string {
  if (!role.is_builtin) return role.role_name;
  const key = BUILTIN_NAME_KEYS[role.role_id];
  return key ? t(key) : role.role_name;
}

function formatRoleTimestamp(value: string | undefined): string {
  if (!value) return "-";
  const parsed = dayjs(value);
  return parsed.isValid() ? parsed.format("YYYY-MM-DD HH:mm") : value;
}

function roleNameFor(
  role: string,
  names: Record<string, string> | undefined,
  roleOptions: RoleSummary[]
): string {
  const builtinKey = roleLabelKey(role);
  if (builtinKey) return builtinKey;
  return (
    names?.[role] ??
    roleOptions.find((option) => option.role_id === role)?.role_name ??
    role
  );
}

function localizeError(message: string, t: (key: string) => string): string {
  const known: Record<string, string> = {
    "A user must keep at least one role": "tenantResources.roles.lastRole",
    "Role name is required": "tenantResources.roles.nameRequired",
    "Role name is too long": "tenantResources.roles.nameTooLong",
    "Role name contains invalid characters":
      "tenantResources.roles.nameInvalid",
    "Role name already exists": "tenantResources.roles.nameExists",
    "Custom role limit reached": "tenantResources.roles.limitReached",
    "Role is in use and cannot be deleted": "tenantResources.roles.inUse",
    "Built-in roles cannot be deleted": "tenantResources.roles.builtinLocked",
    "Built-in roles cannot be edited": "tenantResources.roles.builtinLocked",
    "Users must belong to the tenant":
      "tenantResources.roles.userTenantMismatch",
  };
  const key = known[message];
  return key ? t(key) : message;
}

export default function RoleList({
  tenantId,
  readOnly = false,
  onRolesChanged,
}: RoleListProps) {
  const queryClient = useQueryClient();
  const { t, i18n } = useTranslation();
  const { message, modal } = App.useApp();
  const { enableAidpKnowledge, enableInvitation, isSpeedMode } =
    useDeployment();
  const isEn = i18n.language === "en";

  const [roles, setRoles] = useState<RoleSummary[]>([]);
  const [catalog, setCatalog] = useState<PermissionPage[]>([]);
  const [catalogActions, setCatalogActions] = useState<PermissionAction[]>([]);
  const [roleOptions, setRoleOptions] = useState<RoleSummary[]>([]);
  const [customCount, setCustomCount] = useState(0);
  const [loading, setLoading] = useState(false);
  const [search, setSearch] = useState("");
  const [keyword, setKeyword] = useState("");
  const [roleType, setRoleType] = useState<"all" | "builtin" | "custom">("all");
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);
  const [pageSize, setPageSize] = useState(10);
  const [sortBy, setSortBy] = useState<
    "user_count" | "create_time" | "update_time" | undefined
  >(undefined);
  const [sortOrder, setSortOrder] = useState<"asc" | "desc">("asc");
  const [visibleColumns, setVisibleColumns] =
    useState<RoleColumnKey[]>(DEFAULT_ROLE_COLUMNS);
  const [columnWidths, setColumnWidths] = useState<
    Record<RoleColumnKey, number>
  >(INITIAL_COLUMN_WIDTHS);

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [drawerMode, setDrawerMode] = useState<"create" | "edit" | "view">(
    "create"
  );
  const [createStep, setCreateStep] = useState(0);
  const [detail, setDetail] = useState<RoleDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [draftName, setDraftName] = useState("");
  const [draftDescription, setDraftDescription] = useState("");
  const [draftPermissions, setDraftPermissions] = useState<Set<string>>(
    new Set()
  );
  const [draftMenus, setDraftMenus] = useState<Set<string>>(new Set());
  const [draftHiddenTabs, setDraftHiddenTabs] = useState<Set<string>>(
    new Set()
  );
  const [saving, setSaving] = useState(false);

  const [userSearch, setUserSearch] = useState("");
  const [userPage, setUserPage] = useState(1);
  const [userKeyword, setUserKeyword] = useState("");
  const [userGroupIds, setUserGroupIds] = useState<number[]>([]);
  const [selectedUserIds, setSelectedUserIds] = useState<string[]>([]);

  const [membersOpen, setMembersOpen] = useState(false);
  const [memberGroupIds, setMemberGroupIds] = useState<number[]>([]);
  const [memberPage, setMemberPage] = useState(1);
  const [memberPageSize, setMemberPageSize] = useState(10);
  const [memberRole, setMemberRole] = useState<RoleSummary | null>(null);
  const [unbindingUserId, setUnbindingUserId] = useState<string | null>(null);

  const [bindOpen, setBindOpen] = useState(false);
  const [bindRole, setBindRole] = useState<RoleSummary | null>(null);
  const [binding, setBinding] = useState(false);

  const pickingUsers =
    bindOpen || (drawerOpen && drawerMode === "create" && createStep === 1);
  const { flat: groups, isError: groupLoadFailed } = useGroupTree(tenantId, {
    enabled: pickingUsers || membersOpen,
  });
  const groupNames = useMemo(() => buildDisplayNameMap(groups), [groups]);
  const candidates = useQuery({
    queryKey: [
      "users",
      tenantId,
      "role-picker",
      userPage,
      userKeyword,
      userGroupIds,
    ],
    enabled: pickingUsers,
    queryFn: () =>
      listUsers(tenantId, userPage, 10, {
        search: userKeyword,
        groupIds: userGroupIds,
      }),
    refetchOnMount: "always",
    gcTime: 0,
  });
  const members = useQuery({
    queryKey: [
      "role-members",
      tenantId,
      memberRole?.role_id,
      memberPage,
      memberPageSize,
      memberGroupIds,
    ],
    enabled: membersOpen && !!memberRole,
    queryFn: () =>
      getRoleUsers(
        memberRole!.role_id,
        tenantId,
        memberPage,
        memberPageSize,
        memberGroupIds
      ),
    gcTime: 0,
  });
  const memberRows = members.data?.data ?? [];
  const memberTotal = members.data?.total ?? 0;

  const actionLabels = useMemo(() => {
    const labels: Record<string, { zh: string; en: string }> = {};
    catalogActions.forEach((action) => {
      labels[action.code] = { zh: action.name_zh, en: action.name_en };
    });
    return labels;
  }, [catalogActions]);

  const displayCatalog = useMemo(
    () =>
      catalog
        .map((pageDef) => ({
          ...pageDef,
          resources: pageDef.resources.filter((resource) => {
            if (resource.key === "kb") return !enableAidpKnowledge;
            if (resource.key === "aidp_kb" || resource.key === "aidp_ontology")
              return enableAidpKnowledge;
            return true;
          }),
        }))
        .filter((pageDef) => pageDef.resources.length > 0),
    [catalog, enableAidpKnowledge]
  );

  const pageByResourceKey = useMemo(() => {
    const map = new Map<string, PermissionPage>();
    displayCatalog.forEach((pageDef) =>
      pageDef.resources.forEach((resource) => map.set(resource.key, pageDef))
    );
    return map;
  }, [displayCatalog]);

  const pointByCode = useMemo(() => {
    const map = new Map<string, PermissionPoint>();
    displayCatalog.forEach((pageDef) =>
      pageDef.resources.forEach((resource) =>
        resource.points.forEach((point) => map.set(point.code, point))
      )
    );
    return map;
  }, [displayCatalog]);

  // Add hard prerequisites transitively. Unknown points (for example AIDP
  // points when AIDP is disabled) are ignored because they are not selectable.
  const withDependencies = (source: Set<string>) => {
    let changed = true;
    while (changed) {
      changed = false;
      [...source].forEach((code) => {
        const point = pointByCode.get(code);
        point?.requires?.forEach((dependency) => {
          if (pointByCode.has(dependency) && !source.has(dependency)) {
            source.add(dependency);
            changed = true;
          }
        });
      });
    }
    return source;
  };

  const pageHasMenuPoint = (
    pageDef: PermissionPage,
    permissions: Set<string>
  ) =>
    pageDef.resources.some((resource) =>
      [...permissions].some(
        (permission) =>
          permission.startsWith(`${resource.key}:`) &&
          !permission.endsWith(":use")
      )
    );

  const matrixRows = useMemo<MatrixRow[]>(() => {
    const rows: MatrixRow[] = [];
    displayCatalog.forEach((pageDef) => {
      rows.push({ key: `menu:${pageDef.key}`, kind: "menu", page: pageDef });
      if (pageDef.resources.length > 1) {
        pageDef.resources.forEach((resource) =>
          rows.push({
            key: `resource:${pageDef.key}:${resource.key}`,
            kind: "resource",
            page: pageDef,
            resource,
          })
        );
      }
    });
    return rows;
  }, [displayCatalog]);

  const fixedRoutes = useMemo(
    () =>
      displayCatalog
        .filter((pageDef) => pageDef.fixed)
        .map((pageDef) => pageDef.route),
    [displayCatalog]
  );

  const fetchRoles = async (
    nextPage = page,
    nextType = roleType,
    nextKeyword = keyword,
    nextSortBy = sortBy,
    nextSortOrder = sortOrder,
    nextPageSize = pageSize
  ) => {
    setLoading(true);
    try {
      const result = await listRoles(tenantId, {
        search: nextKeyword || undefined,
        roleType: nextType,
        page: nextPage,
        pageSize: nextPageSize,
        sortBy: nextSortBy,
        sortOrder: nextSortOrder,
      });
      setRoles(result.data);
      setTotal(result.total ?? result.data.length);
      setPage(nextPage);
    } catch (error) {
      message.error(
        (error as Error)?.message || t("tenantResources.roles.loadFailed")
      );
    } finally {
      setLoading(false);
    }
  };

  const fetchCustomCount = async () => {
    try {
      const result = await listRoles(tenantId, {
        roleType: "custom",
        page: 1,
        pageSize: 1,
      });
      setCustomCount(result.total ?? 0);
    } catch {
      setCustomCount(0);
    }
  };

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    fetchRoles(1, "all", "");
    fetchCustomCount();
    getPermissionCatalog()
      .then((payload) => {
        setCatalog(payload.pages);
        setCatalogActions(payload.actions);
      })
      .catch(() => {
        message.error(t("tenantResources.roles.loadFailed"));
        setCatalog([]);
        setCatalogActions([]);
      });
    getRoleOptions(tenantId)
      .then(setRoleOptions)
      .catch(() => setRoleOptions([]));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tenantId]);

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

  const menuEnabled = (pageDef: PermissionPage) =>
    pageDef.fixed || draftMenus.has(pageDef.route);

  const editable =
    !readOnly &&
    (drawerMode === "create" ||
      (drawerMode === "edit" && detail !== null && !detail.is_builtin));

  const resetPicker = () => {
    setSelectedUserIds([]);
    setUserSearch("");
    setUserKeyword("");
    setUserGroupIds([]);
    setUserPage(1);
  };

  const resetDraft = () => {
    setDraftName("");
    setDraftDescription("");
    setDraftPermissions(new Set());
    setDraftMenus(new Set());
    setDraftHiddenTabs(new Set());
    resetPicker();
  };

  const openDetail = async (
    role: RoleSummary,
    mode: "view" | "edit" = "view"
  ) => {
    setDrawerMode(mode);
    setDrawerOpen(true);
    setCreateStep(0);
    setDetail(null);
    setDetailLoading(true);
    setDraftName(displayRoleName(role, t));
    setDraftDescription(role.description || "");
    setDraftPermissions(new Set());
    setDraftMenus(new Set());
    setDraftHiddenTabs(new Set());
    try {
      const data = await getRoleDetail(role.role_id, tenantId);
      setDetail(data);
      setDraftName(data.is_builtin ? displayRoleName(data, t) : data.role_name);
      setDraftDescription(data.description || "");
      const permissions =
        mode === "edit" && !data.is_builtin
          ? withDependencies(new Set(data.permissions))
          : new Set(data.permissions);
      setDraftPermissions(permissions);
      // Saved menus include the administrator's explicit visibility choices.
      setDraftMenus(new Set(data.menus));
      setDraftHiddenTabs(new Set(data.hidden_tabs));
    } catch (error) {
      message.error(
        (error as Error)?.message || t("tenantResources.roles.loadFailed")
      );
      setDrawerOpen(false);
    } finally {
      setDetailLoading(false);
    }
  };

  const openEdit = (role: RoleSummary) => {
    if (role.is_builtin) {
      void openDetail(role, "view");
      return;
    }
    void openDetail(role, "edit");
  };

  const startCreate = (copyFrom?: RoleDetail) => {
    if (readOnly) return;
    setDrawerMode("create");
    setDrawerOpen(true);
    setCreateStep(0);
    resetDraft();
    // A copy is a new role. Built-in status and members stay on the source.
    setDetail(null);
    if (copyFrom) {
      const baseName = copyFrom.is_builtin
        ? displayRoleName(copyFrom, t)
        : copyFrom.role_name;
      setDraftName(`${baseName} - ${t("tenantResources.roles.copySuffix")}`);
      setDraftDescription(copyFrom.description || "");
      const permissions = withDependencies(new Set(copyFrom.permissions));
      setDraftPermissions(permissions);
      const menus = new Set(copyFrom.menus);
      // The same permission-to-menu derivation runs for copied roles, so a
      // copied role starts with every page its permission points can open.
      displayCatalog.forEach((pageDef) => {
        if (pageHasMenuPoint(pageDef, permissions)) {
          menus.add(pageDef.route);
        }
      });
      setDraftMenus(menus);
      setDraftHiddenTabs(new Set(copyFrom.hidden_tabs));
    }
  };

  const closeDrawer = () => {
    setDrawerOpen(false);
    setCreateStep(0);
    setDetail(null);
  };

  const togglePermission = (code: string, checked: boolean) => {
    const before = new Set(draftPermissions);
    const next = new Set(before);
    if (checked) next.add(code);
    else next.delete(code);
    if (checked) withDependencies(next);
    const added = [...next].filter((item) => !before.has(item));
    setDraftPermissions(next);

    // Menus follow the permission points that open a page (model:use is a
    // capability only). Dependencies added above get their own menus too,
    // The preview can independently hide a page or any of its tabs.
    setDraftMenus((prev) => {
      const menus = new Set(prev);
      if (checked) {
        added.forEach((item) => {
          if (item.endsWith(":use")) return;
          const pageDef = pageByResourceKey.get(
            item.slice(0, item.indexOf(":"))
          );
          if (pageDef && !pageDef.fixed && !pageHasMenuPoint(pageDef, before)) {
            menus.add(pageDef.route);
          }
        });
      } else {
        const pageDef = pageByResourceKey.get(code.slice(0, code.indexOf(":")));
        if (pageDef && !pageDef.fixed && !pageHasMenuPoint(pageDef, next)) {
          menus.delete(pageDef.route);
        }
      }
      return menus;
    });
  };

  const toggleMenu = (pageDef: PermissionPage, checked: boolean) => {
    setDraftMenus((prev) => {
      const next = new Set(prev);
      if (checked) next.add(pageDef.route);
      else next.delete(pageDef.route);
      return next;
    });
  };

  const setTabHidden = (id: string, hidden: boolean) => {
    setDraftHiddenTabs((prev) => {
      const next = new Set(prev);
      if (hidden) next.add(id);
      else next.delete(id);
      return next;
    });
  };

  const persistRole = async (name: string) => {
    setSaving(true);
    try {
      const menus = new Set([...draftMenus, ...fixedRoutes]);
      if (drawerMode === "create") {
        await createRole({
          tenant_id: tenantId,
          role_name: name,
          description: draftDescription.trim() || undefined,
          permissions: [...draftPermissions],
          menus: [...menus],
          hidden_tabs: [...draftHiddenTabs],
          user_ids: selectedUserIds,
        });
        refreshRoleConsumers();
        message.success(t("tenantResources.roles.created"));
        closeDrawer();
        await Promise.all([fetchRoles(1), fetchCustomCount()]);
      } else if (detail) {
        await updateRole(detail.role_id, {
          tenant_id: tenantId,
          role_name: name,
          description: draftDescription.trim(),
          permissions: [...draftPermissions],
          menus: [...menus],
          hidden_tabs: [...draftHiddenTabs],
        });
        refreshRoleConsumers();
        message.success(t("tenantResources.roles.saved"));
        closeDrawer();
        await fetchRoles();
      }
    } catch (error) {
      const text = (error as Error)?.message || "";
      message.error(localizeError(text, t));
    } finally {
      setSaving(false);
    }
  };

  const save = async () => {
    if (!catalog.length) {
      message.error(t("tenantResources.roles.loadFailed"));
      return;
    }
    const name = draftName.trim();
    if (!name) {
      message.error(t("tenantResources.roles.nameRequired"));
      return;
    }
    if (/[\u0000-\u001f<>]/.test(name)) {
      message.error(t("tenantResources.roles.nameInvalid"));
      return;
    }
    // Dependencies are auto-added when a point is checked. If the user later
    // removes one, keep their edit but warn before saving an incomplete role.
    const missing = [
      ...new Set(
        [...draftPermissions].flatMap((code) =>
          (pointByCode.get(code)?.requires ?? []).filter(
            (dependency) =>
              pointByCode.has(dependency) && !draftPermissions.has(dependency)
          )
        )
      ),
    ];
    if (missing.length > 0) {
      modal.confirm({
        title: t("tenantResources.roles.dependencyTitle"),
        content: t("tenantResources.roles.missingDependencies", {
          dependencies: missing.join("、"),
        }),
        okText: t("tenantResources.roles.saveAnyway"),
        cancelText: t("common.cancel"),
        onOk: () => persistRole(name),
      });
      return;
    }
    await persistRole(name);
  };

  const removeRole = (role: RoleSummary) => {
    modal.confirm({
      title: t("tenantResources.roles.deleteTitle"),
      content: t("tenantResources.roles.deleteConfirm", {
        name: displayRoleName(role, t),
      }),
      okText: t("common.confirm"),
      cancelText: t("common.cancel"),
      onOk: async () => {
        try {
          await deleteRole(role.role_id, tenantId);
          refreshRoleConsumers();
          message.success(t("tenantResources.roles.deleted"));
          await Promise.all([fetchRoles(), fetchCustomCount()]);
        } catch (error) {
          const reason = (error as Error)?.message || "";
          message.error(localizeError(reason, t));
          if (reason === "Role is in use and cannot be deleted") {
            openMembers(role);
          }
        }
      },
    });
  };

  const openMembers = (role: RoleSummary) => {
    setMemberPage(1);
    setMemberGroupIds([]);
    setMemberRole(role);
    setMembersOpen(true);
  };

  const openBind = (role: RoleSummary) => {
    resetPicker();
    setBindRole(role);
    setBindOpen(true);
  };

  const bindSelectedUsers = async () => {
    if (!bindRole || selectedUserIds.length === 0) return;
    setBinding(true);
    try {
      const result = await bindRoleUsers(
        bindRole.role_id,
        tenantId,
        selectedUserIds
      );
      refreshRoleConsumers();
      if (result.failed.length > 0) {
        message.warning(
          t("tenantResources.roles.bindPartial", {
            failed: result.failed.length,
          })
        );
      } else {
        message.success(t("tenantResources.roles.bindSuccess"));
      }
      setSelectedUserIds([]);
      setBindOpen(false);
      openMembers(bindRole);
      await fetchRoles();
    } catch (error) {
      message.error(
        (error as Error)?.message || t("tenantResources.roles.loadFailed")
      );
    } finally {
      setBinding(false);
    }
  };

  const unbindMember = async (row: RoleUser) => {
    if (!memberRole) return;
    setUnbindingUserId(row.user_id);
    try {
      await unbindRoleUser(memberRole.role_id, tenantId, row.user_id);
      refreshRoleConsumers();
      message.success(t("tenantResources.roles.unbindSuccess"));
      setDetail((current) =>
        current?.role_id === memberRole.role_id
          ? { ...current, user_count: Math.max(0, current.user_count - 1) }
          : current
      );
      if (memberRows.length === 1 && memberPage > 1) {
        setMemberPage(memberPage - 1);
      }
      await Promise.all([
        fetchRoles(),
        queryClient.invalidateQueries({
          queryKey: ["role-members", tenantId, memberRole.role_id],
        }),
      ]);
    } catch (error) {
      message.error(
        localizeError((error as Error)?.message || "", t) ||
          t("tenantResources.roles.loadFailed")
      );
    } finally {
      setUnbindingUserId(null);
    }
  };

  const canCopy = (role: RoleSummary) =>
    !readOnly &&
    (!role.is_builtin || role.role_id === "DEV" || role.role_id === "USER");
  const canEditRole = (role: RoleSummary) => !readOnly && !role.is_builtin;
  const canDeleteRole = (role: RoleSummary) => !readOnly && !role.is_builtin;

  const copyRole = async (role: RoleSummary) => {
    if (!canCopy(role)) return;
    try {
      const data = await getRoleDetail(role.role_id, tenantId);
      startCreate(data);
    } catch (error) {
      message.error(
        (error as Error)?.message || t("tenantResources.roles.loadFailed")
      );
    }
  };

  const renderRoleActions = (role: RoleSummary) => {
    const actions = [];
    if (canEditRole(role)) {
      actions.push(
        <Tooltip key="bind" title={t("tenantResources.roles.bindUsers")}>
          <Button
            type="text"
            size="small"
            aria-label={t("tenantResources.roles.bindUsers")}
            icon={<UserPlus className="h-4 w-4" />}
            onClick={() => openBind(role)}
          />
        </Tooltip>
      );
    }
    if (canEditRole(role)) {
      actions.push(
        <Tooltip key="edit" title={t("common.edit")}>
          <Button
            type="text"
            size="small"
            aria-label={t("common.edit")}
            icon={<Edit className="h-4 w-4" />}
            onClick={() => openEdit(role)}
          />
        </Tooltip>
      );
    }
    if (canCopy(role)) {
      actions.push(
        <Tooltip key="copy" title={t("tenantResources.roles.copy")}>
          <Button
            type="text"
            size="small"
            aria-label={t("tenantResources.roles.copy")}
            icon={<Copy className="h-4 w-4" />}
            onClick={() => void copyRole(role)}
          />
        </Tooltip>
      );
    }
    if (canDeleteRole(role)) {
      actions.push(
        <Tooltip key="delete" title={t("common.delete")}>
          <Button
            type="text"
            size="small"
            aria-label={t("common.delete")}
            icon={<Trash2 className="h-4 w-4" />}
            onClick={() => removeRole(role)}
          />
        </Tooltip>
      );
    }
    return actions.length > 0 ? (
      <div className="flex items-center space-x-2">{actions}</div>
    ) : null;
  };

  const renderMemberCount = (role: RoleSummary) => (
    <button
      type="button"
      className="cursor-pointer text-sm text-[#0067d1] hover:text-[#0055b3] hover:underline"
      onClick={() => openMembers(role)}
    >
      {role.user_count}
    </button>
  );

  const roleColumnDefs: Record<
    RoleColumnKey,
    ColumnsType<RoleSummary>[number]
  > = {
    role_name: {
      title: t("tenantResources.roles.roleName"),
      dataIndex: "role_name",
      key: "role_name",
      render: (_: unknown, role) => (
        <button
          type="button"
          className="max-w-full truncate text-left text-sm text-[#0067d1] hover:text-[#0055b3]"
          onClick={() => openDetail(role)}
        >
          {displayRoleName(role, t)}
        </button>
      ),
    },
    description: {
      title: t("tenantResources.roles.description"),
      dataIndex: "description",
      key: "description",
      ellipsis: true,
      render: (value: string | undefined) => (
        <span className="text-sm text-[#262626]">{value || "-"}</span>
      ),
    },
    type: {
      title: t("tenantResources.roles.type"),
      key: "type",
      filters: [
        {
          text: t("tenantResources.roles.builtinRole"),
          value: "builtin",
        },
        {
          text: t("tenantResources.roles.customRole"),
          value: "custom",
        },
      ],
      filteredValue: roleType === "all" ? null : [roleType],
      filterMultiple: false,
      render: (_: unknown, role) =>
        role.is_builtin ? (
          <Tag bordered>{t("tenantResources.roles.builtin")}</Tag>
        ) : (
          <Tag color="blue" bordered>
            {t("tenantResources.roles.custom")}
          </Tag>
        ),
    },
    user_count: {
      title: t("tenantResources.roles.memberCountShort"),
      dataIndex: "user_count",
      key: "user_count",
      sorter: true,
      sortOrder:
        sortBy === "user_count"
          ? sortOrder === "asc"
            ? "ascend"
            : "descend"
          : null,
      render: (_, role) => renderMemberCount(role),
    },
    create_time: {
      title: t("tenantResources.roles.createTime"),
      dataIndex: "create_time",
      key: "create_time",
      sorter: true,
      sortOrder:
        sortBy === "create_time"
          ? sortOrder === "asc"
            ? "ascend"
            : "descend"
          : null,
      render: (value: string | undefined) => (
        <span className="text-sm text-[#595959]">
          {formatRoleTimestamp(value)}
        </span>
      ),
    },
    update_time: {
      title: t("tenantResources.roles.updateTime"),
      dataIndex: "update_time",
      key: "update_time",
      sorter: true,
      sortOrder:
        sortBy === "update_time"
          ? sortOrder === "asc"
            ? "ascend"
            : "descend"
          : null,
      render: (value: string | undefined) => (
        <span className="text-sm text-[#595959]">
          {formatRoleTimestamp(value)}
        </span>
      ),
    },
    actions: {
      title: t("common.actions"),
      key: "actions",
      render: (_: unknown, role) => renderRoleActions(role),
    },
  };

  const displayedColumnKeys = visibleColumns.filter(
    (key) => !(readOnly && key === "actions")
  );
  const listColumns: ColumnsType<RoleSummary> = displayedColumnKeys.map(
    (key) => ({
      ...roleColumnDefs[key],
      width: columnWidths[key],
      onHeaderCell: () =>
        ({
          width: columnWidths[key],
          resizeWidth: columnWidths[key],
          onResizeWidth: (width: number) => {
            setColumnWidths((prev) => ({ ...prev, [key]: width }));
          },
        }) as never,
    })
  );

  const renderRoleTags = (
    roles: string[],
    names?: Record<string, string>,
    maxVisible = 2
  ) => {
    const visible = roles.slice(0, maxVisible);
    const hidden = roles.slice(maxVisible);
    const labelFor = (role: string) =>
      roleLabelKey(role)
        ? t(roleLabelKey(role) as string)
        : roleNameFor(role, names, roleOptions);
    return (
      <div className="flex flex-wrap items-center gap-1">
        {visible.map((role) => (
          <Tag
            key={role}
            color={role.startsWith("R") ? "blue" : undefined}
            bordered
          >
            {labelFor(role)}
          </Tag>
        ))}
        {hidden.length > 0 && (
          <Tooltip title={hidden.map(labelFor).join("、")}>
            <Tag bordered>+{hidden.length}</Tag>
          </Tooltip>
        )}
      </div>
    );
  };

  const groupColumn = (value: number[]) => ({
    title: groupLoadFailed ? (
      <Tooltip title={t("tenantResources.invitation.loadGroupsFailed")}>
        {t("tenantResources.users.userGroup")}
      </Tooltip>
    ) : (
      t("tenantResources.users.userGroup")
    ),
    filters: groupLoadFailed
      ? undefined
      : Array.from(groupNames, ([id, name]) => ({
          text: name,
          value: id,
        })),
    filterSearch: true,
    filteredValue: value.length ? value : null,
    dataIndex: "group_ids",
    key: "group_ids",
    width: "27%",
    render: (ids?: number[]) => {
      const labels = (ids ?? []).flatMap((id) => groupNames.get(id) ?? []);
      if (!labels.length) return "—";
      return (
        <Tooltip title={labels.join("、")}>
          <span className="line-clamp-2 break-all">{labels.join("、")}</span>
        </Tooltip>
      );
    },
  });

  const searchCandidates = () => {
    setUserKeyword(userSearch.trim());
    setUserPage(1);
  };

  const renderUserPicker = () => (
    <>
      <div className="mb-3 flex flex-wrap items-center gap-3">
        <Input
          allowClear
          className="max-w-[300px]"
          placeholder={t("tenantResources.roles.searchEmail")}
          value={userSearch}
          onChange={(event) => {
            setUserSearch(event.target.value);
            if (!event.target.value) {
              setUserKeyword("");
              setUserPage(1);
            }
          }}
          onPressEnter={searchCandidates}
        />
        <Button onClick={searchCandidates}>{t("common.search")}</Button>
      </div>
      <Table<User>
        rowKey="id"
        size="small"
        tableLayout="fixed"
        loading={candidates.isFetching}
        locale={
          candidates.isError
            ? { emptyText: t("tenantResources.roles.loadFailed") }
            : undefined
        }
        onChange={(_, filters) => {
          setUserGroupIds((filters.group_ids ?? []).map(Number));
          searchCandidates();
        }}
        dataSource={candidates.data?.users ?? []}
        pagination={false}
        rowSelection={{
          selectedRowKeys: selectedUserIds,
          preserveSelectedRowKeys: true,
          hideSelectAll: true,
          onChange: (keys) => setSelectedUserIds(keys.map(String)),
        }}
        columns={[
          {
            title: t("tenantResources.users.email"),
            key: "email",
            render: (_, user) => (
              <span className="break-all">{user.email || user.username}</span>
            ),
          },
          groupColumn(userGroupIds),
          {
            title: t("tenantResources.roles.currentRole"),
            key: "currentRole",
            width: "30%",
            render: (_, user) =>
              renderRoleTags(
                (user.roles?.length ? user.roles : [user.role]).filter(Boolean),
                user.role_names
              ),
          },
        ]}
      />
      <div className="mt-auto flex flex-wrap items-center justify-between gap-2 pt-3">
        <span className="text-sm text-[#595959]">
          {t("tenantResources.roles.total", {
            count: candidates.data?.total ?? 0,
          })}
          {selectedUserIds.length > 0 &&
            " · " +
              t("tenantResources.roles.selectedUsers", {
                count: selectedUserIds.length,
              })}
        </span>
        <Pagination
          current={userPage}
          pageSize={10}
          total={candidates.data?.total ?? 0}
          showSizeChanger={false}
          showQuickJumper
          onChange={setUserPage}
        />
      </div>
    </>
  );

  const drawerTitle =
    drawerMode === "create"
      ? t("tenantResources.roles.createTitle")
      : drawerMode === "view" || detail?.is_builtin
        ? t("tenantResources.roles.viewTitle")
        : t("tenantResources.roles.editTitle");

  const simplified = detail?.simplified === true;
  const detailView = drawerMode === "view" || Boolean(detail?.is_builtin);

  const renderDetailSummary = () => {
    const selectedPages = displayCatalog
      .map((pageDef) => ({
        pageDef,
        resources: pageDef.resources
          .map((resource) => ({
            resource,
            points: catalogActions.flatMap(({ code }) => {
              const point = pointByCode.get(`${resource.key}:${code}`);
              return point && draftPermissions.has(point.code) ? [point] : [];
            }),
          }))
          .filter((entry) => entry.points.length > 0),
      }))
      .filter((entry) => entry.resources.length > 0);

    return (
      <div className="space-y-6">
        <div>
          <div className="mb-1.5 text-sm font-medium text-[#595959]">
            {t("tenantResources.roles.name")}
          </div>
          <div className="text-[15px] font-semibold text-[#262626]">
            {draftName || "-"}
          </div>
        </div>
        <div>
          <div className="mb-1.5 text-sm font-medium text-[#595959]">
            {t("tenantResources.roles.description")}
          </div>
          <div className="whitespace-pre-wrap text-sm leading-6 text-[#262626]">
            {draftDescription || "-"}
          </div>
        </div>
        <div>
          <div className="mb-1.5 text-sm font-medium text-[#595959]">
            {t("tenantResources.roles.roleType")}
          </div>
          <Tag bordered>
            {detail?.is_builtin
              ? t("tenantResources.roles.builtin")
              : t("tenantResources.roles.custom")}
          </Tag>
        </div>
        <div>
          <div className="mb-1.5 text-sm font-medium text-[#595959]">
            {t("tenantResources.roles.memberCount")}
          </div>
          {detail && renderMemberCount(detail)}
        </div>
        {!simplified && (
          <div>
            <div className="mb-2 text-[15px] font-semibold text-[#262626]">
              {t("tenantResources.roles.menuAndPermission")}
            </div>
            {selectedPages.length === 0 ? (
              <div className="text-sm text-[#8c8c8c]">-</div>
            ) : (
              <div className="space-y-3">
                {selectedPages.map(({ pageDef, resources }) => (
                  <div key={pageDef.key}>
                    <div className="text-sm font-medium text-[#262626]">
                      {isEn ? pageDef.name_en : pageDef.name_zh}
                    </div>
                    <div className="mt-1.5 space-y-1.5">
                      {resources.map(({ resource, points }) => (
                        <div
                          key={resource.key}
                          className="flex flex-wrap items-center gap-1.5"
                        >
                          {pageDef.resources.length > 1 && (
                            <span className="mr-1 text-xs text-[#595959]">
                              {isEn ? resource.name_en : resource.name_zh}
                            </span>
                          )}
                          {points.map((point) => {
                            const action = pointAction(point.code);
                            return (
                              <Tag key={point.code} bordered>
                                {actionLabels[action]
                                  ? isEn
                                    ? actionLabels[action].en
                                    : actionLabels[action].zh
                                  : action}
                              </Tag>
                            );
                          })}
                        </div>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    );
  };

  const drawerFooter = (
    <div className="flex items-center justify-end gap-2.5">
      <Button onClick={closeDrawer}>
        {detailView ? t("common.close") : t("common.cancel")}
      </Button>
      {drawerMode === "create" ? (
        <>
          {createStep === 1 && (
            <Button onClick={() => setCreateStep(0)}>
              {t("common.previous")}
            </Button>
          )}
          <Button type="primary" loading={saving} onClick={save}>
            {t("tenantResources.roles.createSubmit")}
          </Button>
          {createStep === 0 && (
            <Button onClick={() => setCreateStep(1)}>{t("common.next")}</Button>
          )}
        </>
      ) : editable ? (
        <Button type="primary" loading={saving} onClick={save}>
          {t("common.save")}
        </Button>
      ) : null}
    </div>
  );

  const renderMatrixRow = (row: MatrixRow) => {
    const { page: menu } = row;
    const isMenu = row.kind === "menu";
    const resource = isMenu
      ? menu.resources.length === 1
        ? menu.resources[0]
        : null
      : row.resource;
    const item = resource && (!isMenu || menu.key === "kb") ? resource : menu;
    const name = isEn ? item.name_en : item.name_zh;

    return (
      <tr key={row.key} className="border-b border-[#f0f0f0] last:border-0">
        <th
          scope="row"
          className={`py-2 pr-2 text-left text-sm ${
            isMenu
              ? "pl-3.5 font-semibold text-[#262626]"
              : "pl-[34px] font-normal text-[#595959]"
          }`}
        >
          {name}
        </th>
        {resource ? (
          catalogActions.map((action) => {
            const point = pointByCode.get(`${resource.key}:${action.code}`);
            const label = isEn ? action.name_en : action.name_zh;
            return (
              <td
                key={action.code}
                className="px-1 py-2 text-center font-normal"
              >
                {point && (
                  <Tooltip
                    title={isEn ? point.description_en : point.description_zh}
                    styles={{ root: { pointerEvents: "none" } }}
                  >
                    <Checkbox
                      aria-label={`${name} · ${label}`}
                      checked={draftPermissions.has(point.code)}
                      disabled={!editable}
                      onChange={(event) =>
                        togglePermission(point.code, event.target.checked)
                      }
                    />
                  </Tooltip>
                )}
              </td>
            );
          })
        ) : (
          <td colSpan={catalogActions.length} />
        )}
      </tr>
    );
  };

  const limitReached = customCount >= MAX_CUSTOM_ROLES;

  const handleTableChange = (_pagination: any, filters: any, sorter: any) => {
    const activeSorter = Array.isArray(sorter) ? sorter[0] : sorter;
    const nextType =
      (filters.type?.[0] as "builtin" | "custom" | undefined) || "all";
    const nextSortBy = activeSorter?.order
      ? ((activeSorter.columnKey || activeSorter.field) as
          "user_count" | "create_time" | "update_time")
      : undefined;
    const nextSortOrder = activeSorter?.order === "descend" ? "desc" : "asc";
    setRoleType(nextType);
    setSortBy(nextSortBy);
    setSortOrder(nextSortOrder);
    void fetchRoles(1, nextType, keyword, nextSortBy, nextSortOrder);
  };

  const columnSettingsContent = (
    <div className="flex flex-col gap-1">
      <Checkbox.Group
        value={visibleColumns}
        onChange={(values) => setVisibleColumns(values as RoleColumnKey[])}
        className="flex flex-col gap-1"
      >
        {ROLE_COLUMN_KEYS.filter((key) => !(readOnly && key === "actions")).map(
          (key) => (
            <Checkbox
              key={key}
              value={key}
              disabled={REQUIRED_ROLE_COLUMNS.includes(key)}
            >
              {t(ROLE_COLUMN_LABEL_KEYS[key])}
            </Checkbox>
          )
        )}
      </Checkbox.Group>
    </div>
  );

  const tableWidth = displayedColumnKeys.reduce(
    (sum, key) => sum + columnWidths[key],
    0
  );

  const previewTabs = (page: PermissionPage) => {
    const can = (code: string) => draftPermissions.has(code);
    if (page.key === "resource") {
      // Preview the role in its own tenant, independently of the current editor.
      return getManagementTabs(can, {
        enableAidpKnowledge,
        enableInvitation,
        isSpeedMode,
        tenantAdmin: !!detail?.is_builtin && isTenantAdmin(detail.role_id),
        ownTenant: true,
      }).map(({ key, label }) => ({ key, label: t(label) }));
    }
    if (page.key === "repository") {
      return getRepositoryTabAccess(can).availableTabs.map((key) => ({
        key,
        label: t(`resourceCenter.tab.${key}`),
      }));
    }
    return null;
  };

  const previewMenus = displayCatalog.map((page) => {
    const tabs = previewTabs(page)?.map((tab) => ({
      ...tab,
      id: page.key + "." + tab.key,
    }));
    const visible = tabs?.filter(({ id }) => !draftHiddenTabs.has(id));
    const hidden = tabs?.filter(({ id }) => draftHiddenTabs.has(id)) ?? [];
    const enabled = menuEnabled(page);
    const allHidden = !!hidden.length && !visible?.length;
    return {
      page,
      name: isEn ? page.name_en : page.name_zh,
      visible,
      hidden,
      enabled,
      allHidden,
    };
  });

  const hiddenMenus = previewMenus.filter(({ page, enabled, hidden }) =>
    enabled ? hidden.length > 0 : pageHasMenuPoint(page, draftPermissions)
  );

  const hideButton = (label: string, hide: () => void) => (
    <Tooltip title={t("tenantResources.roles.hideMenu")}>
      <button
        type="button"
        aria-label={t("tenantResources.roles.hideMenu") + " " + label}
        className="inline-flex shrink-0 items-center rounded p-1 text-[#8c8c8c] hover:bg-[#f0f5ff] hover:text-[#0067d1]"
        onClick={hide}
      >
        <EyeOff aria-hidden size={15} />
      </button>
    </Tooltip>
  );

  const restoreButton = (label: string, restore: () => void) => (
    <button
      type="button"
      aria-label={t("tenantResources.roles.restoreMenu") + " " + label}
      className="shrink-0 py-0.5 text-xs text-[#0067d1] hover:underline"
      onClick={restore}
    >
      {t("tenantResources.roles.restoreMenu")}
    </button>
  );

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <div className="flex min-w-0 flex-1 items-center gap-2">
          <Input
            allowClear
            className="w-full max-w-[320px]"
            placeholder={t("tenantResources.roles.search")}
            prefix={<Search className="h-4 w-4 text-gray-400" />}
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            onPressEnter={() => {
              setKeyword(search);
              void fetchRoles(1, roleType, search);
            }}
          />
          <Tooltip title={t("tenantResources.roles.refresh")}>
            <Button
              type="text"
              aria-label={t("tenantResources.roles.refresh")}
              icon={<ReloadOutlined spin={loading} />}
              onClick={() =>
                void fetchRoles(
                  page,
                  roleType,
                  keyword,
                  sortBy,
                  sortOrder,
                  pageSize
                )
              }
            />
          </Tooltip>
        </div>
        <div className="ml-auto flex items-center gap-2">
          <Popover
            trigger="click"
            placement="bottomRight"
            content={columnSettingsContent}
          >
            <Tooltip title={t("tenantResources.roles.columnSettings")}>
              <Button
                aria-label={t("tenantResources.roles.columnSettings")}
                icon={<Settings />}
              />
            </Tooltip>
          </Popover>
          {!readOnly && (
            <Tooltip
              title={
                limitReached
                  ? t("tenantResources.roles.limitReached")
                  : undefined
              }
            >
              <Button
                type="primary"
                icon={<Plus size={16} />}
                disabled={limitReached}
                onClick={() => startCreate()}
              >
                {t("tenantResources.roles.create")}
              </Button>
            </Tooltip>
          )}
        </div>
      </div>

      <Table
        rowKey="role_id"
        loading={loading}
        columns={listColumns}
        dataSource={roles}
        pagination={false}
        onChange={handleTableChange}
        tableLayout="fixed"
        scroll={{ x: tableWidth }}
        components={{ header: { cell: ResizableTableHeader } }}
      />

      <div className="flex items-center justify-between px-1 pt-3">
        <span className="text-sm text-[#595959]">
          {t("tenantResources.roles.total", { count: total })}
        </span>
        <Pagination
          current={page}
          pageSize={pageSize}
          total={total}
          showSizeChanger
          showQuickJumper
          pageSizeOptions={[10, 20, 50]}
          onChange={(nextPage, nextPageSize) => {
            const size = nextPageSize || pageSize;
            setPageSize(size);
            void fetchRoles(
              nextPage,
              roleType,
              keyword,
              sortBy,
              sortOrder,
              size
            );
          }}
        />
      </div>

      <Drawer
        open={drawerOpen}
        onClose={closeDrawer}
        title={
          <div className="flex w-full items-center justify-between">
            <span className="text-[17px] font-semibold">{drawerTitle}</span>
            <button
              type="button"
              aria-label={t("common.close")}
              className="text-[#8c8c8c]"
              onClick={closeDrawer}
            >
              <X className="h-[18px] w-[18px]" />
            </button>
          </div>
        }
        width={1120}
        closable={false}
        styles={{
          header: { padding: "18px 24px" },
          body: {
            padding: 0,
            display: "flex",
            flexDirection: "column",
            overflow: "hidden",
          },
          footer: { padding: "12px 24px" },
        }}
        footer={drawerFooter}
        destroyOnHidden
      >
        {drawerMode === "create" && (
          <div className="overflow-hidden border-b border-[#f0f0f0] py-4">
            {/* Vertical labels center each step in its half. Place the centers at 17% and 83%. */}
            <div className="-mx-[16%]">
              <Steps
                size="small"
                titlePlacement="vertical"
                responsive={false}
                current={createStep}
                onChange={setCreateStep}
                items={[
                  { title: t("tenantResources.roles.createStep") },
                  { title: t("tenantResources.roles.bindStep") },
                ]}
              />
            </div>
          </div>
        )}
        {drawerMode === "create" && createStep === 1 ? (
          <div className="min-h-0 flex-1 overflow-auto px-6 py-5">
            <div className="mb-2 text-[15px] font-semibold">
              {t("tenantResources.roles.bindUsers")}{" "}
              <span className="text-[13px] font-normal text-[#8c8c8c]">
                {t("tenantResources.roles.optional")}
              </span>
            </div>
            <div className="mb-3 text-[13px] text-[#595959]">
              {t("tenantResources.roles.bindHint")}
            </div>
            {renderUserPicker()}
          </div>
        ) : (
          <div className="flex min-h-0 flex-1">
            <div className="min-h-0 min-w-0 flex-1 overflow-auto px-6 py-5">
              {detailLoading ? (
                <div className="flex h-full items-center justify-center">
                  <Spin />
                </div>
              ) : detailView ? (
                renderDetailSummary()
              ) : (
                <>
                  <div className="mb-4">
                    <label className="mb-1.5 block text-sm font-medium text-[#262626]">
                      <span className="mr-1 text-red-500">*</span>
                      {t("tenantResources.roles.name")}
                    </label>
                    <Input
                      value={draftName}
                      disabled={!editable}
                      onChange={(event) => setDraftName(event.target.value)}
                      maxLength={50}
                      showCount
                    />
                  </div>
                  <div className="mb-4">
                    <label className="mb-1.5 block text-sm font-medium text-[#262626]">
                      {t("tenantResources.roles.description")}
                    </label>
                    <Input.TextArea
                      rows={3}
                      value={draftDescription}
                      disabled={!editable}
                      onChange={(event) =>
                        setDraftDescription(event.target.value)
                      }
                      maxLength={200}
                      showCount
                    />
                  </div>

                  {simplified ? (
                    <div className="mt-2 rounded-lg border border-[#f0f0f0] bg-[#fafafa] p-5 text-sm leading-relaxed text-[#595959]">
                      <div>
                        {t("tenantResources.roles.memberCount")}:{" "}
                        {detail?.user_count ?? 0}
                      </div>
                    </div>
                  ) : (
                    <>
                      <div className="mb-2 mt-2.5 flex items-center gap-1.5 text-[15px] font-semibold">
                        {t("tenantResources.roles.menuAndPermission")}
                        <Tooltip
                          title={t("tenantResources.roles.permissionHelp")}
                          trigger={["hover", "focus"]}
                        >
                          <button
                            type="button"
                            aria-label={t(
                              "tenantResources.roles.permissionHelpLabel"
                            )}
                            className="inline-flex cursor-help text-sm text-[#8c8c8c] hover:text-[#0067d1]"
                          >
                            <QuestionCircleOutlined />
                          </button>
                        </Tooltip>
                      </div>
                      <div className="overflow-x-auto rounded-lg border border-[#f0f0f0]">
                        <table className="w-full min-w-[660px] table-fixed border-collapse text-sm">
                          <thead>
                            <tr className="bg-[#fafafa] text-[13px] text-[#595959]">
                              <th
                                scope="col"
                                className="w-[27%] px-3.5 py-2.5 text-left font-medium"
                              >
                                {t("tenantResources.roles.menuPermission")}
                              </th>
                              {catalogActions.map((action) => (
                                <th
                                  key={action.code}
                                  scope="col"
                                  className="px-1 py-2.5 text-center font-normal"
                                >
                                  {isEn ? action.name_en : action.name_zh}
                                </th>
                              ))}
                            </tr>
                          </thead>
                          <tbody>{matrixRows.map(renderMatrixRow)}</tbody>
                        </table>
                      </div>
                    </>
                  )}
                </>
              )}
            </div>

            {!simplified && (
              <aside className="w-[300px] shrink-0 overflow-auto border-l border-[#f0f0f0] bg-[#fafafa] p-5">
                <div className="mb-1.5 text-sm font-semibold">
                  {t("tenantResources.roles.menuPreview")}
                </div>
                <div className="mb-3 text-xs text-[#8c8c8c]">
                  {t(
                    editable
                      ? "tenantResources.roles.menuPreviewHint"
                      : "tenantResources.roles.menuPreviewReadOnly"
                  )}
                </div>
                <div className="rounded-lg border border-[#f0f0f0] bg-white py-1.5">
                  {FIXED_PREVIEW_MENU_KEYS.map((key) => (
                    <div
                      key={key}
                      className="flex items-center gap-2.5 px-3.5 py-2 text-sm text-[#262626]"
                    >
                      {isEn
                        ? FIXED_PREVIEW_LABELS[key].en
                        : FIXED_PREVIEW_LABELS[key].zh}
                    </div>
                  ))}
                  {previewMenus.map(
                    ({ page, name, visible, enabled, allHidden }) =>
                      enabled &&
                      !allHidden && (
                        <div
                          key={page.key}
                          className="px-3.5 py-1.5 text-sm text-[#262626]"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span>{name}</span>
                            {editable &&
                              !page.fixed &&
                              hideButton(name, () => toggleMenu(page, false))}
                          </div>
                          {visible && (
                            <ul
                              aria-label={name}
                              className="ml-1.5 mt-1.5 space-y-1 border-l border-[#e5e7eb] pl-3 text-[13px] leading-5 text-[#595959]"
                            >
                              {visible.length ? (
                                visible.map((tab) => (
                                  <li
                                    key={tab.id}
                                    className="flex items-center justify-between gap-2"
                                  >
                                    <span>{tab.label}</span>
                                    {editable &&
                                      hideButton(name + " / " + tab.label, () =>
                                        setTabHidden(tab.id, true)
                                      )}
                                  </li>
                                ))
                              ) : (
                                <li className="text-[#8c8c8c]">
                                  {t("tenantResources.tabs.noPermission")}
                                </li>
                              )}
                            </ul>
                          )}
                        </div>
                      )
                  )}
                  {editable && hiddenMenus.length > 0 && (
                    <div className="mt-2 space-y-2 border-t border-[#f0f0f0] px-3.5 pb-1 pt-2">
                      <div className="text-xs text-[#8c8c8c]">
                        {t("tenantResources.roles.hiddenMenus")}
                      </div>
                      {hiddenMenus.map(
                        ({ page, name, enabled, hidden, allHidden }) => (
                          <div key={page.key}>
                            <div className="flex items-center justify-between gap-2 text-sm text-[#595959]">
                              <span>{name}</span>
                              {!enabled &&
                                restoreButton(name, () =>
                                  toggleMenu(page, true)
                                )}
                              {enabled &&
                                allHidden &&
                                restoreButton(name, () => {
                                  setDraftHiddenTabs((prev) => {
                                    const next = new Set(prev);
                                    hidden.forEach(({ id }) => next.delete(id));
                                    return next;
                                  });
                                })}
                            </div>
                            {enabled && (
                              <ul className="ml-1.5 mt-1 space-y-1 border-l border-[#e5e7eb] pl-3 text-[13px] text-[#595959]">
                                {hidden.map((tab) => (
                                  <li
                                    key={tab.id}
                                    className="flex items-center justify-between gap-2"
                                  >
                                    <span>{tab.label}</span>
                                    {restoreButton(
                                      name + " / " + tab.label,
                                      () => setTabHidden(tab.id, false)
                                    )}
                                  </li>
                                ))}
                              </ul>
                            )}
                          </div>
                        )
                      )}
                    </div>
                  )}
                </div>
              </aside>
            )}
          </div>
        )}
      </Drawer>

      <Drawer
        open={membersOpen}
        onClose={() => setMembersOpen(false)}
        title={
          memberRole
            ? `${displayRoleName(memberRole, t)} · ${t("tenantResources.roles.members")}`
            : t("tenantResources.roles.members")
        }
        width={880}
        zIndex={drawerOpen ? 1100 : undefined}
        footer={null}
      >
        <div className="flex h-full min-h-0 flex-col">
          <Table<RoleUser>
            tableLayout="fixed"
            locale={
              members.isError
                ? { emptyText: t("tenantResources.roles.loadFailed") }
                : undefined
            }
            rowKey="user_id"
            size="small"
            loading={members.isFetching}
            onChange={(_, filters) => {
              setMemberGroupIds((filters.group_ids ?? []).map(Number));
              setMemberPage(1);
            }}
            dataSource={memberRows}
            pagination={false}
            columns={[
              {
                title: t("tenantResources.users.email"),
                key: "email",
                render: (_: unknown, row: RoleUser) => (
                  <span className="break-all text-sm">{row.email || "-"}</span>
                ),
              },
              groupColumn(memberGroupIds),
              {
                title: t("tenantResources.roles.currentRole"),
                key: "roles",
                render: (_: unknown, row: RoleUser) =>
                  renderRoleTags(row.roles, row.role_names),
              },
              ...(memberRole && !memberRole.is_builtin
                ? [
                    {
                      title: t("common.actions"),
                      key: "actions",
                      width: 96,
                      render: (_: unknown, row: RoleUser) => (
                        <Tooltip title={t("tenantResources.roles.unbindUser")}>
                          <Button
                            type="text"
                            size="small"
                            aria-label={t("tenantResources.roles.unbindUser")}
                            icon={<UserMinus className="h-4 w-4" />}
                            loading={unbindingUserId === row.user_id}
                            onClick={() => void unbindMember(row)}
                          />
                        </Tooltip>
                      ),
                    },
                  ]
                : []),
            ]}
          />
          <div className="mt-auto flex items-center justify-between pt-3">
            <span className="text-sm text-[#595959]">
              {t("tenantResources.roles.total", { count: memberTotal })}
            </span>
            <Pagination
              current={memberPage}
              pageSize={memberPageSize}
              total={memberTotal}
              showSizeChanger
              showQuickJumper
              pageSizeOptions={[10, 20, 50]}
              onChange={(nextPage, nextPageSize) => {
                const size = nextPageSize || memberPageSize;
                setMemberPageSize(size);
                setMemberPage(nextPage);
              }}
            />
          </div>
        </div>
      </Drawer>

      <Drawer
        open={bindOpen}
        onClose={() => setBindOpen(false)}
        title={
          bindRole
            ? `${t("tenantResources.roles.bindUsers")} · ${displayRoleName(bindRole, t)}`
            : t("tenantResources.roles.bindUsers")
        }
        width={880}
        footer={
          <div className="flex items-center justify-end gap-2.5">
            <Button onClick={() => setBindOpen(false)}>
              {t("common.cancel")}
            </Button>
            <Button
              type="primary"
              loading={binding}
              disabled={selectedUserIds.length === 0}
              onClick={() => void bindSelectedUsers()}
            >
              {t("tenantResources.roles.bindSubmit")}
            </Button>
          </div>
        }
      >
        <div className="flex h-full min-h-0 flex-col">{renderUserPicker()}</div>
      </Drawer>
    </div>
  );
}
