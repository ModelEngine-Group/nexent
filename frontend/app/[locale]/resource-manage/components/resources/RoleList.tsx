// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"use client";

import { useState } from "react";

import type { TableProps } from "antd/es/table";

import { useDeployment } from "@/components/providers/deploymentProvider";
import type { RoleSummary } from "@/services/roleService";

import RoleBindDrawer from "./role/RoleBindDrawer";
import RoleDrawer from "./role/RoleDrawer";
import RoleListToolbar from "./role/RoleListToolbar";
import RoleMembersDrawer from "./role/RoleMembersDrawer";
import RoleTable from "./role/RoleTable";
import styles from "./role/role.module.css";
import {
  DEFAULT_ROLE_COLUMNS,
  INITIAL_ROLE_COLUMN_WIDTHS,
  MAX_CUSTOM_ROLES,
  type RoleColumnKey,
  type RoleSortField,
  type RoleSortOrder,
  type RoleTypeFilter,
} from "./role/roleConstants";
import { useRoleEditor } from "./role/useRoleEditor";
import { useRoleListQuery } from "./role/useRoleListQuery";

interface RoleListProps {
  tenantId: string;
  readOnly?: boolean;
  onRolesChanged?: () => void;
}

/**
 * Role management tab: the list plus the create/edit drawer, the member
 * drawer and the bind drawer. Server state lives in useRoleListQuery and
 * draft state in useRoleEditor; this component only wires them together.
 */
export default function RoleList({
  tenantId,
  readOnly = false,
  onRolesChanged,
}: RoleListProps) {
  const { enableAidpKnowledge, enableInvitation, isSpeedMode } =
    useDeployment();
  const query = useRoleListQuery(tenantId, onRolesChanged);
  const editor = useRoleEditor(tenantId, readOnly, query);
  const { params, setParams, rolesQuery } = query;

  const [visibleColumns, setVisibleColumns] =
    useState<RoleColumnKey[]>(DEFAULT_ROLE_COLUMNS);
  const [columnWidths, setColumnWidths] = useState<
    Record<RoleColumnKey, number>
  >(INITIAL_ROLE_COLUMN_WIDTHS);

  const handleTableChange: NonNullable<TableProps<RoleSummary>["onChange"]> = (
    _pagination,
    filters,
    sorter
  ) => {
    const activeSorter = Array.isArray(sorter) ? sorter[0] : sorter;
    const nextType = (filters.type?.[0] as RoleTypeFilter | undefined) || "all";
    const nextSortBy = activeSorter?.order
      ? ((activeSorter.columnKey || activeSorter.field) as RoleSortField)
      : undefined;
    const nextSortOrder: RoleSortOrder =
      activeSorter?.order === "descend" ? "desc" : "asc";
    setParams((previous) => ({
      ...previous,
      page: 1,
      roleType: nextType,
      sortBy: nextSortBy,
      sortOrder: nextSortOrder,
    }));
  };

  const restoreColumns = () => {
    setVisibleColumns(DEFAULT_ROLE_COLUMNS);
    setColumnWidths(INITIAL_ROLE_COLUMN_WIDTHS);
  };

  return (
    <div className={styles.root}>
      <RoleListToolbar
        search={query.search}
        readOnly={readOnly}
        limitReached={query.customCount >= MAX_CUSTOM_ROLES}
        refreshing={rolesQuery.isFetching}
        visibleColumns={visibleColumns}
        onSearchChange={query.setSearch}
        onSearch={query.runSearch}
        onRefresh={() => void rolesQuery.refetch()}
        onVisibleColumnsChange={setVisibleColumns}
        onRestoreColumns={restoreColumns}
        onCreate={() => editor.startCreate()}
      />

      <RoleTable
        roles={query.roles}
        loading={rolesQuery.isFetching}
        loadFailed={rolesQuery.isError}
        readOnly={readOnly}
        roleType={params.roleType}
        sortBy={params.sortBy}
        sortOrder={params.sortOrder}
        visibleColumns={visibleColumns}
        columnWidths={columnWidths}
        page={params.page}
        pageSize={params.pageSize}
        total={query.total}
        filtered={params.keyword !== "" || params.roleType !== "all"}
        onResizeColumn={(key, width) =>
          setColumnWidths((previous) => ({ ...previous, [key]: width }))
        }
        onTableChange={handleTableChange}
        onPageChange={(page, pageSize) =>
          setParams((previous) => ({ ...previous, page, pageSize }))
        }
        onOpenDetail={(role) => void editor.openDetail(role)}
        onOpenEdit={editor.openEdit}
        onOpenBind={editor.openBind}
        onCopy={(role) => void editor.copyRole(role)}
        onDelete={editor.removeRole}
        onOpenMembers={editor.openMembers}
        onCreate={() => editor.startCreate()}
        onRetry={() => void rolesQuery.refetch()}
      />

      <RoleDrawer
        open={editor.drawerOpen}
        mode={editor.drawerMode}
        createStep={editor.createStep}
        detail={editor.detail}
        detailLoading={editor.detailLoading}
        draft={editor.draft}
        catalog={query.catalog}
        actions={query.catalogActions}
        index={query.index}
        editable={editor.editable}
        saving={editor.saving}
        autoAdded={editor.autoAdded}
        catalogFailed={query.catalogQuery.isError}
        tenantId={tenantId}
        roleTags={query.roleTags}
        selectedUserIds={editor.selectedUserIds}
        pickerState={editor.picker}
        onPickerStateChange={editor.patchPicker}
        previewContext={{ enableAidpKnowledge, enableInvitation, isSpeedMode }}
        onDraftChange={editor.setDraft}
        onTogglePermission={editor.togglePermission}
        onBulkPermissions={editor.bulkPermissions}
        onToggleMenu={(pageDef, checked) =>
          editor.toggleMenu(pageDef.route, checked)
        }
        onSetTabHidden={editor.setTabHidden}
        onRestoreTabs={editor.restoreTabs}
        onSelectedUsersChange={editor.setSelectedUserIds}
        onCreateStepChange={editor.setCreateStep}
        onClose={editor.closeDrawer}
        onSave={() => void editor.save()}
        onOpenMembers={editor.openMembers}
      />

      <RoleMembersDrawer
        open={editor.membersOpen}
        role={editor.memberRole}
        tenantId={tenantId}
        roleTags={query.roleTags}
        query={editor.memberQuery}
        onQueryChange={editor.patchMemberQuery}
        elevated={editor.drawerOpen}
        onClose={() => editor.setMembersOpen(false)}
        onChanged={editor.membersChanged}
      />

      <RoleBindDrawer
        open={editor.bindOpen}
        role={editor.bindRole}
        tenantId={tenantId}
        roleTags={query.roleTags}
        selectedUserIds={editor.selectedUserIds}
        binding={editor.binding}
        pickerState={editor.picker}
        onPickerStateChange={editor.patchPicker}
        onSelectedChange={editor.setSelectedUserIds}
        onClose={() => editor.setBindOpen(false)}
        onSubmit={() => void editor.bindSelectedUsers()}
      />
    </div>
  );
}
