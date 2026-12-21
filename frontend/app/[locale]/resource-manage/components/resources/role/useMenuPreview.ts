// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useMemo } from "react";

import { useTranslation } from "react-i18next";

import { isTenantAdmin } from "@/lib/roles";
import { getManagementTabs, getRepositoryTabAccess } from "@/lib/resourceTabs";
import type { PermissionPage, RoleDetail } from "@/services/roleService";

import type { RoleDraft } from "./roleConstants";
import {
  buildCatalogIndex,
  pageHasMenuPoint,
  pointResource,
  tabIdForResource,
} from "./roleUtils";

export interface PreviewTab {
  /** "<page key>.<tab key>", the id stored in hidden_tabs. */
  id: string;
  key: string;
  label: string;
  hidden: boolean;
}

export interface PreviewMenu {
  page: PermissionPage;
  name: string;
  /** Tabs the role can open, hidden ones included; null for pages without tabs. */
  tabs: PreviewTab[] | null;
  /** The administrator hid the whole menu; its row stays as one dim line. */
  menuHidden: boolean;
  /**
   * The preview lists every catalog menu by default. A menu the role has no
   * permission for yet is shown as "awaiting authorization" instead of being
   * absent: checking points on the left turns it visible.
   */
  pending: boolean;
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
): PreviewMenu[] {
  const { t, i18n } = useTranslation();
  const isEnglish = i18n.language === "en";
  const { enableAidpKnowledge, enableInvitation, isSpeedMode } = context;

  return useMemo(() => {
    const index = buildCatalogIndex(catalog);
    // A hidden tab cleared its resource's permissions, so the tab would drop
    // out of a permission-only list and lose its restore entry. Compute the
    // tab list with the hidden tabs' grants added back.
    const canWithHidden = (code: string) => {
      if (draft.permissions.has(code)) return true;
      const pageDef = index.pageByResourceKey.get(pointResource(code));
      if (!pageDef) return false;
      const tabId = tabIdForResource(pageDef.key, pointResource(code));
      return !!tabId && draft.hiddenTabs.has(tabId);
    };
    const tabsOf = (page: PermissionPage): PreviewTab[] | null => {
      if (page.key === "resource") {
        // Preview the role in its own tenant, independently of the current editor.
        return getManagementTabs(canWithHidden, {
          enableAidpKnowledge,
          enableInvitation,
          isSpeedMode,
          tenantAdmin: !!detail?.is_builtin && isTenantAdmin(detail.role_id),
          ownTenant: true,
        }).map(({ key, label }) => ({
          key,
          label: t(label),
          id: page.key + "." + key,
          hidden: draft.hiddenTabs.has(page.key + "." + key),
        }));
      }
      if (page.key === "repository") {
        return getRepositoryTabAccess(canWithHidden).availableTabs.map(
          (key) => ({
            key,
            label: t(`resourceCenter.tab.${key}`),
            id: page.key + "." + key,
            hidden: draft.hiddenTabs.has(page.key + "." + key),
          })
        );
      }
      return null;
    };

    // Every menu keeps its row: hidden ones stay as a single dim line with a
    // show toggle, so hiding and showing are one control in one place.
    return catalog.map((page) => {
      const menuHidden =
        draft.hiddenMenus.has(page.route) ||
        (!draft.menus.has(page.route) &&
          pageHasMenuPoint(page, draft.permissions));
      const pending = !menuHidden && !pageHasMenuPoint(page, draft.permissions);
      return {
        page,
        name: isEnglish ? page.name_en : page.name_zh,
        tabs: tabsOf(page),
        menuHidden,
        pending,
      };
    });
  }, [
    catalog,
    draft.permissions,
    draft.menus,
    draft.hiddenMenus,
    draft.hiddenTabs,
    detail,
    enableAidpKnowledge,
    enableInvitation,
    isSpeedMode,
    isEnglish,
    t,
  ]);
}
