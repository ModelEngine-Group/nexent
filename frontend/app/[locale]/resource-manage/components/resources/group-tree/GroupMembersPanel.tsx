// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Alert,
  Button,
  Input,
  Modal,
  Segmented,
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
import {
  buildDisplayNameMap,
  getDescendantIds,
} from "@/hooks/group/groupDisplay";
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

/** Which memberships the table lists. */
type MemberScope = "direct" | "subtree";

/**
 * One row of the subtree table: a user plus every group inside the selected
 * subtree that they joined directly. A user who sits in three departments is
 * still one row — repeating them per group would make the table read as if
 * three different people shared one mailbox.
 */
interface SubtreeMemberRow {
  user: User;
  groupIds: number[];
}

interface GroupMembersPanelProps {
  group: Group;
  tenantId: string | null;
  canManage: boolean;
  /** Every group of the tenant, used to resolve descendants and display names. */
  flatGroups: Group[];
  /** Jump the tree to another group, used by the "group" tags of a row. */
  onSelectGroup?: (groupId: number) => void;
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
 * Membership tab of the group detail pane.
 *
 * Two scopes, because "who is in this department" and "who can see what this
 * department sees" are different questions and the backend only answers the
 * first one:
 * - direct: users who joined this group itself. The only scope that supports
 *   add/remove, since those endpoints act on the group's own membership rows.
 * - subtree: this group plus every descendant. Read-only, assembled on the
 *   client from one members request per group, because the backend has no
 *   endpoint that walks the hierarchy.
 *
 * Subtree rows are deduplicated by user: someone in three child departments is
 * one row carrying all three group tags, not three identical rows.
 *
 * Batch operations (direct scope only):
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
  flatGroups,
  onSelectGroup,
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
  // null means "not chosen yet for this group": the scope then falls back to a
  // default derived from the data, so a department that only holds people in
  // its child groups opens on those people instead of on an empty table.
  const [scopeChoice, setScopeChoice] = useState<MemberScope | null>(null);
  const [prevGroupId, setPrevGroupId] = useState(group.group_id);
  if (prevGroupId !== group.group_id) {
    setPrevGroupId(group.group_id);
    setScopeChoice(null);
  }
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
      queryKey: ["group-members"],
    });

  // Descendants of the selected group, deepest-first is irrelevant here: the
  // subtree table is keyed by user, so only the set of groups matters.
  const descendantIds = useMemo(
    () => getDescendantIds(group.group_id, flatGroups),
    [group.group_id, flatGroups]
  );
  const subtreeGroupIds = useMemo(
    () => [group.group_id, ...descendantIds],
    [group.group_id, descendantIds]
  );
  // Fall back to the subtree view only when the group has descendants and no
  // direct member of its own; otherwise the direct list is what a reader
  // expects to see first. Declared before `subtreeMembersQuery`, which reads it
  // in its `enabled` flag: a `const` read above its own declaration throws a
  // temporal-dead-zone ReferenceError and takes the whole panel down.
  const memberScope: MemberScope =
    scopeChoice ??
    (!membersQuery.isLoading && members.length === 0 && descendantIds.length > 0
      ? "subtree"
      : "direct");
  // Only fetched while the subtree scope is on, and one request per group
  // because the backend cannot walk the hierarchy itself. `useQueries` keeps
  // them independent so a single failing child group cannot blank the table.
  const subtreeMembersQuery = useQueries({
    queries: subtreeGroupIds.map((groupId) => ({
      queryKey: ["group-members", groupId],
      queryFn: () => getGroupMembers(groupId),
      enabled: memberScope === "subtree",
    })),
  });
  const subtreeLoading = subtreeMembersQuery.some((query) => query.isLoading);
  const subtreeFailed = subtreeMembersQuery.some((query) => query.isError);
  const subtreeRows = useMemo<SubtreeMemberRow[]>(() => {
    const byUser = new Map<string, SubtreeMemberRow>();
    subtreeMembersQuery.forEach((query, index) => {
      const groupId = subtreeGroupIds[index];
      for (const user of query.data ?? []) {
        const existing = byUser.get(user.id);
        if (existing) {
          if (!existing.groupIds.includes(groupId)) existing.groupIds.push(groupId);
          continue;
        }
        byUser.set(user.id, { user, groupIds: [groupId] });
      }
    });
    return Array.from(byUser.values());
  }, [subtreeMembersQuery, subtreeGroupIds]);
  // Disambiguated labels: two departments may share a name under different
  // parents, and a bare name would make the tags ambiguous.
  const displayNameMap = useMemo(
    () => buildDisplayNameMap(flatGroups),
    [flatGroups]
  );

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

  // Subtree columns: the direct columns minus the remove action, plus the
  // groups each person belongs to. Row actions are dropped on purpose — the
  // endpoints behind them act on this group's own membership rows, so a
  // remove button next to someone who is only here through a child department
  // would either fail or silently do nothing.
  const subtreeColumns: ColumnsType<SubtreeMemberRow> = useMemo(
    () => [
      {
        title: <UserIdentityLabel emailLabelKey="common.email" />,
        key: "username",
        render: (_: unknown, record) => record.user.username || "-",
      },
      {
        title: t("tenantResources.groups.memberName"),
        key: "cas_username",
        width: "20%",
        render: (_: unknown, record) => (
          <UserIdentity casUsername={record.user.cas_username} fallback="-" />
        ),
      },
      {
        title: t("tenantResources.users.role"),
        key: "role",
        width: "20%",
        render: (_: unknown, record) => (
          <div className="flex flex-wrap gap-1">
            {(record.user.roles ?? [record.user.role]).map((value) => (
              <Tag key={value} color={getRoleColor(value)}>
                {t(roleLabelKey(value))}
              </Tag>
            ))}
          </div>
        ),
      },
      {
        title: t("tenantResources.groups.memberGroups"),
        key: "groups",
        width: "34%",
        render: (_: unknown, record) => (
          <div className="flex flex-wrap gap-1">
            {record.groupIds.map((groupId) => {
              const label = displayNameMap.get(groupId);
              if (!label) return null;
              const isSelf = groupId === group.group_id;
              // Clicking a tag jumps the tree to that group; without it the
              // reader has to hunt the department down in the tree by name.
              return onSelectGroup && !isSelf ? (
                <Tag
                  key={groupId}
                  color="geekblue"
                  className="cursor-pointer"
                  onClick={() => onSelectGroup(groupId)}
                >
                  {label}
                </Tag>
              ) : (
                <Tag key={groupId} color={isSelf ? "blue" : "geekblue"}>
                  {label}
                </Tag>
              );
            })}
          </div>
        ),
      },
    ],
    [t, displayNameMap, group.group_id, onSelectGroup]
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
  // The subtree scope has no row actions at all, so the batch/select affordance
  // would only produce buttons that cannot act. Hide it instead of leaving a
  // dead control, and keep the scope switch visible for readers without
  // management rights too — "who is in this department" is a question everyone
  // with access to the tab can ask.
  const directActionsVisible = canManage && memberScope === "direct";
  const subtreeCount = subtreeRows.length;

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Segmented<MemberScope>
          size="small"
          value={memberScope}
          onChange={(value) => {
            setScopeChoice(value);
            // Ticking rows belong to the direct table; a scope switch must not
            // leave a selection behind that the new table cannot show.
            setSelectMode(false);
            setMemberSelection({ scope: "", ids: [] });
          }}
          options={[
            {
              label: t("tenantResources.groups.scopeDirect", {
                count: members.length,
              }),
              value: "direct",
            },
            {
              // The subtree count comes from one request per group, so it is
              // only known once that scope is open. Outside it the label stays
              // plain: a hard-coded 0 would read as "nobody below" when the
              // answer is simply not loaded yet.
              label:
                memberScope === "subtree"
                  ? t("tenantResources.groups.scopeSubtree", {
                      count: subtreeLoading ? "…" : subtreeCount,
                    })
                  : t("tenantResources.groups.scopeSubtreePlain"),
              value: "subtree",
            },
          ]}
        />
        {directActionsVisible && !selectMode && (
          <Button
            size="small"
            type="text"
            icon={<ListChecks className="h-4 w-4" />}
            onClick={() => setSelectMode(true)}
          >
            {t("tenantResources.groups.memberBatchMode")}
          </Button>
        )}
      </div>
      {directActionsVisible && selectMode && (
        <SelectionActionBar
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
      )}
      {canManage && memberScope === "direct" && !selectMode && (
        <div className="flex justify-end">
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
        </div>
      )}
      {memberScope === "direct" && membersQuery.isError && (
        <Alert
          type="error"
          showIcon
          title={t("tenantResources.groups.loadMembersFailed")}
        />
      )}
      {memberScope === "subtree" && subtreeFailed && (
        <Alert
          type="warning"
          showIcon
          title={t("tenantResources.groups.subtreePartialFailed")}
        />
      )}
      {memberScope === "subtree" ? (
        <>
          <Table
            rowKey={(record) => record.user.id}
            size="small"
            loading={subtreeLoading}
            dataSource={subtreeRows}
            columns={subtreeColumns}
            pagination={false}
            locale={{
              emptyText: t("tenantResources.groups.noSubtreeMembers"),
            }}
          />
          <Text type="secondary" className="text-xs">
            {t("tenantResources.groups.subtreeNote", {
              name: group.group_name,
              groups: subtreeGroupIds.length,
            })}
          </Text>
        </>
      ) : (
        <>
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
        </>
      )}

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
