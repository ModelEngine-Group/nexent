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
import { Check, ListChecks, Plus, UserMinus, X } from "lucide-react";
import { UserIdentity } from "@/components/auth/UserIdentity";
import { UserIdentityLabel } from "@/components/auth/UserIdentityLabel";
import GroupTreeSelect from "@/components/group/GroupTreeSelect";
import SelectionActionBar from "./SelectionActionBar";
import { useUserDisplayName } from "@/hooks/auth/useUserDisplayName";
import { useUserList } from "@/hooks/user/useUserList";
import { useConfirmModal } from "@/hooks/useConfirmModal";
import { getRoleColor } from "@/lib/auth";
import { roleLabelKey } from "@/lib/roles";
import {
  addUserToGroups,
  getGroupMembers,
  removeUserFromGroup,
  updateGroupMembers,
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
 *
 * Batch operations:
 * - Remove: the member table gets a checkbox column and a bulk action bar, so
 *   several direct members can be unbound in one confirmation.
 * - Add: the picker keeps its multi-select, and the dialog additionally takes a
 *   list of target groups so the same users can join several groups at once.
 *
 * This panel owns its own selection mode rather than borrowing the tree's
 * edit mode. A switch on the left of the page turning on checkboxes inside the
 * right-hand table reads as an unrelated side effect; a toggle sitting next to
 * "Add member" is self-explanatory. Leaving the mode clears the selection, so
 * a later click can never act on rows that were ticked in an earlier session.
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
  const [targetGroupIds, setTargetGroupIds] = useState<number[]>([]);
  const [userSearch, setUserSearch] = useState("");
  const [userPage, setUserPage] = useState(1);
  const [submitting, setSubmitting] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [selectMode, setSelectMode] = useState(false);
  // The selection is scoped to the group it was made in rather than reset by
  // an effect: keys of the previously viewed group would otherwise survive the
  // switch, and the bar would report "N members selected" while none of them
  // exist in the current table. Reading a stale scope yields an empty list, so
  // the bulk remove can never act on members that are no longer displayed.
  const [memberSelection, setMemberSelection] = useState<{
    scope: string;
    ids: string[];
  }>({ scope: "", ids: [] });
  const selectionScope = `${group.group_id}:${selectMode}`;
  const selectedMemberIds =
    memberSelection.scope === selectionScope ? memberSelection.ids : [];
  const setSelectedMemberIds = (ids: string[]) =>
    setMemberSelection({ scope: selectionScope, ids });

  const leaveSelectMode = () => {
    setSelectMode(false);
    setMemberSelection({ scope: "", ids: [] });
  };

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
  // While every target group already contains a user, that user is already
  // fully covered and is hidden. As soon as one extra group is picked the
  // filter must relax to "not in every target", otherwise the users this
  // dialog exists to move would disappear the moment a second group is added.
  const fullyCoveredIds = useMemo(() => {
    if (targetGroupIds.length <= 1) return memberIds;
    const covered = new Set<string>();
    for (const user of allUsers) {
      const userGroups = new Set(user.group_ids ?? []);
      if (targetGroupIds.every((groupId) => userGroups.has(groupId))) {
        covered.add(user.id);
      }
    }
    return covered;
  }, [allUsers, memberIds, targetGroupIds]);
  const availableUsers = useMemo(
    () => allUsers.filter((user) => !fullyCoveredIds.has(user.id)),
    [allUsers, fullyCoveredIds]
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
    setTargetGroupIds([]);
    setUserSearch("");
    setUserPage(1);
  };

  /**
   * Add every selected user to every target group.
   *
   * The backend endpoint is user-centric (1 user -> N groups) and reports a
   * per-group `error` row instead of failing the whole call, so the users are
   * looped here and the failed rows of all users are counted together.
   */
  const handleAdd = async () => {
    if (selectedUserIds.length === 0 || targetGroupIds.length === 0) return;
    setSubmitting(true);
    try {
      let failed = 0;
      for (const userId of selectedUserIds) {
        const results = await addUserToGroups(userId, targetGroupIds);
        failed += results.filter((item) => Boolean(item.error)).length;
      }
      if (failed > 0) {
        message.warning(
          t("tenantResources.groups.batchAddPartialFailed", { count: failed })
        );
      } else {
        message.success(t("tenantResources.groups.updated"));
      }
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

  /**
   * Unbind every selected member from this group in one request.
   *
   * PUT /groups/{id}/members replaces the whole direct-member list, so sending
   * the remaining ids removes the selection atomically instead of firing one
   * DELETE per row.
   */
  const handleBatchRemove = () => {
    const removingIds = new Set(selectedMemberIds);
    const remainingIds = members
      .filter((member) => !removingIds.has(member.id))
      .map((member) => member.id);
    confirm({
      title: t("tenantResources.groups.batchRemoveConfirm", {
        name: group.group_name,
        count: selectedMemberIds.length,
      }),
      content: "",
      okText: t("common.confirm"),
      cancelText: t("common.cancel"),
      onOk: async () => {
        setRemoving(true);
        try {
          await updateGroupMembers(group.group_id, remainingIds);
          message.success(
            t("tenantResources.groups.batchRemoveDone", {
              count: selectedMemberIds.length,
            })
          );
          setSelectedMemberIds([]);
          await refreshMembers();
          onChanged();
        } catch (error) {
          message.error(
            error instanceof Error
              ? error.message
              : t("tenantResources.groups.updateFailed")
          );
        } finally {
          setRemoving(false);
        }
      },
    });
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

  const hasSelection = selectedMemberIds.length > 0;

  return (
    <div className="flex flex-col gap-3">
      {canManage && (
        <div className="flex items-center justify-between gap-3">
          {/* Selection mode replaces the plain action row: while it is on, the
              add-member button yields to the selection bar so the two never
              compete for the same slot. */}
          {selectMode ? (
            <SelectionActionBar
              className="min-w-0 flex-1"
              active={hasSelection}
              status={
                hasSelection
                  ? t("tenantResources.groups.selectedMemberCount", {
                      count: selectedMemberIds.length,
                    })
                  : t("tenantResources.groups.selectMembersFirst")
              }
              actions={
                hasSelection && (
                  <Button
                    danger
                    size="small"
                    icon={<UserMinus className="h-3.5 w-3.5" />}
                    loading={removing}
                    onClick={handleBatchRemove}
                  >
                    {t("tenantResources.groups.removeMember")}
                  </Button>
                )
              }
              extra={
                <>
                  {hasSelection && (
                    <Tooltip title={t("tenantResources.groups.clearSelection")}>
                      <Button
                        size="small"
                        type="text"
                        aria-label={t("tenantResources.groups.clearSelection")}
                        icon={<X className="h-3.5 w-3.5" />}
                        onClick={() => setSelectedMemberIds([])}
                      />
                    </Tooltip>
                  )}
                  <Button
                    size="small"
                    type="text"
                    icon={<Check className="h-3.5 w-3.5" />}
                    onClick={leaveSelectMode}
                  >
                    {t("tenantResources.groups.exitEditMode")}
                  </Button>
                </>
              }
            />
          ) : (
            <Button
              size="small"
              type="text"
              icon={<ListChecks className="h-4 w-4" />}
              onClick={() => setSelectMode(true)}
            >
              {t("tenantResources.groups.memberBatchMode")}
            </Button>
          )}
          {!selectMode && (
            <Button
              type="primary"
              icon={<Plus className="h-4 w-4" />}
              onClick={() => {
                setSelectedUserIds([]);
                setTargetGroupIds([group.group_id]);
                setUserSearch("");
                setUserPage(1);
                setAddOpen(true);
              }}
            >
              {t("tenantResources.groups.addMember")}
            </Button>
          )}
        </div>
      )}
      {membersQuery.isError && (
        <Alert
          type="error"
          showIcon
          title={t("tenantResources.groups.loadMembersFailed")}
        />
      )}
      <Table
        rowKey="id"
        size="small"
        loading={membersQuery.isLoading}
        dataSource={members}
        columns={columns}
        rowSelection={
          canManage && selectMode
            ? {
                selectedRowKeys: selectedMemberIds,
                onChange: (keys) => setSelectedMemberIds(keys as string[]),
              }
            : undefined
        }
        pagination={false}
        locale={{ emptyText: t("tenantResources.groups.noMembers") }}
      />
      <Text type="secondary" className="text-xs">
        {t("tenantResources.groups.memberNote", { name: group.group_name })}
      </Text>

      <Modal
        centered
        title={t("tenantResources.groups.addMember")}
        open={addOpen}
        onOk={handleAdd}
        onCancel={closeAdd}
        okText={t("common.confirm")}
        cancelText={t("common.cancel")}
        confirmLoading={submitting}
        okButtonProps={{
          disabled: selectedUserIds.length === 0 || targetGroupIds.length === 0,
        }}
        width={ADD_MEMBERS_MODAL_WIDTH}
        destroyOnHidden
      >
        <div className="mb-3 flex flex-col gap-1">
          <div className="mb-1 text-sm">
            {t("tenantResources.groups.targetGroups")}
          </div>
          <GroupTreeSelect
            tenantId={tenantId}
            multiple
            value={targetGroupIds}
            onChange={(value) => setTargetGroupIds((value as number[]) ?? [])}
            placeholder={t("tenantResources.groups.selectTargetGroups")}
          />
          <Text type="secondary" className="text-xs">
            {t("tenantResources.groups.targetGroupsHint")}
          </Text>
        </div>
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
