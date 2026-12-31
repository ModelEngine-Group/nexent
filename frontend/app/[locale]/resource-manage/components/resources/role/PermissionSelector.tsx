// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useMemo } from "react";

import { Checkbox, Tooltip } from "antd";
import { EyeOff } from "lucide-react";
import { useTranslation } from "react-i18next";

import type {
  PermissionAction,
  PermissionPage,
  PermissionResource,
} from "@/services/roleService";

import styles from "./role.module.css";
import {
  pointAction,
  pointResource,
  tabIdForResource,
  type CatalogIndex,
} from "./roleUtils";

interface SelectorRow {
  key: string;
  name: string;
  resource: PermissionResource;
}

interface SelectorPage {
  page: PermissionPage;
  name: string;
  rows: SelectorRow[];
  codes: string[];
}

interface PermissionSelectorProps {
  catalog: PermissionPage[];
  actions: PermissionAction[];
  index: CatalogIndex;
  permissions: Set<string>;
  /** Routes of the menus the preview hid; their groups cannot be edited. */
  hiddenMenus: Set<string>;
  /** Tab ids the preview hid; rows whose tabs are all hidden lock too. */
  hiddenTabs: Set<string>;
  editable: boolean;
  activePageKey: string | null;
  onActivePageChange: (key: string | null) => void;
  onToggle: (code: string, checked: boolean) => void;
  onBulk: (codes: string[], checked: boolean) => void;
}

function selectedCount(codes: string[], permissions: Set<string>): number {
  return codes.reduce(
    (total, code) => total + (permissions.has(code) ? 1 : 0),
    0
  );
}

/**
 * Permission points grouped by the menu that opens them. Every page is a card
 * with a resource x action matrix; a card header checkbox toggles the page.
 */
export default function PermissionSelector({
  catalog,
  actions,
  index,
  permissions,
  hiddenMenus,
  hiddenTabs,
  editable,
  activePageKey,
  onActivePageChange,
  onToggle,
  onBulk,
}: PermissionSelectorProps) {
  const { t, i18n } = useTranslation();
  const isEnglish = i18n.language === "en";
  const actionNames = useMemo(() => {
    const names = new Map<string, string>();
    actions.forEach((action) =>
      names.set(action.code, isEnglish ? action.name_en : action.name_zh)
    );
    return names;
  }, [actions, isEnglish]);

  const pages = useMemo<SelectorPage[]>(() => {
    return catalog.map((pageDef) => {
      const pageName = isEnglish ? pageDef.name_en : pageDef.name_zh;
      const single = pageDef.resources.length === 1;
      const rows = pageDef.resources.map((resource) => ({
        key: resource.key,
        resource,
        // A single-resource page is named after its menu, except the
        // knowledge base page, which is named after its resource.
        name:
          single && pageDef.key !== "kb"
            ? pageName
            : isEnglish
              ? resource.name_en
              : resource.name_zh,
      }));
      return {
        page: pageDef,
        name: pageName,
        rows,
        codes: pageDef.resources.flatMap((resource) =>
          resource.points.map((point) => point.code)
        ),
      };
    });
  }, [catalog, isEnglish]);

  // dependency code -> selected real operations that require it. The 全部范围
  // toggle is a select-all convenience, not an operation, so it never locks a
  // prerequisite: a row holding only view + full_scope stays fully clickable.
  const lockedByMap = useMemo(() => {
    const map = new Map<string, string[]>();
    permissions.forEach((code) => {
      if (pointAction(code) === "full_scope") return;
      (index.pointByCode.get(code)?.requires ?? []).forEach((dependency) => {
        if (!index.pointByCode.has(dependency)) return;
        const list = map.get(dependency) ?? [];
        list.push(code);
        map.set(dependency, list);
      });
    });
    return map;
  }, [permissions, index]);

  const pointLabel = (code: string) => {
    const resource = index.pageByResourceKey.get(pointResource(code));
    const name = resource
      ? isEnglish
        ? resource.name_en
        : resource.name_zh
      : pointResource(code);
    const action = actionNames.get(pointAction(code)) ?? pointAction(code);
    return `${name} · ${action}`;
  };

  const renderPoint = (
    row: SelectorRow,
    action: PermissionAction,
    rowName: string,
    locked: boolean,
    rowLocked: boolean
  ) => {
    const point = index.pointByCode.get(`${row.resource.key}:${action.code}`);
    if (!point) return null;
    const label = isEnglish ? action.name_en : action.name_zh;
    const isScope = action.code === "full_scope";
    // 全部范围 is a select-all toggle, not a stored grant: it reads as checked
    // only while every real point of the resource is selected.
    const realCodes = row.resource.points
      .map((item) => item.code)
      .filter((code) => pointAction(code) !== "full_scope");
    const checked = isScope
      ? realCodes.length > 0 && realCodes.every((code) => permissions.has(code))
      : permissions.has(point.code);
    const disabledByHide = locked || rowLocked;
    // A point a real operation still needs is locked on; it cannot be
    // unchecked while its dependents stay selected. The toggle never locks.
    const lockedBy = lockedByMap.get(point.code) ?? [];
    const required = !isScope && lockedBy.length > 0;
    const tooltip = disabledByHide
      ? t(
          locked
            ? "tenantResources.roles.hiddenMenuLocked"
            : "tenantResources.roles.hiddenTabLocked"
        )
      : required
        ? t("tenantResources.roles.lockedDependency", {
            dependents: lockedBy.map(pointLabel).join("、"),
          })
        : isEnglish
          ? point.description_en
          : point.description_zh;
    return (
      <Tooltip title={tooltip} styles={{ root: { pointerEvents: "none" } }}>
        <Checkbox
          aria-label={`${rowName} · ${label}`}
          checked={checked}
          disabled={!editable || disabledByHide || required}
          onChange={(event) => onToggle(point.code, event.target.checked)}
        />
      </Tooltip>
    );
  };

  return (
    <div className={styles.selector}>
      {pages.map(({ page, name, rows, codes }) => {
        const active = activePageKey === page.key;
        // A hidden menu gives no access to its page, so the group is shown
        // for orientation but stays read-only until the menu is shown again.
        const locked = hiddenMenus.has(page.route);
        // A row locks when the tab that governs its resource is hidden.
        const rowLockedMap = new Map<string, boolean>();
        rows.forEach((row) => {
          const tabId = tabIdForResource(page.key, row.resource.key);
          rowLockedMap.set(row.key, !!tabId && hiddenTabs.has(tabId));
        });
        const lockedRows = rows.filter((row) => rowLockedMap.get(row.key));
        const allRowsLocked =
          lockedRows.length === rows.length && rows.length > 0;
        const editableCodes = rows
          .filter((row) => !rowLockedMap.get(row.key))
          .flatMap((row) => row.resource.points.map((point) => point.code));
        const selected = selectedCount(codes, permissions);
        const headerChecked =
          selected > 0 &&
          selected === codes.length &&
          !locked &&
          !allRowsLocked;
        return (
          <section
            key={page.key}
            className={`${styles.pageCard} ${
              active ? styles.pageCardActive : ""
            } ${locked || allRowsLocked ? styles.pageCardLocked : ""}`}
            onMouseEnter={() => onActivePageChange(page.key)}
            onMouseLeave={() => onActivePageChange(null)}
          >
            <header className={styles.pageHeader}>
              <Checkbox
                aria-label={`${name} · ${t("common.selectAll")}`}
                aria-checked={
                  selected > 0 && selected < codes.length ? "mixed" : undefined
                }
                checked={headerChecked}
                indeterminate={selected > 0 && selected < codes.length}
                disabled={!editable || locked || allRowsLocked}
                onChange={(event) =>
                  onBulk(editableCodes, event.target.checked)
                }
              />
              <span className={styles.pageTitle}>{name}</span>
              {locked || allRowsLocked ? (
                <span className={styles.hiddenTag}>
                  <EyeOff size={12} aria-hidden="true" />
                  {t("tenantResources.roles.menuHidden")}
                </span>
              ) : null}
              <span className={styles.pageCount}>
                {selected} / {codes.length}
              </span>
            </header>
            <table className={styles.matrix}>
              <thead>
                <tr>
                  <th scope="col">
                    {t("tenantResources.roles.menuPermission")}
                  </th>
                  {actions.map((action) => (
                    <th key={action.code} scope="col">
                      {isEnglish ? action.name_en : action.name_zh}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => {
                  const rowLocked = !!rowLockedMap.get(row.key);
                  return (
                    <tr
                      key={row.key}
                      className={rowLocked ? styles.rowLocked : undefined}
                    >
                      <td className={styles.resourceName}>
                        {row.name}
                        {rowLocked && !locked ? (
                          <span className={styles.hiddenTag}>
                            <EyeOff size={11} aria-hidden="true" />
                            {t("tenantResources.roles.tabHidden")}
                          </span>
                        ) : null}
                      </td>
                      {actions.map((action) => (
                        <td key={action.code} className={styles.pointCell}>
                          {renderPoint(row, action, row.name, locked, rowLocked)}
                        </td>
                      ))}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </section>
        );
      })}
    </div>
  );
}
