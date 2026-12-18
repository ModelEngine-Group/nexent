// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useMemo } from "react";

import { useTranslation } from "react-i18next";

import { isTenantAdmin } from "@/lib/roles";
import { getManagementTabs, getRepositoryTabAccess } from "@/lib/resourceTabs";
import type { PermissionPage, RoleDetail } from "@/services/roleService";

import type { RoleDraft } from "./roleConstants";
import { pageHasMenuPoint } from "./roleUtils";

export interface PreviewTab {
  /** "<page key>.<tab key>", the id stored in hidden_tabs. */
  id: string;
  key: string;
  label: string;
}

export interface PreviewMenu {
  page: PermissionPage;
  name: string;
  /** Tabs the role can open and has not hidden; null for pages without tabs. */
  visible: PreviewTab[] | null;
  hidden: PreviewTab[];
  enabled: boolean;
  /** Every tab of an enabled menu is hidden. */
  allHidden: boolean;
}

/** Deployment flags that decide which tabs the resource pages offer. */
export interface PreviewContext {
  enableAidpKnowledge: boolean;
  enableInvitation: boolean;
  isSpeedMode: boolean;
}

/**
 * Derive the menus and tabs a draft role sees after sign-in. It reuses the
 * live page helpers, so the preview matches what the role will really get.
 */
export function useMenuPreview(
  catalog: PermissionPage[],
  draft: RoleDraft,
  detail: RoleDetail | null,
  context: PreviewContext
): { menus: PreviewMenu[]; hiddenMenus: PreviewMenu[] } {
  const { t, i18n } = useTranslation();
  const isEnglish = i18n.language === "en";
  const { enableAidpKnowledge, enableInvitation, isSpeedMode } = context;

  return useMemo(() => {
    const can = (code: string) => draft.permissions.has(code);
    const tabsOf = (page: PermissionPage): PreviewTab[] | null => {
      if (page.key === "resource") {
        // Preview the role in its own tenant, independently of the current editor.
        return getManagementTabs(can, {
          enableAidpKnowledge,
          enableInvitation,
          isSpeedMode,
          tenantAdmin: !!detail?.is_builtin && isTenantAdmin(detail.role_id),
          ownTenant: true,
        }).map(({ key, label }) => ({
          key,
          label: t(label),
          id: page.key + "." + key,
        }));
      }
      if (page.key === "repository") {
        return getRepositoryTabAccess(can).availableTabs.map((key) => ({
          key,
          label: t(`resourceCenter.tab.${key}`),
          id: page.key + "." + key,
        }));
      }
      return null;
    };

    const menus = catalog.map((page) => {
      const tabs = tabsOf(page);
      const visible = tabs?.filter(({ id }) => !draft.hiddenTabs.has(id));
      const hidden = tabs?.filter(({ id }) => draft.hiddenTabs.has(id)) ?? [];
      const enabled = page.fixed || draft.menus.has(page.route);
      const allHidden = !!hidden.length && !visible?.length;
      return {
        page,
        name: isEnglish ? page.name_en : page.name_zh,
        visible: visible ?? null,
        hidden,
        enabled,
        allHidden,
      };
    });

    const hiddenMenus = menus.filter(({ page, enabled, hidden }) =>
      enabled ? hidden.length > 0 : pageHasMenuPoint(page, draft.permissions)
    );
    return { menus, hiddenMenus };
  }, [
    catalog,
    draft.permissions,
    draft.menus,
    draft.hiddenTabs,
    detail,
    enableAidpKnowledge,
    enableInvitation,
    isSpeedMode,
    isEnglish,
    t,
  ]);
}
