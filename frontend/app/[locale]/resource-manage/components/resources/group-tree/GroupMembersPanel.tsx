// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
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
import { useCasEnabled } from "@/hooks/auth/useCasEnabled";
import { useUserDisplayName } from "@/hooks/auth/useUserDisplayName";
import { useUserList } from "@/hooks/user/useUserList";
import { useConfirmModal } from "@/hooks/useConfirmModal";
import { useTablePageSize } from "@/hooks/useTablePageSize";
import {
  buildDisplayNameMap,
  getDescendantIds,
} from "@/hooks/group/groupDisplay";
import { getRoleColor } from "@/lib/auth";
import { PAGE_SIZE_OPTIONS } from "@/lib/pagination";
import { roleLabelKey } from "@/lib/roles";
import {
  addUserToGroups,
  getGroupMembers,
  removeGroupMembers,
  removeUserFromGroup,
  type Group,
} from "@/services/groupService";
import type { User } from "@/services/userService";
import { getTenantResourceLimitMessage } from "@/const/errorMessageI18n";

/**
 * One row of the member table: a user plus every group inside the selected
 * subtree that they joined directly. A user who sits in three departments is
 * still one row — repeating them per group would make the table read as if
 * three different people shared one mailbox.
 *
 * `direct` marks a user who joined the selected group itself. Only those rows
 * can be removed, because the endpoints act on this group's own membership
 * rows: a remove button next to someone who is only here through a child
 * department would either fail or silently do nothing.
 */
interface MemberRow {
  user: User;
  groupIds: number[];
  direct: boolean;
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
  /**
   * Report how many distinct members the selected group and its child groups
   * hold, once the member lists have been read.
   */
  onSubtreeMemberCount?: (groupId: number, count: number) => void;
}

const { Text } = Typography;

/** Width of the add-member dialog; wide enough for email/name/role columns. */
const ADD_MEMBERS_MODAL_WIDTH = 720;

/**
 * Width of the search boxes, in px.
 *
 * Inline rather than a Tailwind `w-*` class: antd injects
 * `.ant-input-search { width: 100% }` through cssinjs without a cascade layer,
 * and unlayered styles beat Tailwind v4's `@layer utilities`, so a `w-64`
 * class is silently dropped and the box fills the whole row.
 */
const SEARCH_BOX_WIDTH = 320;

/**
 * Membership tab of the group detail pane.
 *
 * The table always lists the whole subtree — the selected group plus every
 * descendant — because "who is in this department" is what a reader opening
 * a parent department expects to see, and the backend has no endpoint that
 * walks the hierarchy, so the rows are assembled on the client from one
 * members request per group.
 *
 * Rows are deduplicated by user: someone in three child departments is one row
 * carrying all three group tags, not three identical rows. A row is writable
 * only when the user joined the selected group itself; people who are here
 * through a child department are read-only, since the add/remove endpoints
 * act on this group's own membership rows.
 *
 * A search box filters the rows by email or name on the client. The bulk
 * selection only acts on rows the filter leaves visible, so a hidden row is
 * never removed by accident.
 *
 * Batch operations (direct members only):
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
  onSubtreeMemberCount,
}: GroupMembersPanelProps) {
  const { t } = useTranslation("common");
  const displayName = useUserDisplayName();
  // The "Name" column shows a CAS name; without CAS sign-in there is none.
  const showCasName = useCasEnabled();
  const { confirm } = useConfirmModal();
  const queryClient = useQueryClient();
  const [addOpen, setAddOpen] = useState(false);
  const [selectedUserIds, setSelectedUserIds] = useState<string[]>([]);
  const [targetGroupIds, setTargetGroupIds] = useState<number[]>([]);
  const [userSearch, setUserSearch] = useState("");
  const [userPage, setUserPage] = useState(1);
  // Rows per page of the two client-paginated tables, persisted per table so
  // the reader's choice survives a reload.
  const [pickerPageSize, setPickerPageSize] = useTablePageSize(
    "resource-manage.group-add-members"
  );
  const [memberPageSize, setMemberPageSize] = useTablePageSize(
    "resource-manage.group-members"
  );
  // Search over the aggregated subtree rows by email or name (client-side).
  const [memberSearch, setMemberSearch] = useState("");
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

  // Page of the member table. Reset to 1 when the viewed group changes, using
  // the render-phase previous-value adjustment pattern (same as GroupList's
  // tenant reset) instead of an effect: the new subtree may be shorter, and a
  // stale page number would open the table on a page that no longer exists.
  const [memberPage, setMemberPage] = useState(1);
  const [prevMemberGroupId, setPrevMemberGroupId] = useState(group.group_id);
  if (prevMemberGroupId !== group.group_id) {
    setPrevMemberGroupId(group.group_id);
    setMemberPage(1);
    setMemberSearch("");
  }

  const leaveSelectMode = () => {
    setSelectMode(false);
    setMemberSelection({ scope: "", ids: [] });
  };

  // Only the add-member picker needs the unpaginated tenant user list.
  const { data: userData, isLoading: usersLoading } = useUserList(
    canManage ? tenantId : null
  );
  const allUsers = useMemo(() => userData?.users ?? [], [userData]);

  // Descendants of the selected group, deepest-first is irrelevant here: the
  // table is keyed by user, so only the set of groups matters.
  const descendantIds = useMemo(
    () => getDescendantIds(group.group_id, flatGroups),
    [group.group_id, flatGroups]
  );
  const subtreeGroupIds = useMemo(
    () => [group.group_id, ...descendantIds],
    [group.group_id, descendantIds]
  );
  // One request per group in the subtree, because the backend cannot walk the
  // hierarchy itself. `useQueries` keeps them independent so a single failing
  // child group cannot blank the table.
  const subtreeMembersQuery = useQueries({
    queries: subtreeGroupIds.map((groupId) => ({
      queryKey: ["group-members", groupId],
      queryFn: () => getGroupMembers(groupId),
    })),
  });
  const ownMembersQuery = subtreeMembersQuery[0];
  const subtreeLoading = subtreeMembersQuery.some((query) => query.isLoading);
  const subtreeFailed = subtreeMembersQuery.some((query) => query.isError);
  const members = useMemo(
    () => ownMembersQuery?.data ?? [],
    [ownMembersQuery?.data]
  );
  const refreshMembers = () =>
    queryClient.invalidateQueries({
      queryKey: ["group-members"],
    });
  const memberRows = useMemo<MemberRow[]>(() => {
    const byUser = new Map<string, MemberRow>();
    subtreeMembersQuery.forEach((query, index) => {
      const groupId = subtreeGroupIds[index];
      for (const user of query.data ?? []) {
        const existing = byUser.get(user.id);
        if (existing) {
          if (!existing.groupIds.includes(groupId))
            existing.groupIds.push(groupId);
          continue;
        }
        byUser.set(user.id, {
          user,
          groupIds: [groupId],
          direct: groupId === group.group_id,
        });
      }
    });
    return Array.from(byUser.values());
  }, [subtreeMembersQuery, subtreeGroupIds, group.group_id]);
  useEffect(() => {
    onSubtreeMemberCount?.(group.group_id, memberRows.length);
  }, [group.group_id, memberRows.length, onSubtreeMemberCount]);
  // Search filters the aggregated rows by email or name, case-insensitively;
  // the subtree scope and the per-user deduplication are unchanged.
  const filteredMemberRows = useMemo(() => {
    const keyword = memberSearch.trim().toLowerCase();
    if (!keyword) return memberRows;
    return memberRows.filter(
      ({ user }) =>
        user.username?.toLowerCase().includes(keyword) ||
        user.cas_username?.toLowerCase().includes(keyword)
    );
  }, [memberRows, memberSearch]);
  const visibleMemberIds = useMemo(
    () => new Set(filteredMemberRows.map((row) => row.user.id)),
    [filteredMemberRows]
  );
  // A search can hide rows that were ticked earlier. The bulk action only
  // touches rows the reader can still see, so a hidden selection is never
  // removed by accident; clearing the search brings the selection back.
  const effectiveSelectedMemberIds = selectedMemberIds.filter((id) =>
    visibleMemberIds.has(id)
  );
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
  // Members of the one target group, when exactly one is picked. The viewed
  // group's request is reused when it is that target; another target shares
  // the "group-members" cache entry of the subtree requests above.
  const soleTargetId = targetGroupIds.length === 1 ? targetGroupIds[0] : null;
  const soleTargetIsViewedGroup = soleTargetId === group.group_id;
  const soleTargetMembersQuery = useQuery({
    queryKey: ["group-members", soleTargetId],
    queryFn: () => getGroupMembers(soleTargetId!),
    enabled: soleTargetId !== null && !soleTargetIsViewedGroup,
  });
  const soleTargetMemberIds = useMemo(() => {
    // No target picked: the dialog cannot be submitted then, so the list keeps
    // hiding the viewed group's own members until a target is chosen.
    if (soleTargetId === null) return memberIds;
    if (soleTargetIsViewedGroup) return memberIds;
    // Until the target's members are known, hiding the viewed group's members
    // would hide the wrong people and offer the ones already in the target.
    // Hide nobody and let the list settle when the request answers.
    const targetMembers = soleTargetMembersQuery.data;
    if (!targetMembers) return new Set<string>();
    return new Set(targetMembers.map((member) => member.id));
  }, [
    soleTargetId,
    soleTargetIsViewedGroup,
    soleTargetMembersQuery.data,
    memberIds,
  ]);
  // While every target group already contains a user, that user is already
  // fully covered and is hidden. As soon as one extra group is picked the
  // filter must relax to "not in every target", otherwise the users this
  // dialog exists to move would disappear the moment a second group is added.
  const fullyCoveredIds = useMemo(() => {
    if (targetGroupIds.length <= 1) return soleTargetMemberIds;
    const covered = new Set<string>();
    for (const user of allUsers) {
      const userGroups = new Set(user.group_ids ?? []);
      if (targetGroupIds.every((groupId) => userGroups.has(groupId))) {
        covered.add(user.id);
      }
    }
    return covered;
  }, [allUsers, soleTargetMemberIds, targetGroupIds]);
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
   * looped here and the failed rows of all users are counted together. A
   * group that is full is a resource limit: its message names the limit, so
   * it is shown instead of the bare count of failed additions.
   */
  const handleAdd = async () => {
    if (selectedUserIds.length === 0 || targetGroupIds.length === 0) return;
    setSubmitting(true);
    try {
      let failed = 0;
      let limitMessage: string | null = null;
      for (const userId of selectedUserIds) {
        const results = await addUserToGroups(userId, targetGroupIds);
        for (const item of results) {
          if (!item.error) continue;
          failed += 1;
          limitMessage = limitMessage || getTenantResourceLimitMessage(item, t);
        }
      }
      if (limitMessage) {
        message.error(limitMessage);
      } else if (failed > 0) {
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
   * Only the selected user IDs are sent. The members shown in the table are a
   * snapshot from when it was loaded, so they must not be used to work out
   * who stays: someone else may have added or removed a member since then.
   * Replacing the whole member list with the snapshot minus the selection
   * would remove the one who was added and add back the one who was removed.
   */
  const handleBatchRemove = () => {
    // The selection as the confirmation describes it, taken when the dialog
    // opens rather than when it is confirmed. Only rows the search leaves
    // visible are actionable.
    const removingIds = [...effectiveSelectedMemberIds];
    confirm({
      title: t("tenantResources.groups.batchRemoveConfirm", {
        name: group.group_name,
        count: removingIds.length,
      }),
      content: "",
      okText: t("common.confirm"),
      cancelText: t("common.cancel"),
      onOk: async () => {
        setRemoving(true);
        try {
          const {
            removed_count: removedCount,
            requested_count: requestedCount,
          } = await removeGroupMembers(group.group_id, removingIds);
          // The count comes from the backend: a selected member whom someone
          // else already removed is not counted, and is not restored.
          if (removedCount < requestedCount) {
            message.info(
              t("tenantResources.groups.batchRemovePartiallyDone", {
                removed: removedCount,
                skipped: requestedCount - removedCount,
              })
            );
          } else {
            message.success(
              t("tenantResources.groups.batchRemoveDone", {
                count: removedCount,
              })
            );
          }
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

  const columns: ColumnsType<MemberRow> = useMemo(
    () => [
      {
        // The email is the longest value in the table and the only column
        // without a declared width, so it absorbs whatever the others leave
        // and wraps to two lines. Give it the largest share instead.
        title: <UserIdentityLabel emailLabelKey="common.email" />,
        key: "username",
        width: "34%",
        render: (_: unknown, record) => record.user.username || "-",
      },
      ...(showCasName
        ? [
            {
              title: t("tenantResources.groups.memberName"),
              key: "cas_username",
              width: "10%",
              render: (_: unknown, record) => (
                <UserIdentity
                  casUsername={record.user.cas_username}
                  fallback="-"
                />
              ),
            } as ColumnsType<MemberRow>[number],
          ]
        : []),
      {
        title: t("tenantResources.users.role"),
        key: "role",
        width: "16%",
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
        width: "26%",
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
      ...(canManage
        ? [
            {
              // The header is kept on one line: this column is 72px wide, and
              // a two-character title wraps into a stacked "操 / 作" whenever
              // the flexible email column above it claims the spare width.
              title: (
                <span className="whitespace-nowrap">{t("common.actions")}</span>
              ),
              key: "actions",
              width: 72,
              align: "right" as const,
              // Only a direct member can be unbound here: the endpoint acts on
              // this group's own membership rows, so a button next to someone
              // who is here through a child department would either fail or
              // silently do nothing.
              render: (_: unknown, record: MemberRow) =>
                record.direct ? (
                  <Tooltip title={t("tenantResources.groups.removeMember")}>
                    <Button
                      type="text"
                      size="small"
                      danger
                      aria-label={t("tenantResources.groups.removeMember")}
                      icon={<UserMinus className="h-4 w-4" />}
                      onClick={() => handleRemove(record.user)}
                    />
                  </Tooltip>
                ) : (
                  // Read-only rows show a disabled icon plus the reason rather
                  // than an empty cell that reads as a rendering glitch. The
                  // span carries the hover: a disabled antd button swallows
                  // mouse events, so pointer-events-none hands them to the
                  // wrapper and the Tooltip can fire.
                  <Tooltip
                    title={t("tenantResources.groups.subtreeMemberReadonly")}
                  >
                    <span className="inline-flex cursor-not-allowed">
                      <Button
                        type="text"
                        size="small"
                        danger
                        disabled
                        aria-label={t("tenantResources.groups.removeMember")}
                        icon={<UserMinus className="h-4 w-4" />}
                        className="pointer-events-none"
                      />
                    </span>
                  </Tooltip>
                ),
            } as ColumnsType<MemberRow>[number],
          ]
        : []),
    ],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [
      t,
      canManage,
      group.group_id,
      displayName,
      displayNameMap,
      onSelectGroup,
      showCasName,
    ]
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
      ...(showCasName
        ? [
            {
              title: t("tenantResources.groups.memberName"),
              dataIndex: "cas_username",
              key: "cas_username",
              width: "22%",
              render: (value: string | null | undefined) => (
                <UserIdentity casUsername={value} fallback="-" />
              ),
            } as ColumnsType<User>[number],
          ]
        : []),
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
    [t, showCasName]
  );

  const hasSelection = effectiveSelectedMemberIds.length > 0;
  // Only direct members can be unbound, so the checkboxes of people who are
  // here through a child department stay disabled. Readers without management
  // rights still see the full list: "who is in this department" is a question
  // anyone with access to the tab can ask.
  const directRowIds = useMemo(
    () => new Set(members.map((member) => member.id)),
    [members]
  );

  // Clamp the controlled page so rows removed by a batch action or hidden by
  // the search can never leave the table parked on a page that no longer
  // exists; the page count follows the filtered rows and the chosen size.
  const memberPageCount = Math.max(
    1,
    Math.ceil(filteredMemberRows.length / memberPageSize)
  );
  const currentMemberPage = Math.min(memberPage, memberPageCount);

  return (
    <div className="flex flex-col gap-3">
      {canManage && selectMode && (
        <SelectionActionBar
          active={hasSelection}
          status={
            hasSelection
              ? t("tenantResources.groups.selectedMemberCount", {
                  count: effectiveSelectedMemberIds.length,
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
              {/* Same form as the tree card header's Done button (primary,
                  small, Check icon): leaving batch mode looks identical on
                  both surfaces, while row actions stay outlined. */}
              <Button
                size="small"
                type="primary"
                icon={<Check className="h-3.5 w-3.5" />}
                onClick={leaveSelectMode}
              >
                {t("tenantResources.groups.exitEditMode")}
              </Button>
            </>
          }
        />
      )}
      <div className="flex items-center justify-between gap-3">
        <Input.Search
          allowClear
          style={{ width: SEARCH_BOX_WIDTH }}
          placeholder={t("tenantResources.groups.searchEmailOrName")}
          value={memberSearch}
          onChange={(event) => {
            setMemberPage(1);
            setMemberSearch(event.target.value);
          }}
        />
        {canManage && !selectMode && (
          <div className="flex shrink-0 items-center gap-2">
            <Button
              icon={<ListChecks className="h-4 w-4" />}
              onClick={() => setSelectMode(true)}
            >
              {t("tenantResources.groups.memberBatchMode")}
            </Button>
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
      </div>
      {ownMembersQuery?.isError && (
        <Alert
          type="error"
          showIcon
          title={t("tenantResources.groups.loadMembersFailed")}
        />
      )}
      {!ownMembersQuery?.isError && subtreeFailed && (
        <Alert
          type="warning"
          showIcon
          title={t("tenantResources.groups.subtreePartialFailed")}
        />
      )}
      <Table
        rowKey={(record) => record.user.id}
        size="small"
        loading={subtreeLoading}
        dataSource={filteredMemberRows}
        columns={columns}
        rowSelection={
          canManage && selectMode
            ? {
                selectedRowKeys: effectiveSelectedMemberIds,
                onChange: (keys) => setSelectedMemberIds(keys as string[]),
                // A person who is here through a child department cannot be
                // unbound from this group, so their checkbox is dead weight.
                getCheckboxProps: (record) => ({
                  disabled: !directRowIds.has(record.user.id),
                }),
                // Explain the dead checkbox on hover instead of a permanent
                // footnote under the table. The wrapper span carries the
                // hover: the disabled input inside swallows mouse events, so
                // pointer-events-none on it lets the span see the cursor and
                // the Tooltip fire.
                renderCell: (_checked, record, _index, originNode) =>
                  directRowIds.has(record.user.id) ? (
                    originNode
                  ) : (
                    <Tooltip
                      title={t("tenantResources.groups.subtreeMemberReadonly")}
                    >
                      <span className="inline-flex cursor-not-allowed [&_input]:pointer-events-none">
                        {originNode}
                      </span>
                    </Tooltip>
                  ),
              }
            : undefined
        }
        pagination={{
          current: currentMemberPage,
          pageSize: memberPageSize,
          size: "small",
          showSizeChanger: true,
          pageSizeOptions: PAGE_SIZE_OPTIONS,
          showTotal: (total) =>
            t("tenantResources.groups.memberTableTotal", { count: total }),
          onChange: (page, nextPageSize) => {
            // A new page size restarts from page 1 so the table never parks
            // on a page that no longer exists.
            if (nextPageSize !== memberPageSize) {
              setMemberPageSize(nextPageSize);
              setMemberPage(1);
            } else {
              setMemberPage(page);
            }
          },
        }}
        locale={{
          emptyText: memberSearch.trim()
            ? t("tenantResources.groups.noMemberSearchResults")
            : t("tenantResources.groups.noSubtreeMembers"),
        }}
      />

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
            style={{ width: SEARCH_BOX_WIDTH }}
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
            pageSize: pickerPageSize,
            showSizeChanger: true,
            pageSizeOptions: PAGE_SIZE_OPTIONS,
            onChange: (page, nextPageSize) => {
              if (nextPageSize !== pickerPageSize) {
                setPickerPageSize(nextPageSize);
                setUserPage(1);
              } else {
                setUserPage(page);
              }
            },
          }}
        />
      </Modal>
    </div>
  );
}
