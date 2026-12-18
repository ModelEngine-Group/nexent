// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useMemo } from "react";

import { Checkbox, Tooltip } from "antd";
import { Info, Lock } from "lucide-react";
import { useTranslation } from "react-i18next";

import type {
  PermissionAction,
  PermissionPage,
  PermissionResource,
} from "@/services/roleService";

import styles from "./role.module.css";
import { pointAction, pointResource, type CatalogIndex } from "./roleUtils";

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

  // dependency code -> selected points that require it.
  const lockedByMap = useMemo(() => {
    const map = new Map<string, string[]>();
    permissions.forEach((code) => {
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

  // When full_scope is on, summarize which actions it widens and to whom.
  const scopeNote = (rows: SelectorRow[], selected: Set<string>): string => {
    const scopeRows = rows.filter((row) =>
      selected.has(`${row.resource.key}:full_scope`)
    );
    if (scopeRows.length === 0) return "";
    const actionCodes = new Set<string>();
    scopeRows.forEach((row) => {
      row.resource.points.forEach((point) => {
        const action = pointAction(point.code);
        if (action !== "full_scope" && selected.has(point.code)) {
          actionCodes.add(action);
        }
      });
    });
    const names = actions
      .filter((a) => actionCodes.has(a.code))
      .map((a) => (isEnglish ? a.name_en : a.name_zh));
    const rowNames = scopeRows.map((row) => row.name).join("、");
    return t("tenantResources.roles.scopeNote", {
      actions: names.join("、") || t("tenantResources.roles.scopeNoAction"),
      resources: rowNames,
    });
  };

  const renderPoint = (
    row: SelectorRow,
    action: PermissionAction,
    rowName: string
  ) => {
    const point = index.pointByCode.get(`${row.resource.key}:${action.code}`);
    if (!point) return null;
    const label = isEnglish ? action.name_en : action.name_zh;
    const checked = permissions.has(point.code);
    // A point required by another selected point is locked on: it cannot be
    // unchecked while its dependents stay selected.
    const lockedBy = lockedByMap.get(point.code) ?? [];
    const locked = lockedBy.length > 0;
    const tooltip = locked
      ? t("tenantResources.roles.lockedDependency", {
          dependents: lockedBy.map(pointLabel).join("、"),
        })
      : isEnglish
        ? point.description_en
        : point.description_zh;
    return (
      <span className={styles.pointCellContent}>
        <Tooltip title={tooltip} styles={{ root: { pointerEvents: "none" } }}>
          <Checkbox
            aria-label={`${rowName} · ${label}`}
            checked={checked || locked}
            disabled={!editable || locked}
            onChange={(event) => onToggle(point.code, event.target.checked)}
          />
        </Tooltip>
        {locked ? (
          <span className={styles.lockMark}>
            <Lock size={11} aria-hidden="true" />
          </span>
        ) : null}
      </span>
    );
  };

  return (
    <div className={styles.selector}>
      {pages.map(({ page, name, rows, codes }) => {
        const selected = selectedCount(codes, permissions);
        const active = activePageKey === page.key;
        return (
          <section
            key={page.key}
            className={`${styles.pageCard} ${active ? styles.pageCardActive : ""}`}
            onMouseEnter={() => onActivePageChange(page.key)}
            onMouseLeave={() => onActivePageChange(null)}
          >
            <header className={styles.pageHeader}>
              <Checkbox
                aria-label={`${name} · ${t("common.selectAll")}`}
                aria-checked={
                  selected > 0 && selected < codes.length ? "mixed" : undefined
                }
                checked={selected > 0 && selected === codes.length}
                indeterminate={selected > 0 && selected < codes.length}
                disabled={!editable}
                onChange={(event) => onBulk(codes, event.target.checked)}
              />
              <span className={styles.pageTitle}>{name}</span>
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
                    <th
                      key={action.code}
                      scope="col"
                      className={
                        action.code === "full_scope"
                          ? styles.scopeCol
                          : undefined
                      }
                    >
                      {isEnglish ? action.name_en : action.name_zh}
                      {action.code === "full_scope" ? (
                        <Tooltip title={t("tenantResources.roles.scopeHint")}>
                          <span
                            className={styles.scopeInfo}
                            aria-label={t("tenantResources.roles.scopeHint")}
                          >
                            <Info size={12} aria-hidden="true" />
                          </span>
                        </Tooltip>
                      ) : null}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.key}>
                    <td className={styles.resourceName}>{row.name}</td>
                    {actions.map((action) => (
                      <td
                        key={action.code}
                        className={`${styles.pointCell} ${
                          action.code === "full_scope" ? styles.scopeCol : ""
                        }`}
                      >
                        {renderPoint(row, action, row.name)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
            {scopeNote(rows, permissions) ? (
              <p className={styles.scopeNote}>
                <Info size={12} aria-hidden="true" />
                {scopeNote(rows, permissions)}
              </p>
            ) : null}
          </section>
        );
      })}
    </div>
  );
}
