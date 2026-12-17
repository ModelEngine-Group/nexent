// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useMemo, useState } from "react";

import { Button, Checkbox, Input, Popconfirm, Tooltip } from "antd";
import { Link2, Search, TriangleAlert } from "lucide-react";
import { useTranslation } from "react-i18next";

import type {
  PermissionAction,
  PermissionPage,
  PermissionResource,
} from "@/services/roleService";

import { RoleEmptyState } from "./RoleStateViews";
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
  /** Points the last change added through a dependency. */
  autoAdded: Set<string>;
  activePageKey: string | null;
  onActivePageChange: (key: string | null) => void;
  onToggle: (code: string, checked: boolean) => void;
  onBulk: (codes: string[], checked: boolean) => void;
}

function includesKeyword(value: string | undefined, keyword: string): boolean {
  return !!value && value.toLowerCase().includes(keyword);
}

function resourceMatches(
  resource: PermissionResource,
  keyword: string,
  actionNames: Map<string, string>
): boolean {
  if (
    includesKeyword(resource.name_zh, keyword) ||
    includesKeyword(resource.name_en, keyword) ||
    includesKeyword(resource.key, keyword)
  ) {
    return true;
  }
  return resource.points.some(
    (point) =>
      includesKeyword(point.code, keyword) ||
      includesKeyword(point.description_zh, keyword) ||
      includesKeyword(point.description_en, keyword) ||
      includesKeyword(actionNames.get(pointAction(point.code)), keyword)
  );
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
  autoAdded,
  activePageKey,
  onActivePageChange,
  onToggle,
  onBulk,
}: PermissionSelectorProps) {
  const { t, i18n } = useTranslation();
  const isEnglish = i18n.language === "en";
  const [search, setSearch] = useState("");
  const keyword = search.trim().toLowerCase();

  const actionNames = useMemo(() => {
    const names = new Map<string, string>();
    actions.forEach((action) =>
      names.set(action.code, isEnglish ? action.name_en : action.name_zh)
    );
    return names;
  }, [actions, isEnglish]);

  const pages = useMemo<SelectorPage[]>(() => {
    return catalog
      .map((pageDef) => {
        const pageName = isEnglish ? pageDef.name_en : pageDef.name_zh;
        const single = pageDef.resources.length === 1;
        const pageMatches =
          keyword !== "" && includesKeyword(pageName, keyword);
        const rows = pageDef.resources
          .filter(
            (resource) =>
              keyword === "" ||
              pageMatches ||
              resourceMatches(resource, keyword, actionNames)
          )
          .map((resource) => ({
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
      })
      .filter((entry) => keyword === "" || entry.rows.length > 0);
  }, [catalog, actionNames, keyword, isEnglish]);

  const allCodes = useMemo(
    () => pages.flatMap((entry) => entry.codes),
    [pages]
  );
  const totalSelected = useMemo(
    () => [...permissions].filter((code) => index.pointByCode.has(code)).length,
    [permissions, index]
  );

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
    rowName: string
  ) => {
    const point = index.pointByCode.get(`${row.resource.key}:${action.code}`);
    if (!point) return null;
    const label = isEnglish ? action.name_en : action.name_zh;
    const checked = permissions.has(point.code);
    const requires = point.requires ?? [];
    const missing = requires.filter(
      (dependency) =>
        index.pointByCode.has(dependency) && !permissions.has(dependency)
    );
    const isAutoAdded = autoAdded.has(point.code);
    return (
      <span className={styles.pointCellContent}>
        <Tooltip
          title={isEnglish ? point.description_en : point.description_zh}
          styles={{ root: { pointerEvents: "none" } }}
        >
          <Checkbox
            aria-label={`${rowName} · ${label}`}
            checked={checked}
            disabled={!editable}
            onChange={(event) => onToggle(point.code, event.target.checked)}
          />
        </Tooltip>
        {isAutoAdded ? (
          <Tooltip title={t("tenantResources.roles.autoAdded")}>
            <span className={styles.autoBadge}>
              <Link2 size={12} aria-hidden="true" />
            </span>
          </Tooltip>
        ) : null}
        {!isAutoAdded && checked && missing.length > 0 ? (
          <Tooltip
            title={t("tenantResources.roles.missingDependenciesShort", {
              dependencies: missing.map(pointLabel).join("、"),
            })}
          >
            <span className={styles.missingMark}>
              <TriangleAlert size={12} aria-hidden="true" />
            </span>
          </Tooltip>
        ) : null}
      </span>
    );
  };

  return (
    <div className={styles.selector}>
      <div className={styles.selectorToolbar}>
        <Input
          allowClear
          className={styles.selectorSearch}
          placeholder={t("tenantResources.roles.permissionSearch")}
          prefix={<Search size={14} aria-hidden="true" />}
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />
        <Button
          disabled={!editable || allCodes.length === 0}
          onClick={() => onBulk(allCodes, true)}
        >
          {t("common.selectAll")}
        </Button>
        <Popconfirm
          title={t("tenantResources.roles.permissionClearConfirm")}
          okText={t("common.confirm")}
          cancelText={t("common.cancel")}
          onConfirm={() => onBulk(allCodes, false)}
        >
          <Button disabled={!editable || totalSelected === 0}>
            {t("tenantResources.roles.permissionClear")}
          </Button>
        </Popconfirm>
        <span className={styles.selectorCount}>
          {t("tenantResources.roles.permissionSelectedCount", {
            count: totalSelected,
          })}
        </span>
      </div>

      {pages.length === 0 ? (
        <RoleEmptyState filtered compact />
      ) : (
        pages.map(({ page, name, rows, codes }) => {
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
                    selected > 0 && selected < codes.length
                      ? "mixed"
                      : undefined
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
                      <th key={action.code} scope="col">
                        {isEnglish ? action.name_en : action.name_zh}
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
                            index.pointByCode.has(
                              `${row.resource.key}:${action.code}`
                            ) &&
                            autoAdded.has(`${row.resource.key}:${action.code}`)
                              ? styles.pointAuto
                              : ""
                          }`}
                        >
                          {renderPoint(row, action, row.name)}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          );
        })
      )}
    </div>
  );
}
