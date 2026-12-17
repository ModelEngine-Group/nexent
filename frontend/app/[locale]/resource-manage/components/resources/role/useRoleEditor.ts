// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useEffect, useRef, useState } from "react";

import { App } from "antd";
import { useTranslation } from "react-i18next";

import {
  getRoleDetail,
  type RoleDetail,
  type RoleSummary,
} from "@/services/roleService";

import type { MemberQuery } from "./RoleMembersDrawer";
import type { RoleListQuery } from "./useRoleListQuery";
import { useRoleMutations } from "./useRoleMutations";
import { createUserPickerState, type UserPickerState } from "./UserPicker";
import {
  AUTO_ADDED_HIGHLIGHT_MS,
  createEmptyDraft,
  type RoleDraft,
  type RoleDrawerMode,
} from "./roleConstants";
import {
  restoreDraftTabs,
  setDraftPermissions,
  setDraftTabHidden,
  toggleDraftMenu,
  toggleDraftPermission,
} from "./roleDraft";
import {
  displayRoleName,
  pageHasMenuPoint,
  withDependencies,
} from "./roleUtils";

const NO_MEMBERS: MemberQuery = { page: 1, pageSize: 10, groupIds: [] };

export interface RoleEditor {
  drawerOpen: boolean;
  drawerMode: RoleDrawerMode;
  createStep: number;
  setCreateStep: (step: number) => void;
  detail: RoleDetail | null;
  detailLoading: boolean;
  draft: RoleDraft;
  setDraft: (draft: RoleDraft) => void;
  autoAdded: Set<string>;
  saving: boolean;
  editable: boolean;
  selectedUserIds: string[];
  setSelectedUserIds: (ids: string[]) => void;
  picker: UserPickerState;
  patchPicker: (patch: Partial<UserPickerState>) => void;
  membersOpen: boolean;
  setMembersOpen: (open: boolean) => void;
  memberRole: RoleSummary | null;
  memberQuery: MemberQuery;
  patchMemberQuery: (patch: Partial<MemberQuery>) => void;
  bindOpen: boolean;
  setBindOpen: (open: boolean) => void;
  bindRole: RoleSummary | null;
  binding: boolean;
  openDetail: (role: RoleSummary, mode?: "view" | "edit") => Promise<void>;
  openEdit: (role: RoleSummary) => void;
  startCreate: (copyFrom?: RoleDetail) => void;
  closeDrawer: () => void;
  togglePermission: (code: string, checked: boolean) => void;
  bulkPermissions: (codes: string[], checked: boolean) => void;
  toggleMenu: (route: string, checked: boolean) => void;
  setTabHidden: (id: string, hidden: boolean) => void;
  restoreTabs: (ids: string[]) => void;
  save: () => Promise<void>;
  removeRole: (role: RoleSummary) => void;
  openMembers: (role: RoleSummary) => void;
  openBind: (role: RoleSummary) => void;
  bindSelectedUsers: () => Promise<void>;
  membersChanged: (roleId: string) => Promise<void>;
  copyRole: (role: RoleSummary) => Promise<void>;
}

/**
 * Drawer and draft state of the role feature; writes go through
 * useRoleMutations. The list passes the result straight to RoleDrawer,
 * RoleMembersDrawer and RoleBindDrawer.
 */
export function useRoleEditor(
  tenantId: string,
  readOnly: boolean,
  query: RoleListQuery
): RoleEditor {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const { catalog, index } = query;

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [drawerMode, setDrawerMode] = useState<RoleDrawerMode>("create");
  const [createStep, setCreateStep] = useState(0);
  const [detail, setDetail] = useState<RoleDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [draft, setDraft] = useState<RoleDraft>(createEmptyDraft);
  const [autoAdded, setAutoAdded] = useState<Set<string>>(() => new Set());

  const [selectedUserIds, setSelectedUserIds] = useState<string[]>([]);
  const [picker, setPicker] = useState<UserPickerState>(createUserPickerState);
  const [memberQuery, setMemberQuery] = useState<MemberQuery>(NO_MEMBERS);
  const [membersOpen, setMembersOpen] = useState(false);
  const [memberRole, setMemberRole] = useState<RoleSummary | null>(null);
  const [bindOpen, setBindOpen] = useState(false);
  const [bindRole, setBindRole] = useState<RoleSummary | null>(null);

  const patchPicker = (patch: Partial<UserPickerState>) =>
    setPicker((previous) => ({ ...previous, ...patch }));
  const patchMemberQuery = (patch: Partial<MemberQuery>) =>
    setMemberQuery((previous) => ({ ...previous, ...patch }));

  const autoAddedTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const clearAutoAdded = () => {
    if (autoAddedTimer.current) clearTimeout(autoAddedTimer.current);
    autoAddedTimer.current = null;
    setAutoAdded(new Set());
  };
  const flashAutoAdded = (codes: string[]) => {
    if (autoAddedTimer.current) clearTimeout(autoAddedTimer.current);
    autoAddedTimer.current = null;
    if (codes.length === 0) {
      setAutoAdded(new Set());
      return;
    }
    setAutoAdded(new Set(codes));
    autoAddedTimer.current = setTimeout(
      () => setAutoAdded(new Set()),
      AUTO_ADDED_HIGHLIGHT_MS
    );
  };
  useEffect(
    () => () => {
      if (autoAddedTimer.current) clearTimeout(autoAddedTimer.current);
    },
    []
  );

  const editable =
    !readOnly &&
    (drawerMode === "create" ||
      (drawerMode === "edit" && detail !== null && !detail.is_builtin));

  const openDetail = async (
    role: RoleSummary,
    mode: "view" | "edit" = "view"
  ) => {
    setDrawerMode(mode);
    setDrawerOpen(true);
    setCreateStep(0);
    setDetail(null);
    setDetailLoading(true);
    clearAutoAdded();
    setDraft({
      ...createEmptyDraft(),
      name: displayRoleName(role, t),
      description: role.description || "",
    });
    try {
      const data = await getRoleDetail(role.role_id, tenantId);
      setDetail(data);
      setDraft({
        name: data.is_builtin ? displayRoleName(data, t) : data.role_name,
        description: data.description || "",
        permissions:
          mode === "edit" && !data.is_builtin
            ? withDependencies(data.permissions, index.pointByCode)
            : new Set(data.permissions),
        // Saved menus include the administrator's explicit visibility choices.
        menus: new Set(data.menus),
        hiddenTabs: new Set(data.hidden_tabs),
      });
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
    clearAutoAdded();
    setSelectedUserIds([]);
    setPicker(createUserPickerState());
    // A copy is a new role. Built-in status and members stay on the source.
    setDetail(null);
    const next = createEmptyDraft();
    if (copyFrom) {
      const baseName = copyFrom.is_builtin
        ? displayRoleName(copyFrom, t)
        : copyFrom.role_name;
      next.name = `${baseName} - ${t("tenantResources.roles.copySuffix")}`;
      next.description = copyFrom.description || "";
      next.permissions = withDependencies(
        copyFrom.permissions,
        index.pointByCode
      );
      const menus = new Set(copyFrom.menus);
      // The same permission-to-menu derivation runs for copied roles, so a
      // copied role starts with every page its permission points can open.
      catalog.forEach((pageDef) => {
        if (pageHasMenuPoint(pageDef, next.permissions)) {
          menus.add(pageDef.route);
        }
      });
      next.menus = menus;
      next.hiddenTabs = new Set(copyFrom.hidden_tabs);
    }
    setDraft(next);
  };

  const closeDrawer = () => {
    setDrawerOpen(false);
    setCreateStep(0);
    setDetail(null);
    clearAutoAdded();
  };

  const openMembers = (role: RoleSummary) => {
    patchMemberQuery({ page: 1, groupIds: [] });
    setMemberRole(role);
    setMembersOpen(true);
  };

  const openBind = (role: RoleSummary) => {
    setSelectedUserIds([]);
    setPicker(createUserPickerState());
    setBindRole(role);
    setBindOpen(true);
  };

  const togglePermission = (code: string, checked: boolean) => {
    const result = toggleDraftPermission(draft, code, checked, index);
    setDraft(result.draft);
    flashAutoAdded(result.added.filter((item) => item !== code));
  };

  const bulkPermissions = (codes: string[], checked: boolean) => {
    const result = setDraftPermissions(draft, codes, checked, index);
    setDraft(result.draft);
    const requested = new Set(codes);
    flashAutoAdded(result.added.filter((item) => !requested.has(item)));
  };

  const copyRole = async (role: RoleSummary) => {
    try {
      const data = await getRoleDetail(role.role_id, tenantId);
      startCreate(data);
    } catch (error) {
      message.error(
        (error as Error)?.message || t("tenantResources.roles.loadFailed")
      );
    }
  };

  const mutations = useRoleMutations({
    tenantId,
    query,
    draft,
    detail,
    drawerMode,
    selectedUserIds,
    bindRole,
    setSelectedUserIds,
    setBindOpen,
    setDetail,
    closeDrawer,
    openMembers,
  });

  return {
    drawerOpen,
    drawerMode,
    createStep,
    setCreateStep,
    detail,
    detailLoading,
    draft,
    setDraft,
    autoAdded,
    saving: mutations.saving,
    editable,
    selectedUserIds,
    setSelectedUserIds,
    picker,
    patchPicker,
    membersOpen,
    setMembersOpen,
    memberRole,
    memberQuery,
    patchMemberQuery,
    bindOpen,
    setBindOpen,
    bindRole,
    binding: mutations.binding,
    openDetail,
    openEdit,
    startCreate,
    closeDrawer,
    togglePermission,
    bulkPermissions,
    toggleMenu: (route, checked) =>
      setDraft((current) => toggleDraftMenu(current, route, checked)),
    setTabHidden: (id, hidden) =>
      setDraft((current) => setDraftTabHidden(current, id, hidden)),
    restoreTabs: (ids) => setDraft((current) => restoreDraftTabs(current, ids)),
    save: mutations.save,
    removeRole: mutations.removeRole,
    openMembers,
    openBind,
    bindSelectedUsers: mutations.bindSelectedUsers,
    membersChanged: mutations.membersChanged,
    copyRole,
  };
}
