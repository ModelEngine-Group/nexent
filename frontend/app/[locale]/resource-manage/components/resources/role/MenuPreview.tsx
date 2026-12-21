// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Tooltip } from "antd";
import { Eye, EyeOff } from "lucide-react";
import { useTranslation } from "react-i18next";

import type { PermissionPage } from "@/services/roleService";

import { FIXED_PREVIEW_MENUS } from "./roleConstants";
import styles from "./role.module.css";
import type { PreviewMenu } from "./useMenuPreview";

interface MenuPreviewProps {
  menus: PreviewMenu[];
  editable: boolean;
  /** Page the permission selector is pointing at, highlighted here. */
  activePageKey: string | null;
  onToggleMenu: (page: PermissionPage, checked: boolean) => void;
  onSetTabHidden: (id: string, hidden: boolean) => void;
}

/**
 * Live preview of the menus and tabs the role sees after sign-in. Every menu
 * keeps one row with a single eye toggle: click to hide, click again to show.
 * Hidden menus stay as a dim line instead of moving to a separate zone.
 */
export default function MenuPreview({
  menus,
  editable,
  activePageKey,
  onToggleMenu,
  onSetTabHidden,
}: MenuPreviewProps) {
  const { t } = useTranslation();

  const eyeToggle = (
    label: string,
    hidden: boolean,
    toggle: () => void
  ) => {
    const action = t(
      hidden ? "tenantResources.roles.showMenu" : "tenantResources.roles.hideMenu"
    );
    return (
      <Tooltip title={action}>
        <button
          type="button"
          aria-label={action + " " + label}
          aria-pressed={hidden}
          className={`${styles.iconButton} ${hidden ? styles.iconButtonOff : ""}`}
          onClick={toggle}
        >
          {hidden ? <EyeOff aria-hidden size={15} /> : <Eye aria-hidden size={15} />}
        </button>
      </Tooltip>
    );
  };

  return (
    <aside
      className={styles.preview}
      aria-label={t("tenantResources.roles.menuPreview")}
    >
      <div className={styles.previewTitle}>
        {t("tenantResources.roles.menuPreview")}
      </div>
      <div className={styles.previewCard}>
        {FIXED_PREVIEW_MENUS.map(({ key, labelKey }) => (
          <div key={key} className={styles.fixedMenu}>
            {t(labelKey)}
          </div>
        ))}
        {menus.map(({ page, name, tabs, menuHidden, pending }) => (
          <div
            key={page.key}
            className={`${styles.menuRow} ${
              activePageKey === page.key ? styles.menuRowActive : ""
            } ${menuHidden ? styles.menuRowHidden : ""} ${
              pending ? styles.menuRowPending : ""
            }`}
          >
            <div className={styles.menuRowHead}>
              <span>{name}</span>
              {menuHidden ? (
                <span className={styles.hiddenTag}>
                  {t("tenantResources.roles.menuHidden")}
                </span>
              ) : pending ? (
                <span className={styles.pendingTag}>
                  {t("tenantResources.roles.menuPending")}
                </span>
              ) : null}
              {editable &&
                eyeToggle(name, menuHidden, () =>
                  onToggleMenu(page, menuHidden)
                )}
            </div>
            {!menuHidden && tabs && tabs.length ? (
              <ul aria-label={name} className={styles.tabList}>
                {tabs.map((tab) => (
                  <li
                    key={tab.id}
                    className={`${styles.tabRow} ${
                      tab.hidden ? styles.tabRowHidden : ""
                    }`}
                  >
                    <span>{tab.label}</span>
                    {editable &&
                      eyeToggle(name + " / " + tab.label, tab.hidden, () =>
                        onSetTabHidden(tab.id, !tab.hidden)
                      )}
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
        ))}
      </div>
    </aside>
  );
}