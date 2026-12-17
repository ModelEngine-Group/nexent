// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Tag } from "antd";
import { useTranslation } from "react-i18next";

import type {
  PermissionAction,
  PermissionPage,
  RoleDetail,
  RoleSummary,
} from "@/services/roleService";

import type { RoleDraft } from "./roleConstants";
import styles from "./role.module.css";
import { pointAction, type CatalogIndex } from "./roleUtils";

interface RoleDetailSummaryProps {
  detail: RoleDetail | null;
  draft: RoleDraft;
  catalog: PermissionPage[];
  actions: PermissionAction[];
  index: CatalogIndex;
  onOpenMembers: (role: RoleSummary) => void;
}

/** Read-only summary of a role: identity, members and granted permissions. */
export default function RoleDetailSummary({
  detail,
  draft,
  catalog,
  actions,
  index,
  onOpenMembers,
}: RoleDetailSummaryProps) {
  const { t, i18n } = useTranslation();
  const isEnglish = i18n.language === "en";
  const simplified = detail?.simplified === true;

  const selectedPages = catalog
    .map((pageDef) => ({
      pageDef,
      resources: pageDef.resources
        .map((resource) => ({
          resource,
          points: actions.flatMap(({ code }) => {
            const point = index.pointByCode.get(`${resource.key}:${code}`);
            return point && draft.permissions.has(point.code) ? [point] : [];
          }),
        }))
        .filter((entry) => entry.points.length > 0),
    }))
    .filter((entry) => entry.resources.length > 0);

  const actionLabel = (code: string) => {
    const action = pointAction(code);
    const known = actions.find((entry) => entry.code === action);
    if (!known) return action;
    return isEnglish ? known.name_en : known.name_zh;
  };

  return (
    <div className={styles.detailSummary}>
      <div>
        <div className={styles.detailLabel}>
          {t("tenantResources.roles.name")}
        </div>
        <div className={styles.detailName}>{draft.name || "-"}</div>
      </div>
      <div>
        <div className={styles.detailLabel}>
          {t("tenantResources.roles.description")}
        </div>
        <div className={styles.detailValue}>{draft.description || "-"}</div>
      </div>
      <div>
        <div className={styles.detailLabel}>
          {t("tenantResources.roles.roleType")}
        </div>
        <Tag bordered>
          {detail?.is_builtin
            ? t("tenantResources.roles.builtin")
            : t("tenantResources.roles.custom")}
        </Tag>
      </div>
      <div>
        <div className={styles.detailLabel}>
          {t("tenantResources.roles.memberCount")}
        </div>
        {detail ? (
          <button
            type="button"
            className={styles.memberCount}
            onClick={() => onOpenMembers(detail)}
          >
            {detail.user_count}
          </button>
        ) : (
          "-"
        )}
      </div>
      {simplified ? (
        <div className={styles.infoBox}>
          {t("tenantResources.roles.simplifiedHint")}
        </div>
      ) : (
        <div>
          <div className={styles.sectionTitle}>
            {t("tenantResources.roles.menuAndPermission")}
          </div>
          {selectedPages.length === 0 ? (
            <div className={styles.cellSecondary}>-</div>
          ) : (
            selectedPages.map(({ pageDef, resources }) => (
              <div key={pageDef.key} className={styles.detailPage}>
                <div className={styles.detailPageName}>
                  {isEnglish ? pageDef.name_en : pageDef.name_zh}
                </div>
                {resources.map(({ resource, points }) => (
                  <div key={resource.key} className={styles.detailResource}>
                    {pageDef.resources.length > 1 ? (
                      <span className={styles.detailResourceName}>
                        {isEnglish ? resource.name_en : resource.name_zh}
                      </span>
                    ) : null}
                    {points.map((point) => (
                      <Tag key={point.code} bordered>
                        {actionLabel(point.code)}
                      </Tag>
                    ))}
                  </div>
                ))}
              </div>
            ))
          )}
        </div>
      )}
    </div>
  );
}
