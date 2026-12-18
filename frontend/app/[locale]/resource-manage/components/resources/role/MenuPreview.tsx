// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Tooltip } from "antd";
import { EyeOff } from "lucide-react";
import { useTranslation } from "react-i18next";

import type { PermissionPage } from "@/services/roleService";

import { FIXED_PREVIEW_MENUS } from "./roleConstants";
import styles from "./role.module.css";
import type { PreviewMenu } from "./useMenuPreview";

interface MenuPreviewProps {
  menus: PreviewMenu[];
  hiddenMenus: PreviewMenu[];
  editable: boolean;
  /** Page the permission selector is pointing at, highlighted here. */
  activePageKey: string | null;
  onToggleMenu: (page: PermissionPage, checked: boolean) => void;
  onSetTabHidden: (id: string, hidden: boolean) => void;
  onRestoreTabs: (ids: string[]) => void;
}

/**
 * Live preview of the menus and tabs the role sees after sign-in. The eye-off
 * button hides a menu or a single tab; hidden entries collect in the restore
 * zone below the visible list.
 */
export default function MenuPreview({
  menus,
  hiddenMenus,
  editable,
  activePageKey,
  onToggleMenu,
  onSetTabHidden,
  onRestoreTabs,
}: MenuPreviewProps) {
  const { t } = useTranslation();

  const hideButton = (label: string, hide: () => void) => (
    <Tooltip title={t("tenantResources.roles.hideMenu")}>
      <button
        type="button"
        aria-label={t("tenantResources.roles.hideMenu") + " " + label}
        className={styles.iconButton}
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
      className={styles.restoreButton}
      onClick={restore}
    >
      {t("tenantResources.roles.restoreMenu")}
    </button>
  );

  return (
    <aside
      className={styles.preview}
      aria-label={t("tenantResources.roles.menuPreview")}
    >
      <div className={styles.previewTitle}>
        {t("tenantResources.roles.menuPreview")}
      </div>
      <div className={styles.previewHint}>
        {t(
          editable
            ? "tenantResources.roles.menuPreviewHint"
            : "tenantResources.roles.menuPreviewReadOnly"
        )}
      </div>
      <div className={styles.previewCard}>
        {FIXED_PREVIEW_MENUS.map(({ key, labelKey }) => (
          <div key={key} className={styles.fixedMenu}>
            {t(labelKey)}
          </div>
        ))}
        {menus.map(({ page, name, visible, enabled, allHidden }) =>
          enabled && !allHidden ? (
            <div
              key={page.key}
              className={`${styles.menuRow} ${
                activePageKey === page.key ? styles.menuRowActive : ""
              }`}
            >
              <div className={styles.menuRowHead}>
                <span>{name}</span>
                {editable &&
                  !page.fixed &&
                  hideButton(name, () => onToggleMenu(page, false))}
              </div>
              {visible ? (
                <ul aria-label={name} className={styles.tabList}>
                  {visible.length ? (
                    visible.map((tab) => (
                      <li key={tab.id} className={styles.tabRow}>
                        <span>{tab.label}</span>
                        {editable &&
                          hideButton(name + " / " + tab.label, () =>
                            onSetTabHidden(tab.id, true)
                          )}
                      </li>
                    ))
                  ) : (
                    <li className={styles.tabEmpty}>
                      {t("tenantResources.tabs.noPermission")}
                    </li>
                  )}
                </ul>
              ) : null}
            </div>
          ) : null
        )}
        {editable && hiddenMenus.length > 0 ? (
          <div className={styles.hiddenZone}>
            <div className={styles.hiddenTitle}>
              <EyeOff size={14} aria-hidden="true" />
              {t("tenantResources.roles.hiddenMenus")}
            </div>
            {hiddenMenus.map(({ page, name, enabled, hidden, allHidden }) => (
              <div key={page.key} className={styles.hiddenMenu}>
                <div className={styles.hiddenName}>
                  <span>{name}</span>
                  {!enabled &&
                    restoreButton(name, () => onToggleMenu(page, true))}
                  {enabled &&
                    allHidden &&
                    restoreButton(name, () =>
                      onRestoreTabs(hidden.map(({ id }) => id))
                    )}
                </div>
                {enabled ? (
                  <ul className={styles.tabList}>
                    {hidden.map((tab) => (
                      <li key={tab.id} className={styles.tabRow}>
                        <span>{tab.label}</span>
                        {restoreButton(name + " / " + tab.label, () =>
                          onSetTabHidden(tab.id, false)
                        )}
                      </li>
                    ))}
                  </ul>
                ) : null}
              </div>
            ))}
          </div>
        ) : null}
      </div>
    </aside>
  );
}
