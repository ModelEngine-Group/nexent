// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { ReactNode } from "react";

import { Button, Skeleton } from "antd";
import { Inbox, SearchX, TriangleAlert } from "lucide-react";
import { useTranslation } from "react-i18next";

import styles from "./role.module.css";

interface StateBlockProps {
  icon: ReactNode;
  title: string;
  hint?: string;
  action?: ReactNode;
  compact?: boolean;
}

function StateBlock({
  icon,
  title,
  hint,
  action,
  compact = false,
}: StateBlockProps) {
  return (
    <div className={`${styles.state} ${compact ? styles.stateCompact : ""}`}>
      <span className={styles.stateIcon} aria-hidden="true">
        {icon}
      </span>
      <div className={styles.stateTitle}>{title}</div>
      {hint ? <div className={styles.stateHint}>{hint}</div> : null}
      {action}
    </div>
  );
}

interface RoleEmptyStateProps {
  /** True when a search or filter is active and matched nothing. */
  filtered?: boolean;
  action?: ReactNode;
  compact?: boolean;
  /** Overrides the default title, for tables that are not the role list. */
  title?: string;
  hint?: string;
}

/** Empty state of the role list, the permission selector and the user tables. */
export function RoleEmptyState({
  filtered = false,
  action,
  compact = false,
  title,
  hint,
}: RoleEmptyStateProps) {
  const { t } = useTranslation();
  return (
    <StateBlock
      compact={compact}
      icon={filtered ? <SearchX size={32} /> : <Inbox size={32} />}
      title={
        title ??
        t(
          filtered
            ? "tenantResources.roles.emptyFilteredTitle"
            : "tenantResources.roles.emptyTitle"
        )
      }
      hint={
        hint ??
        t(
          filtered
            ? "tenantResources.roles.emptyFilteredHint"
            : "tenantResources.roles.emptyHint"
        )
      }
      action={action}
    />
  );
}

interface RoleErrorStateProps {
  onRetry?: () => void;
  compact?: boolean;
  title?: string;
}

/** Error state with a retry action; replaces the bare antd Empty. */
export function RoleErrorState({
  onRetry,
  compact,
  title,
}: RoleErrorStateProps) {
  const { t } = useTranslation();
  return (
    <StateBlock
      compact={compact}
      icon={<TriangleAlert size={32} />}
      title={title ?? t("tenantResources.roles.errorTitle")}
      hint={t("tenantResources.roles.errorHint")}
      action={
        onRetry ? (
          <Button size="small" onClick={onRetry}>
            {t("common.retry")}
          </Button>
        ) : null
      }
    />
  );
}

/** Skeleton rows shown while a first load has nothing to display yet. */
export function RoleLoadingState({ rows = 4 }: { rows?: number }) {
  const { t } = useTranslation();
  return (
    <div
      className={styles.loadingState}
      role="status"
      aria-label={t("common.loading")}
    >
      <Skeleton
        active
        title={false}
        paragraph={{ rows, width: ["40%", "100%", "92%", "70%", "55%"] }}
      />
    </div>
  );
}
