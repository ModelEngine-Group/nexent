// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useEffect, useRef, type ReactNode } from "react";

import { Button, Pagination, Table, Tag, Tooltip } from "antd";
import type { ColumnsType, TableProps, TableRef } from "antd/es/table";
import { Copy, Edit, Trash2, UserPlus } from "lucide-react";
import { useTranslation } from "react-i18next";

import ResizableTableHeader from "@/components/table/ResizableTableHeader";
import type { RoleSummary } from "@/services/roleService";

import {
  RoleEmptyState,
  RoleErrorState,
  RoleLoadingState,
} from "./RoleStateViews";
import styles from "./role.module.css";
import {
  MIN_ROLE_COLUMN_WIDTHS,
  ROLE_PAGE_SIZE_OPTIONS,
  canCopyRole,
  canDeleteRole,
  canEditRole,
  type RoleColumnKey,
  type RoleSortField,
  type RoleSortOrder,
  type RoleTypeFilter,
} from "./roleConstants";
import { displayRoleName, formatRoleTimestamp } from "./roleUtils";

interface RoleTableProps {
  roles: RoleSummary[];
  loading: boolean;
  loadFailed: boolean;
  readOnly: boolean;
  roleType: RoleTypeFilter;
  sortBy?: RoleSortField;
  sortOrder: RoleSortOrder;
  visibleColumns: RoleColumnKey[];
  columnWidths: Record<RoleColumnKey, number>;
  page: number;
  pageSize: number;
  total: number;
  /** Applied search keyword, so a new query starts at the top of its rows. */
  keyword: string;
  /** A search keyword or type filter is active. */
  filtered: boolean;
  onResizeColumn: (key: RoleColumnKey, width: number) => void;
  onTableChange: NonNullable<TableProps<RoleSummary>["onChange"]>;
  onPageChange: (page: number, pageSize: number) => void;
  onOpenDetail: (role: RoleSummary) => void;
  onOpenEdit: (role: RoleSummary) => void;
  onOpenBind: (role: RoleSummary) => void;
  onCopy: (role: RoleSummary) => void;
  onDelete: (role: RoleSummary) => void;
  onOpenMembers: (role: RoleSummary) => void;
  onCreate: () => void;
  onRetry: () => void;
}

/** Role list table: resizable columns, header filter and sort, row actions. */
export default function RoleTable({
  roles,
  loading,
  loadFailed,
  readOnly,
  roleType,
  sortBy,
  sortOrder,
  visibleColumns,
  columnWidths,
  page,
  pageSize,
  total,
  keyword,
  filtered,
  onResizeColumn,
  onTableChange,
  onPageChange,
  onOpenDetail,
  onOpenEdit,
  onOpenBind,
  onCopy,
  onDelete,
  onOpenMembers,
  onCreate,
  onRetry,
}: RoleTableProps) {
  const { t } = useTranslation();
  const tableRef = useRef<TableRef>(null);

  // The table body scrolls independently of the pagination bar, so start each
  // new result set at its first row instead of keeping the previous scroll.
  useEffect(() => {
    const body =
      tableRef.current?.nativeElement?.querySelector<HTMLElement>(
        ".ant-table-body"
      );
    if (body) body.scrollTop = 0;
  }, [page, pageSize, keyword, roleType, sortBy, sortOrder]);

  const sortOrderFor = (key: RoleSortField) =>
    sortBy === key ? (sortOrder === "asc" ? "ascend" : "descend") : null;

  const iconAction = (
    key: string,
    label: string,
    icon: ReactNode,
    onClick: () => void
  ) => (
    <Tooltip key={key} title={label}>
      <Button
        type="text"
        size="small"
        aria-label={label}
        icon={icon}
        onClick={onClick}
      />
    </Tooltip>
  );

  const renderRoleActions = (role: RoleSummary) => {
    const actions = [];
    if (canEditRole(role, readOnly)) {
      actions.push(
        iconAction(
          "bind",
          t("tenantResources.roles.bindUsers"),
          <UserPlus size={16} />,
          () => onOpenBind(role)
        ),
        iconAction("edit", t("common.edit"), <Edit size={16} />, () =>
          onOpenEdit(role)
        )
      );
    }
    if (canCopyRole(role, readOnly)) {
      actions.push(
        iconAction(
          "copy",
          t("tenantResources.roles.copy"),
          <Copy size={16} />,
          () => onCopy(role)
        )
      );
    }
    if (canDeleteRole(role, readOnly)) {
      actions.push(
        iconAction("delete", t("common.delete"), <Trash2 size={16} />, () =>
          onDelete(role)
        )
      );
    }
    return actions.length > 0 ? (
      <div className={styles.rowActions}>{actions}</div>
    ) : null;
  };

  const columnDefs: Record<RoleColumnKey, ColumnsType<RoleSummary>[number]> = {
    role_name: {
      title: t("tenantResources.roles.roleName"),
      dataIndex: "role_name",
      key: "role_name",
      render: (_: unknown, role) => (
        <button
          type="button"
          className={styles.nameLink}
          onClick={() => onOpenDetail(role)}
        >
          {displayRoleName(role, t)}
        </button>
      ),
    },
    description: {
      title: t("tenantResources.roles.description"),
      dataIndex: "description",
      key: "description",
      ellipsis: true,
      render: (value: string | undefined) => (
        <span className={styles.cellPrimary}>{value || "-"}</span>
      ),
    },
    type: {
      title: t("tenantResources.roles.type"),
      key: "type",
      filters: [
        { text: t("tenantResources.roles.builtinRole"), value: "builtin" },
        { text: t("tenantResources.roles.customRole"), value: "custom" },
      ],
      filteredValue: roleType === "all" ? null : [roleType],
      filterMultiple: false,
      render: (_: unknown, role) =>
        role.is_builtin ? (
          <Tag bordered>{t("tenantResources.roles.builtin")}</Tag>
        ) : (
          <Tag color="blue" bordered>
            {t("tenantResources.roles.custom")}
          </Tag>
        ),
    },
    user_count: {
      title: t("tenantResources.roles.memberCountShort"),
      dataIndex: "user_count",
      key: "user_count",
      sorter: true,
      sortOrder: sortOrderFor("user_count"),
      render: (_: unknown, role) => (
        <button
          type="button"
          className={styles.memberCount}
          onClick={() => onOpenMembers(role)}
        >
          {role.user_count}
        </button>
      ),
    },
    create_time: {
      title: t("tenantResources.roles.createTime"),
      dataIndex: "create_time",
      key: "create_time",
      sorter: true,
      sortOrder: sortOrderFor("create_time"),
      render: (value: string | undefined) => (
        <span className={styles.cellSecondary}>
          {formatRoleTimestamp(value)}
        </span>
      ),
    },
    update_time: {
      title: t("tenantResources.roles.updateTime"),
      dataIndex: "update_time",
      key: "update_time",
      sorter: true,
      sortOrder: sortOrderFor("update_time"),
      render: (value: string | undefined) => (
        <span className={styles.cellSecondary}>
          {formatRoleTimestamp(value)}
        </span>
      ),
    },
    actions: {
      title: t("common.actions"),
      key: "actions",
      render: (_: unknown, role) => renderRoleActions(role),
    },
  };

  const displayedColumnKeys = visibleColumns.filter(
    (key) => !(readOnly && key === "actions")
  );
  const columns: ColumnsType<RoleSummary> = displayedColumnKeys.map((key) => ({
    ...columnDefs[key],
    width: columnWidths[key],
    onHeaderCell: () =>
      ({
        width: columnWidths[key],
        resizeWidth: columnWidths[key],
        minWidth: MIN_ROLE_COLUMN_WIDTHS[key],
        onResizeWidth: (width: number) => onResizeColumn(key, width),
      }) as never,
  }));
  const tableWidth = displayedColumnKeys.reduce(
    (sum, key) => sum + columnWidths[key],
    0
  );

  const emptyText = loadFailed ? (
    <RoleErrorState onRetry={onRetry} />
  ) : loading && roles.length === 0 ? (
    <RoleLoadingState rows={5} />
  ) : (
    <RoleEmptyState
      filtered={filtered}
      action={
        !readOnly && !filtered ? (
          <Button onClick={onCreate}>
            {t("tenantResources.roles.create")}
          </Button>
        ) : null
      }
    />
  );

  return (
    <>
      <Table<RoleSummary>
        ref={tableRef}
        className={styles.table}
        rowKey="role_id"
        loading={loading && roles.length > 0}
        columns={columns}
        dataSource={roles}
        pagination={false}
        onChange={onTableChange}
        tableLayout="fixed"
        scroll={{ x: tableWidth, y: "100%" }}
        rowClassName={() => styles.row}
        locale={{ emptyText }}
        components={{ header: { cell: ResizableTableHeader } }}
      />
      <div className={styles.paginationBar}>
        <span className={styles.totalText}>
          {t("tenantResources.roles.total", { count: total })}
        </span>
        <Pagination
          current={page}
          pageSize={pageSize}
          total={total}
          showSizeChanger
          showQuickJumper
          pageSizeOptions={ROLE_PAGE_SIZE_OPTIONS}
          onChange={(nextPage, nextPageSize) =>
            onPageChange(nextPage, nextPageSize || pageSize)
          }
        />
      </div>
    </>
  );
}
