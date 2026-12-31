// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState } from "react";

import {
  keepPreviousData,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { App, Button, Drawer, Pagination, Table, Tooltip } from "antd";
import type { ColumnsType } from "antd/es/table";
import { UserMinus } from "lucide-react";
import { useTranslation } from "react-i18next";

import { useUserDisplayName } from "@/hooks/auth/useUserDisplayName";
import {
  getRoleUsers,
  unbindRoleUser,
  type RoleSummary,
  type RoleUser,
} from "@/services/roleService";

import { RoleEmptyState, RoleErrorState } from "./RoleStateViews";
import styles from "./role.module.css";
import { MEMBER_PAGE_SIZE_OPTIONS } from "./roleConstants";
import { displayRoleName, localizeError } from "./roleUtils";
import { RoleUserTags, useGroupColumn, type RoleTagLabels } from "./UserPicker";

/** Paging and group filter of the member list; kept by the caller. */
export interface MemberQuery {
  page: number;
  pageSize: number;
  groupIds: number[];
}

interface RoleMembersDrawerProps {
  open: boolean;
  role: RoleSummary | null;
  tenantId: string;
  roleTags: RoleTagLabels;
  query: MemberQuery;
  onQueryChange: (patch: Partial<MemberQuery>) => void;
  /** Keep the drawer above the role drawer when both are open. */
  elevated: boolean;
  onClose: () => void;
  /** Called after a member was removed so the list and counts can refresh. */
  onChanged: (roleId: string) => Promise<void> | void;
}

/** Member list of one role, with group filter, paging and unbind. */
export default function RoleMembersDrawer({
  open,
  role,
  tenantId,
  roleTags,
  query,
  onQueryChange,
  elevated,
  onClose,
  onChanged,
}: RoleMembersDrawerProps) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const displayName = useUserDisplayName();
  const queryClient = useQueryClient();
  const [unbindingUserId, setUnbindingUserId] = useState<string | null>(null);
  const groupColumn = useGroupColumn(tenantId, open && !!role, query.groupIds);

  const members = useQuery({
    queryKey: [
      "role-members",
      tenantId,
      role?.role_id,
      query.page,
      query.pageSize,
      query.groupIds,
    ],
    enabled: open && !!role,
    queryFn: () =>
      getRoleUsers(
        role!.role_id,
        tenantId,
        query.page,
        query.pageSize,
        query.groupIds
      ),
    gcTime: 0,
    // Rows stay on screen while a filter or page change reloads them.
    placeholderData: keepPreviousData,
  });
  const rows = members.data?.data ?? [];
  const total = members.data?.total ?? 0;

  const unbindMember = async (row: RoleUser) => {
    if (!role) return;
    setUnbindingUserId(row.user_id);
    try {
      await unbindRoleUser(role.role_id, tenantId, row.user_id);
      message.success(t("tenantResources.roles.unbindSuccess"));
      // Stepping back avoids landing on an empty last page.
      if (rows.length === 1 && query.page > 1) {
        onQueryChange({ page: query.page - 1 });
      }
      await Promise.all([
        onChanged(role.role_id),
        queryClient.invalidateQueries({
          queryKey: ["role-members", tenantId, role.role_id],
        }),
      ]);
    } catch (error) {
      message.error(
        localizeError((error as Error)?.message || "", t) ||
          t("tenantResources.roles.loadFailed")
      );
    } finally {
      setUnbindingUserId(null);
    }
  };

  const columns: ColumnsType<RoleUser> = [
    {
      title: t("common.username"),
      key: "display_name",
      render: (_: unknown, row: RoleUser) => (
        <span className="font-medium break-all">
          {row.display_name?.trim() ||
            displayName(row.cas_username, "-")}
        </span>
      ),
    },
    {
      title: t("tenantResources.users.email"),
      key: "email",
      render: (_: unknown, row: RoleUser) => (
        <span className="break-all">{row.email || "-"}</span>
      ),
    },
    groupColumn,
    {
      title: t("tenantResources.roles.currentRole"),
      key: "roles",
      render: (_: unknown, row: RoleUser) => (
        <RoleUserTags
          roles={row.roles}
          names={row.role_names}
          roleTags={roleTags}
        />
      ),
    },
    ...(role && !role.is_builtin
      ? [
          {
            title: t("common.actions"),
            key: "actions",
            width: 96,
            render: (_: unknown, row: RoleUser) => (
              <Tooltip title={t("tenantResources.roles.unbindUser")}>
                <Button
                  type="text"
                  size="small"
                  aria-label={t("tenantResources.roles.unbindUser")}
                  icon={<UserMinus size={16} />}
                  loading={unbindingUserId === row.user_id}
                  onClick={() => void unbindMember(row)}
                />
              </Tooltip>
            ),
          },
        ]
      : []),
  ];

  return (
    <Drawer
      open={open}
      onClose={onClose}
      title={
        role
          ? `${displayRoleName(role, t)} · ${t("tenantResources.roles.members")}`
          : t("tenantResources.roles.members")
      }
      width={880}
      zIndex={elevated ? 1100 : undefined}
      footer={null}
    >
      <div className={styles.root}>
        <Table<RoleUser>
          tableLayout="fixed"
          locale={{
            emptyText: members.isError ? (
              <RoleErrorState
                compact
                title={t("tenantResources.roles.loadFailed")}
                onRetry={() => void members.refetch()}
              />
            ) : members.isFetching ? null : (
              <RoleEmptyState
                compact
                filtered={query.groupIds.length > 0}
                title={t("tenantResources.roles.noMembersTitle")}
                hint={t("tenantResources.roles.noMembersHint")}
              />
            ),
          }}
          rowKey="user_id"
          size="small"
          loading={members.isFetching}
          onChange={(_, filters) =>
            onQueryChange({
              groupIds: (filters.group_ids ?? []).map(Number),
              page: 1,
            })
          }
          dataSource={rows}
          pagination={false}
          columns={columns}
        />
        <div className={styles.pickerFooter}>
          <span className={styles.totalText}>
            {t("tenantResources.roles.total", { count: total })}
          </span>
          <Pagination
            current={query.page}
            pageSize={query.pageSize}
            total={total}
            showSizeChanger
            showQuickJumper
            pageSizeOptions={MEMBER_PAGE_SIZE_OPTIONS}
            onChange={(page, pageSize) =>
              onQueryChange({ page, pageSize: pageSize || query.pageSize })
            }
          />
        </div>
      </div>
    </Drawer>
  );
}
