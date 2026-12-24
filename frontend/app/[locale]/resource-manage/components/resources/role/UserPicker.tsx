// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Button, Input, Pagination, Table, Tag, Tooltip } from "antd";
import type { ColumnsType } from "antd/es/table";
import { Search } from "lucide-react";
import { useTranslation } from "react-i18next";

import { buildDisplayNameMap } from "@/hooks/group/groupDisplay";
import { useGroupTree } from "@/hooks/group/useGroupTree";
import { listUsers, type User } from "@/services/userService";

import { RoleEmptyState, RoleErrorState } from "./RoleStateViews";
import styles from "./role.module.css";
import { USER_PICKER_PAGE_SIZE } from "./roleConstants";

export interface RoleTagLabels {
  labelFor: (role: string, names?: Record<string, string>) => string;
  isCustom: (role: string) => boolean;
}

/** Query state of the user picker; kept by the caller so it survives steps. */
export interface UserPickerState {
  search: string;
  keyword: string;
  page: number;
  groupIds: number[];
}

export function createUserPickerState(): UserPickerState {
  return { search: "", keyword: "", page: 1, groupIds: [] };
}

/**
 * User-group column with a searchable header filter, shared by the candidate
 * picker and the member list.
 */
export function useGroupColumn(
  tenantId: string,
  enabled: boolean,
  groupIds: number[]
) {
  const { t } = useTranslation();
  const { flat: groups, isError: groupLoadFailed } = useGroupTree(tenantId, {
    enabled,
  });
  const groupNames = buildDisplayNameMap(groups);

  return {
    title: groupLoadFailed ? (
      <Tooltip title={t("tenantResources.invitation.loadGroupsFailed")}>
        {t("tenantResources.users.userGroup")}
      </Tooltip>
    ) : (
      t("tenantResources.users.userGroup")
    ),
    filters: groupLoadFailed
      ? undefined
      : Array.from(groupNames, ([id, name]) => ({ text: name, value: id })),
    filterSearch: true,
    filteredValue: groupIds.length ? groupIds : null,
    dataIndex: "group_ids",
    key: "group_ids",
    width: "27%",
    render: (ids?: number[]) => {
      const labels = (ids ?? []).flatMap((id) => groupNames.get(id) ?? []);
      if (!labels.length) return "—";
      return (
        <Tooltip title={labels.join("、")}>
          <span className={styles.groupCell}>{labels.join("、")}</span>
        </Tooltip>
      );
    },
  };
}

interface RoleUserTagsProps {
  roles: string[];
  names?: Record<string, string>;
  roleTags: RoleTagLabels;
  maxVisible?: number;
}

/** Role tags of a user row: the first few inline, the rest behind a "+N". */
export function RoleUserTags({
  roles,
  names,
  roleTags,
  maxVisible = 2,
}: RoleUserTagsProps) {
  const visible = roles.slice(0, maxVisible);
  const hidden = roles.slice(maxVisible);
  const labelFor = (role: string) => roleTags.labelFor(role, names);
  return (
    <div className={styles.roleTags}>
      {visible.map((role) => (
        <Tag
          key={role}
          color={roleTags.isCustom(role) ? "blue" : undefined}
          bordered
        >
          {labelFor(role)}
        </Tag>
      ))}
      {hidden.length > 0 ? (
        <Tooltip title={hidden.map(labelFor).join("、")}>
          <Tag bordered>+{hidden.length}</Tag>
        </Tooltip>
      ) : null}
    </div>
  );
}

interface UserPickerProps {
  tenantId: string;
  roleTags: RoleTagLabels;
  selectedUserIds: string[];
  onSelectedChange: (ids: string[]) => void;
  state: UserPickerState;
  onStateChange: (patch: Partial<UserPickerState>) => void;
  /** Fetch candidates only while a picker is on screen. */
  enabled: boolean;
}

/** Searchable, group-filterable list of tenant users to add to a role. */
export default function UserPicker({
  tenantId,
  roleTags,
  selectedUserIds,
  onSelectedChange,
  state,
  onStateChange,
  enabled,
}: UserPickerProps) {
  const { t } = useTranslation();
  const groupColumn = useGroupColumn(tenantId, enabled, state.groupIds);

  const candidates = useQuery({
    queryKey: [
      "users",
      tenantId,
      "role-picker",
      state.page,
      state.keyword,
      state.groupIds,
    ],
    enabled,
    queryFn: () =>
      listUsers(tenantId, state.page, USER_PICKER_PAGE_SIZE, {
        search: state.keyword,
        groupIds: state.groupIds,
      }),
    refetchOnMount: "always",
    gcTime: 0,
    // Rows stay on screen while a filter or page change reloads them.
    placeholderData: keepPreviousData,
  });

  const searchCandidates = () =>
    onStateChange({ keyword: state.search.trim(), page: 1 });

  const columns: ColumnsType<User> = [
    {
      title: t("tenantResources.users.email"),
      key: "email",
      render: (_: unknown, user: User) => (
        <span className="break-all">{user.email || user.username}</span>
      ),
    },
    groupColumn,
    {
      title: t("tenantResources.roles.currentRole"),
      key: "currentRole",
      width: "30%",
      render: (_: unknown, user: User) => (
        <RoleUserTags
          roles={(user.roles?.length ? user.roles : [user.role]).filter(
            Boolean
          )}
          names={user.role_names}
          roleTags={roleTags}
        />
      ),
    },
  ];

  return (
    <>
      <div className={styles.pickerToolbar}>
        <Input
          allowClear
          className={styles.pickerSearch}
          placeholder={t("tenantResources.roles.searchEmail")}
          prefix={<Search size={14} aria-hidden="true" />}
          value={state.search}
          onChange={(event) => {
            const value = event.target.value;
            onStateChange(
              value
                ? { search: value }
                : { search: value, keyword: "", page: 1 }
            );
          }}
          onPressEnter={searchCandidates}
        />
        <Button onClick={searchCandidates}>{t("common.search")}</Button>
      </div>
      <Table<User>
        rowKey="id"
        size="small"
        tableLayout="fixed"
        loading={candidates.isFetching}
        locale={{
          emptyText: candidates.isError ? (
            <RoleErrorState
              compact
              title={t("tenantResources.roles.loadFailed")}
              onRetry={() => void candidates.refetch()}
            />
          ) : candidates.isFetching ? null : (
            <RoleEmptyState
              compact
              filtered={state.keyword !== "" || state.groupIds.length > 0}
              title={t("tenantResources.roles.noUsersTitle")}
              hint={t("tenantResources.roles.noUsersHint")}
            />
          ),
        }}
        onChange={(_, filters) => {
          onStateChange({
            groupIds: (filters.group_ids ?? []).map(Number),
            keyword: state.search.trim(),
            page: 1,
          });
        }}
        dataSource={candidates.data?.users ?? []}
        pagination={false}
        rowSelection={{
          selectedRowKeys: selectedUserIds,
          preserveSelectedRowKeys: true,
          hideSelectAll: true,
          onChange: (keys) => onSelectedChange(keys.map(String)),
        }}
        columns={columns}
      />
      <div className={styles.pickerFooter}>
        <span className={styles.totalText}>
          {t("tenantResources.roles.total", {
            count: candidates.data?.total ?? 0,
          })}
          {selectedUserIds.length > 0 &&
            " · " +
              t("tenantResources.roles.selectedUsers", {
                count: selectedUserIds.length,
              })}
        </span>
        <Pagination
          current={state.page}
          pageSize={USER_PICKER_PAGE_SIZE}
          total={candidates.data?.total ?? 0}
          showSizeChanger={false}
          showQuickJumper
          onChange={(page) => onStateChange({ page })}
        />
      </div>
    </>
  );
}
