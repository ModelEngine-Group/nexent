// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState, type Dispatch, type SetStateAction } from "react";

import { App } from "antd";
import { useTranslation } from "react-i18next";

import {
  bindRoleUsers,
  createRole,
  deleteRole,
  updateRole,
  type RoleDetail,
  type RoleSummary,
} from "@/services/roleService";

import type { RoleListQuery } from "./useRoleListQuery";
import type { RoleDraft, RoleDrawerMode } from "./roleConstants";
import { missingDependencies, permissionsForSave } from "./roleDraft";
import { displayRoleName, localizeError, roleNameErrorKey } from "./roleUtils";

export interface RoleMutationsInput {
  tenantId: string;
  query: RoleListQuery;
  draft: RoleDraft;
  detail: RoleDetail | null;
  drawerMode: RoleDrawerMode;
  selectedUserIds: string[];
  bindRole: RoleSummary | null;
  setSelectedUserIds: Dispatch<SetStateAction<string[]>>;
  setBindOpen: Dispatch<SetStateAction<boolean>>;
  setDetail: Dispatch<SetStateAction<RoleDetail | null>>;
  closeDrawer: () => void;
  openMembers: (role: RoleSummary) => void;
}

export interface RoleMutations {
  saving: boolean;
  binding: boolean;
  save: () => Promise<void>;
  removeRole: (role: RoleSummary) => void;
  bindSelectedUsers: () => Promise<void>;
  /** Keeps the open drawer's member count in step with an unbind. */
  membersChanged: (roleId: string) => Promise<void>;
}

/** Create, update, delete and bind calls of the role feature. */
export function useRoleMutations({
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
}: RoleMutationsInput): RoleMutations {
  const { t } = useTranslation();
  const { message, modal } = App.useApp();
  const {
    catalog,
    index,
    rolesQuery,
    customCountQuery,
    reloadFirstPage,
    refreshRoleConsumers,
  } = query;

  const [saving, setSaving] = useState(false);
  const [binding, setBinding] = useState(false);

  const persistRole = async (name: string) => {
    setSaving(true);
    try {
      const menus = new Set([
        ...draft.menus,
        ...catalog.filter((pageDef) => pageDef.fixed).map((p) => p.route),
      ]);
      if (drawerMode === "create") {
        await createRole({
          tenant_id: tenantId,
          role_name: name,
          description: draft.description.trim() || undefined,
          permissions: permissionsForSave(draft.permissions, index),
          menus: [...menus],
          hidden_tabs: [...draft.hiddenTabs],
          user_ids: selectedUserIds,
        });
        refreshRoleConsumers();
        message.success(t("tenantResources.roles.created"));
        closeDrawer();
        await Promise.all([reloadFirstPage(), customCountQuery.refetch()]);
      } else if (detail) {
        await updateRole(detail.role_id, {
          tenant_id: tenantId,
          role_name: name,
          description: draft.description.trim(),
          permissions: permissionsForSave(draft.permissions, index),
          menus: [...menus],
          hidden_tabs: [...draft.hiddenTabs],
        });
        refreshRoleConsumers();
        message.success(t("tenantResources.roles.saved"));
        closeDrawer();
        await rolesQuery.refetch();
      }
    } catch (error) {
      message.error(
        localizeError((error as Error)?.message || "", t) ||
          t("tenantResources.roles.loadFailed")
      );
    } finally {
      setSaving(false);
    }
  };

  const save = async () => {
    if (!catalog.length) {
      message.error(t("tenantResources.roles.loadFailed"));
      return;
    }
    const name = draft.name.trim();
    const nameError = roleNameErrorKey(name);
    if (nameError) {
      message.error(t(nameError));
      return;
    }
    // Dependencies are auto-added when a point is checked. If the user later
    // removes one, tell them the backend will complete the set on save —
    // storing an incomplete grant would let the role save yet fail real
    // operations (e.g. agent:edit without model:use).
    const missing = missingDependencies(draft.permissions, index);
    if (missing.length > 0) {
      modal.confirm({
        title: t("tenantResources.roles.dependencyTitle"),
        content: t("tenantResources.roles.missingDependencies", {
          dependencies: missing.join("、"),
        }),
        okText: t("tenantResources.roles.completeAndSave"),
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
          await Promise.all([rolesQuery.refetch(), customCountQuery.refetch()]);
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
      } else if (result.skipped.length > 0) {
        message.warning(
          result.bound.length > 0
            ? t("tenantResources.roles.bindSkippedWithBound", {
                bound: result.bound.length,
                skipped: result.skipped.length,
              })
            : t("tenantResources.roles.bindSkipped", {
                skipped: result.skipped.length,
              })
        );
      } else {
        message.success(t("tenantResources.roles.bindSuccess"));
      }
      // Only a successful bind clears the selection and closes the picker;
      // a failure keeps both so the user can retry.
      setSelectedUserIds([]);
      setBindOpen(false);
      openMembers(bindRole);
      await rolesQuery.refetch();
    } catch (error) {
      message.error(
        (error as Error)?.message || t("tenantResources.roles.loadFailed")
      );
    } finally {
      setBinding(false);
    }
  };

  const membersChanged = async (roleId: string) => {
    setDetail((current) =>
      current?.role_id === roleId
        ? { ...current, user_count: Math.max(0, current.user_count - 1) }
        : current
    );
    refreshRoleConsumers();
    await rolesQuery.refetch();
  };

  return {
    saving,
    binding,
    save,
    removeRole,
    bindSelectedUsers,
    membersChanged,
  };
}
