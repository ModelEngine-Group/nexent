// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState } from "react";

import { App } from "antd";
import { useTranslation } from "react-i18next";

import {
  getRoleDetail,
  type PermissionPage,
  type RoleDetail,
  type RoleSummary,
} from "@/services/roleService";

import type { MemberQuery } from "./RoleMembersDrawer";
import type { RoleListQuery } from "./useRoleListQuery";
import { useRoleMutations } from "./useRoleMutations";
import { createUserPickerState, type UserPickerState } from "./UserPicker";
import {
  ROLE_NAME_MAX_LENGTH,
  createEmptyDraft,
  type RoleDraft,
  type RoleDrawerMode,
} from "./roleConstants";
import {
  setDraftPermissions,
  setDraftTabHidden,
  toggleDraftMenu,
  toggleDraftPermission,
} from "./roleDraft";
import {
  displayRoleName,
  pageHasMenuPoint,
  roleNameErrorKey,
  withDependencies,
} from "./roleUtils";

const NO_MEMBERS: MemberQuery = { page: 1, pageSize: 10, groupIds: [] };

/**
 * Routes of the menus a saved custom role cannot open. A role stores its
 * visible routes, so "holds points of a page it cannot reach" is the saved
 * shape of a hidden menu; naming those routes lets the group be locked.
 * Built-in roles are left out: they carry no stored routes because their
 * menus come from the backend, so every page would look hidden.
 */
function hiddenRoutesOf(
  menus: Set<string>,
  permissions: Iterable<string>,
  catalog: PermissionPage[]
): Set<string> {
  const held = new Set(permissions);
  const hidden = new Set<string>();
  catalog.forEach((pageDef) => {
    if (pageDef.fixed || menus.has(pageDef.route)) return;
    if (pageHasMenuPoint(pageDef, held)) hidden.add(pageDef.route);
  });
  return hidden;
}

export interface RoleEditor {
  drawerOpen: boolean;
  drawerMode: RoleDrawerMode;
  createStep: number;
  setCreateStep: (step: number) => void;
  detail: RoleDetail | null;
  detailLoading: boolean;
  draft: RoleDraft;
  setDraft: (draft: RoleDraft) => void;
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
  const [createStep, setCreateStepState] = useState(0);
  const [detail, setDetail] = useState<RoleDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [draft, setDraft] = useState<RoleDraft>(createEmptyDraft);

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

  const editable =
    !readOnly &&
    (drawerMode === "create" ||
      (drawerMode === "edit" && detail !== null && !detail.is_builtin));

  /** Validate the role name before leaving the first create step. */
  const setCreateStep = (step: number) => {
    if (step > 0 && drawerMode === "create") {
      const nameError = roleNameErrorKey(draft.name);
      if (nameError) {
        message.error(t(nameError));
        return;
      }
    }
    setCreateStepState(step);
  };

  const openDetail = async (
    role: RoleSummary,
    mode: "view" | "edit" = "view"
  ) => {
    setDrawerMode(mode);
    setDrawerOpen(true);
    setCreateStepState(0);
    setDetail(null);
    setDetailLoading(true);
    setDraft({
      ...createEmptyDraft(),
      name: displayRoleName(role, t),
      description: role.description || "",
    });
    try {
      const data = await getRoleDetail(role.role_id, tenantId);
      setDetail(data);
      const permissions = new Set(data.permissions);
      setDraft({
        name: data.is_builtin ? displayRoleName(data, t) : data.role_name,
        description: data.description || "",
        permissions:
          mode === "edit" && !data.is_builtin
            ? withDependencies(permissions, index.pointByCode)
            : permissions,
        // Saved menus include the administrator's explicit visibility choices.
        menus: new Set(data.menus),
        // An old role can still hold points of a menu it cannot open. Opening
        // it must not drop them: the group is only locked, and showing the menu
        // again unlocks it with the points intact.
        hiddenMenus: data.is_builtin
          ? new Set<string>()
          : hiddenRoutesOf(new Set(data.menus), permissions, catalog),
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
    setCreateStepState(0);
    setSelectedUserIds([]);
    setPicker(createUserPickerState());
    // A copy is a new role. Built-in status and members stay on the source.
    setDetail(null);
    // A brand-new role starts with no grants; the preview on the right lists
    // every menu awaiting authorization until points are picked on the left.
    const next = createEmptyDraft();
    if (copyFrom) {
      const baseName = copyFrom.is_builtin
        ? displayRoleName(copyFrom, t)
        : copyFrom.role_name;
      const suffix = ` - ${t("tenantResources.roles.copySuffix")}`;
      const room = Math.max(0, ROLE_NAME_MAX_LENGTH - suffix.length);
      const base = Array.from(baseName)
        .slice(0, room)
        .join("")
        .trimEnd();
      next.name = `${base}${suffix.slice(0, ROLE_NAME_MAX_LENGTH)}`;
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
    setCreateStepState(0);
    setDetail(null);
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
    if (result.blocked?.length) {
      message.warning(t("tenantResources.roles.hiddenDependency", {
        dependencies: result.blocked.join("、"),
      }));
    }
  };

  const bulkPermissions = (codes: string[], checked: boolean) => {
    const result = setDraftPermissions(draft, codes, checked, index);
    setDraft(result.draft);
    if (result.blocked?.length) {
      message.warning(t("tenantResources.roles.hiddenDependency", {
        dependencies: result.blocked.join("、"),
      }));
    }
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
    toggleMenu: (route, checked) => {
      const result = toggleDraftMenu(draft, route, checked, index);
      setDraft(result.draft);
      // Points of other pages can go when the page they depend on is hidden.
      if (result.removed?.length) {
        message.warning(
          t("tenantResources.roles.hiddenMenuCleared", {
            count: result.removed.length,
          })
        );
      }
    },
    setTabHidden: (id, hidden) => {
      const result = setDraftTabHidden(draft, id, hidden, index);
      setDraft(result.draft);
      // Hiding the last tab of a resource clears its permissions, same as
      // hiding the whole menu; tell the administrator what went with it.
      if (result.removed?.length) {
        message.warning(
          t("tenantResources.roles.hiddenMenuCleared", {
            count: result.removed.length,
          })
        );
      }
    },
    save: mutations.save,
    removeRole: mutations.removeRole,
    openMembers,
    openBind,
    bindSelectedUsers: mutations.bindSelectedUsers,
    membersChanged: mutations.membersChanged,
    copyRole,
  };
}
