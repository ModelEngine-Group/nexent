// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Button, Checkbox, Input, Popover, Tooltip } from "antd";
import { ReloadOutlined } from "@ant-design/icons";
import { Plus, Search, Settings } from "lucide-react";
import { useTranslation } from "react-i18next";

import styles from "./role.module.css";
import {
  REQUIRED_ROLE_COLUMNS,
  ROLE_COLUMN_KEYS,
  ROLE_COLUMN_LABEL_KEYS,
  type RoleColumnKey,
} from "./roleConstants";

interface RoleListToolbarProps {
  search: string;
  readOnly: boolean;
  limitReached: boolean;
  refreshing: boolean;
  visibleColumns: RoleColumnKey[];
  onSearchChange: (value: string) => void;
  onSearch: () => void;
  onSearchClear: () => void;
  onRefresh: () => void;
  onVisibleColumnsChange: (keys: RoleColumnKey[]) => void;
  onRestoreColumns: () => void;
  onCreate: () => void;
}

/** Search, refresh, column settings and create action of the role list. */
export default function RoleListToolbar({
  search,
  readOnly,
  limitReached,
  refreshing,
  visibleColumns,
  onSearchChange,
  onSearch,
  onSearchClear,
  onRefresh,
  onVisibleColumnsChange,
  onRestoreColumns,
  onCreate,
}: RoleListToolbarProps) {
  const { t } = useTranslation();

  const columnSettingsContent = (
    <div className={styles.columnSettings}>
      <Checkbox.Group
        style={{ display: "flex", flexDirection: "column", gap: 4 }}
        value={visibleColumns}
        onChange={(values) => onVisibleColumnsChange(values as RoleColumnKey[])}
      >
        {ROLE_COLUMN_KEYS.filter((key) => !(readOnly && key === "actions")).map(
          (key) => (
            <Checkbox
              key={key}
              value={key}
              disabled={REQUIRED_ROLE_COLUMNS.includes(key)}
            >
              {t(ROLE_COLUMN_LABEL_KEYS[key])}
            </Checkbox>
          )
        )}
      </Checkbox.Group>
      <Button type="link" size="small" onClick={onRestoreColumns}>
        {t("tenantResources.roles.columnSettingsRestore")}
      </Button>
    </div>
  );

  return (
    <div className={styles.toolbar}>
      <div className={styles.toolbarSearch}>
        <Input
          allowClear
          className={styles.toolbarSearchInput}
          placeholder={t("tenantResources.roles.search")}
          prefix={<Search size={16} aria-hidden="true" />}
          value={search}
          onChange={(event) => onSearchChange(event.target.value)}
          onClear={onSearchClear}
          onPressEnter={onSearch}
        />
        <Tooltip title={t("tenantResources.roles.refresh")}>
          <Button
            type="text"
            aria-label={t("tenantResources.roles.refresh")}
            icon={<ReloadOutlined spin={refreshing} />}
            onClick={onRefresh}
          />
        </Tooltip>
      </div>
      <div className={styles.toolbarActions}>
        <Popover
          trigger="click"
          placement="bottomRight"
          content={columnSettingsContent}
        >
          <Tooltip title={t("tenantResources.roles.columnSettings")}>
            <Button
              aria-label={t("tenantResources.roles.columnSettings")}
              icon={<Settings size={16} />}
            />
          </Tooltip>
        </Popover>
        {!readOnly && (
          <Tooltip
            title={
              limitReached ? t("tenantResources.roles.limitReached") : undefined
            }
          >
            <Button
              type="primary"
              icon={<Plus size={16} />}
              disabled={limitReached}
              onClick={onCreate}
            >
              {t("tenantResources.roles.create")}
            </Button>
          </Tooltip>
        )}
      </div>
    </div>
  );
}
