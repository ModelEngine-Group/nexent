// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Alert,
  Button,
  Input,
  Modal,
  Table,
  Tag,
  Tooltip,
  Typography,
  message,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import { Plus, UserMinus } from "lucide-react";
import { UserIdentity } from "@/components/auth/UserIdentity";
import { UserIdentityLabel } from "@/components/auth/UserIdentityLabel";
import { useUserDisplayName } from "@/hooks/auth/useUserDisplayName";
import { useUserList } from "@/hooks/user/useUserList";
import { useConfirmModal } from "@/hooks/useConfirmModal";
import { getRoleColor } from "@/lib/auth";
import { roleLabelKey } from "@/lib/roles";
import {
  addUserToGroup,
  getGroupMembers,
  removeUserFromGroup,
  type Group,
} from "@/services/groupService";
import type { User } from "@/services/userService";
import { getTenantResourceLimitMessage } from "@/const/errorMessageI18n";

interface GroupMembersPanelProps {
  group: Group;
  tenantId: string | null;
  canManage: boolean;
  /** Notify the owner to refresh tree counts and user rows after a change. */
  onChanged: () => void;
}

const { Text } = Typography;

/** Rows per page of the add-member picker table. */
const ADD_MEMBERS_PAGE_SIZE = 10;

/** Width of the add-member dialog; wide enough for email/name/role columns. */
const ADD_MEMBERS_MODAL_WIDTH = 720;

/**
 * Width of the picker search box, in px.
 *
 * Inline rather than a Tailwind `w-*` class: antd injects
 * `.ant-input-search { width: 100% }` through cssinjs without a cascade layer,
 * and unlayered styles beat Tailwind v4's `@layer utilities`, so a `w-64`
 * class is silently dropped and the box fills the whole row.
 */
const ADD_MEMBERS_SEARCH_WIDTH = 320;

/**
 * Direct-membership tab of the group detail pane: lists users who directly
 * joined this group (child-group members are excluded by the backend), with
 * add/remove operations reusing the existing member endpoints. No pagination,
 * matching the previous member window.
 */
export default function GroupMembersPanel({
  group,
  tenantId,
  canManage,
  onChanged,
}: GroupMembersPanelProps) {
  const { t } = useTranslation("common");
  const displayName = useUserDisplayName();
  const { confirm } = useConfirmModal();
  const queryClient = useQueryClient();
  const [addOpen, setAddOpen] = useState(false);
  const [selectedUserIds, setSelectedUserIds] = useState<string[]>([]);
  const [userSearch, setUserSearch] = useState("");
  const [userPage, setUserPage] = useState(1);
  const [submitting, setSubmitting] = useState(false);

  // Only the add-member picker needs the unpaginated tenant user list.
  const { data: userData, isLoading: usersLoading } = useUserList(
    canManage ? tenantId : null
  );
  const allUsers = useMemo(() => userData?.users ?? [], [userData]);

  const membersQuery = useQuery({
    queryKey: ["group-members", group.group_id],
    queryFn: () => getGroupMembers(group.group_id),
  });
  const members = useMemo(() => membersQuery.data ?? [], [membersQuery.data]);
  const refreshMembers = () =>
    queryClient.invalidateQueries({
      queryKey: ["group-members", group.group_id],
    });

  const memberIds = useMemo(
    () => new Set(members.map((member) => member.id)),
    [members]
  );
  const availableUsers = useMemo(
    () => allUsers.filter((user) => !memberIds.has(user.id)),
    [allUsers, memberIds]
  );
  const filteredUsers = useMemo(() => {
    const keyword = userSearch.trim().toLowerCase();
    if (!keyword) return availableUsers;
    return availableUsers.filter(
      (user) =>
        user.username?.toLowerCase().includes(keyword) ||
        user.cas_username?.toLowerCase().includes(keyword)
    );
  }, [availableUsers, userSearch]);

  const closeAdd = () => {
    setAddOpen(false);
    setSelectedUserIds([]);
    setUserSearch("");
    setUserPage(1);
  };

  const handleAdd = async () => {
    setSubmitting(true);
    try {
      for (const userId of selectedUserIds) {
        await addUserToGroup(group.group_id, userId);
      }
      message.success(t("tenantResources.groups.updated"));
      closeAdd();
      await refreshMembers();
      onChanged();
    } catch (error) {
      message.error(
        getTenantResourceLimitMessage(error, t) ||
          (error instanceof Error
            ? error.message
            : t("tenantResources.groups.updateFailed"))
      );
    } finally {
      setSubmitting(false);
    }
  };

  const handleRemove = (member: User) => {
    confirm({
      title: t("tenantResources.groups.removeMemberConfirm", {
        name: displayName(member.cas_username, member.username),
      }),
      content: "",
      okText: t("common.confirm"),
      cancelText: t("common.cancel"),
      onOk: async () => {
        try {
          await removeUserFromGroup(group.group_id, member.id);
          message.success(t("tenantResources.groups.updated"));
          await refreshMembers();
          onChanged();
        } catch (error) {
          message.error(
            error instanceof Error
              ? error.message
              : t("tenantResources.groups.updateFailed")
          );
        }
      },
    });
  };

  const columns: ColumnsType<User> = useMemo(
    () => [
      {
        title: <UserIdentityLabel emailLabelKey="common.email" />,
        dataIndex: "username",
        key: "username",
        render: (value: string) => value || "-",
      },
      {
        title: t("tenantResources.groups.memberName"),
        dataIndex: "cas_username",
        key: "cas_username",
        width: "22%",
        render: (value: string | null | undefined) => (
          <UserIdentity casUsername={value} fallback="-" />
        ),
      },
      {
        title: t("tenantResources.users.role"),
        dataIndex: "role",
        key: "role",
        width: "22%",
        render: (role: string, record: User) => (
          <div className="flex flex-wrap gap-1">
            {(record.roles ?? [role]).map((value) => (
              <Tag key={value} color={getRoleColor(value)}>
                {t(roleLabelKey(value))}
              </Tag>
            ))}
          </div>
        ),
      },
      ...(canManage
        ? [
            {
              title: t("common.actions"),
              key: "actions",
              width: 70,
              align: "right" as const,
              render: (_: unknown, record: User) => (
                <Tooltip title={t("tenantResources.groups.removeMember")}>
                  <Button
                    type="text"
                    size="small"
                    danger
                    aria-label={t("tenantResources.groups.removeMember")}
                    icon={<UserMinus className="h-4 w-4" />}
                    onClick={() => handleRemove(record)}
                  />
                </Tooltip>
              ),
            } as ColumnsType<User>[number],
          ]
        : []),
    ],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [t, canManage, group.group_id, displayName]
  );

  // Picker columns: same fields as the member table minus the row actions.
  const pickerColumns: ColumnsType<User> = useMemo(
    () => [
      {
        title: <UserIdentityLabel emailLabelKey="common.email" />,
        dataIndex: "username",
        key: "username",
        render: (value: string) => value || "-",
      },
      {
        title: t("tenantResources.groups.memberName"),
        dataIndex: "cas_username",
        key: "cas_username",
        width: "22%",
        render: (value: string | null | undefined) => (
          <UserIdentity casUsername={value} fallback="-" />
        ),
      },
      {
        title: t("tenantResources.users.role"),
        dataIndex: "role",
        key: "role",
        width: "24%",
        render: (role: string, record: User) => (
          <div className="flex flex-wrap gap-1">
            {(record.roles ?? [role]).map((value) => (
              <Tag key={value} color={getRoleColor(value)}>
                {t(roleLabelKey(value))}
              </Tag>
            ))}
          </div>
        ),
      },
    ],
    [t]
  );

  return (
    <div className="flex flex-col gap-3">
      {canManage && (
        <div className="flex justify-end">
          <Button
            type="primary"
            icon={<Plus className="h-4 w-4" />}
            onClick={() => {
              setSelectedUserIds([]);
              setUserSearch("");
              setUserPage(1);
              setAddOpen(true);
            }}
          >
            {t("tenantResources.groups.addMember")}
          </Button>
        </div>
      )}
      {membersQuery.isError && (
        <Alert
          type="error"
          showIcon
          message={t("tenantResources.groups.loadMembersFailed")}
        />
      )}
      <Table
        rowKey="id"
        size="small"
        loading={membersQuery.isLoading}
        dataSource={members}
        columns={columns}
        pagination={false}
        locale={{ emptyText: t("tenantResources.groups.noMembers") }}
      />
      <Text type="secondary" className="text-xs">
        {t("tenantResources.groups.memberNote", { name: group.group_name })}
      </Text>

      <Modal
        title={t("tenantResources.groups.addMember")}
        open={addOpen}
        onOk={handleAdd}
        onCancel={closeAdd}
        okText={t("common.confirm")}
        cancelText={t("common.cancel")}
        confirmLoading={submitting}
        okButtonProps={{ disabled: selectedUserIds.length === 0 }}
        width={ADD_MEMBERS_MODAL_WIDTH}
        destroyOnHidden
      >
        <div className="mb-3 flex items-center justify-between gap-3">
          <Input.Search
            allowClear
            style={{ width: ADD_MEMBERS_SEARCH_WIDTH }}
            placeholder={t("tenantResources.groups.searchEmailOrName")}
            value={userSearch}
            onChange={(event) => {
              setUserPage(1);
              setUserSearch(event.target.value);
            }}
          />
          <Text type="secondary" className="shrink-0 text-xs">
            {t("tenantResources.groups.selectedUserCount", {
              count: selectedUserIds.length,
            })}
          </Text>
        </div>
        <Table
          rowKey="id"
          size="small"
          loading={usersLoading}
          dataSource={filteredUsers}
          columns={pickerColumns}
          rowSelection={{
            selectedRowKeys: selectedUserIds,
            onChange: (keys) => setSelectedUserIds(keys as string[]),
            preserveSelectedRowKeys: true,
          }}
          pagination={{
            current: userPage,
            pageSize: ADD_MEMBERS_PAGE_SIZE,
            showSizeChanger: false,
            onChange: (page) => setUserPage(page),
          }}
        />
      </Modal>
    </div>
  );
}
