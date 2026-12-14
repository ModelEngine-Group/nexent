// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { useQuery } from "@tanstack/react-query";
import { Button, Checkbox, Modal, Typography, message } from "antd";
import { getDescendantIds } from "@/hooks/group/groupDisplay";
import { useUserDisplayName } from "@/hooks/auth/useUserDisplayName";
import {
  batchDeleteGroups,
  deleteGroup,
  getGroupMembers,
  GroupDeleteRejectionError,
  type Group,
} from "@/services/groupService";
import { getTenantResourceLimitMessage } from "@/const/errorMessageI18n";
import DeleteImpactSummary, {
  DangerModalTitle,
  type ImpactLine,
} from "./DeleteImpactSummary";

interface GroupDeleteModalProps {
  group: Group | null;
  /** Every group of the tenant, used to size the cascade impact summary. */
  groups: Group[];
  onClose: () => void;
  /** Reports the deleted group's parent so the owner can reselect it. */
  onDeleted: (parentId: number | null) => void;
}

const { Text } = Typography;

/** Names listed before the rest is folded into a "more" tail. */
const MAX_LISTED_NAMES = 5;

/**
 * Delete confirmation for one group.
 *
 * The dialog decides up front, from the loaded tree, whether the group is
 * empty — no doomed delete request is sent to find out. An empty group gets
 * the plain confirm: one sentence and a danger button calling the single
 * delete endpoint. A non-empty group opens directly on the cascade confirm:
 * one neutral summary of what goes with it (child groups, member bindings),
 * an explicit checkbox, and the cascade danger button. Rows that do not
 * apply are not rendered, so a group with members but no child groups never
 * sees a "0 child groups" line.
 *
 * The cascade exit reuses the batch delete endpoint with this one group as
 * the selection, so the semantics are exactly the batch dialog's: the whole
 * active subtree is removed and every membership of the removed groups is
 * unbound in one transaction. Because that cannot be undone, the danger
 * button only unlocks after an explicit checkbox confirmation.
 *
 * Counts come from the flat tree, exactly like the batch delete dialog:
 * descendants via the tree, and member bindings as the sum of the direct
 * member counts of the group and its descendants (bindings, not distinct
 * people — a user in several of these groups contributes one binding per
 * group). The group's own member names are a best-effort decoration fetched
 * on open; a failed fetch leaves the counts alone.
 *
 * The single delete endpoint remains the concurrency guard of the empty
 * path: if someone added children or members after the dialog opened, its
 * structured rejection switches the dialog in place to the cascade confirm
 * — a state update, not an error toast — and refreshes the local estimate
 * with the payload's counts and names. Older backends omit the new payload
 * fields; the loaded tree then fills in, and a blocker the stale tree cannot
 * show gets a plain note instead of an empty summary.
 */
export default function GroupDeleteModal({
  group,
  groups,
  onClose,
  onDeleted,
}: GroupDeleteModalProps) {
  const { t } = useTranslation("common");
  const [rejection, setRejection] = useState<GroupDeleteRejectionError | null>(
    null
  );
  const [submitting, setSubmitting] = useState(false);
  const [cascadeConfirmed, setCascadeConfirmed] = useState(false);
  const [cascading, setCascading] = useState(false);
  const displayName = useUserDisplayName();

  const groupId = group?.group_id ?? null;

  // The owner remounts this dialog per target; keep the component correct on
  // its own as well: a new target starts without a previous rejection or
  // check. Adjust during render (the React pattern for prop-driven resets)
  // so the first paint of the new target is already clean.
  const [lastGroupId, setLastGroupId] = useState<number | null>(groupId);
  if (groupId !== lastGroupId) {
    setLastGroupId(groupId);
    setRejection(null);
    setCascadeConfirmed(false);
  }

  // Best-effort names of the group's own members, sharing the members panel's
  // query cache. A failure degrades silently to counts alone, so no retries.
  const membersQuery = useQuery({
    queryKey: ["group-members", groupId],
    queryFn: () => getGroupMembers(groupId!),
    enabled: groupId !== null,
    retry: false,
  });
  const fetchedNames = useMemo(
    () =>
      (membersQuery.data ?? [])
        .slice(0, MAX_LISTED_NAMES)
        .map((member) => displayName(member.cas_username, member.username)),
    [membersQuery.data, displayName]
  );

  const impact = useMemo(() => {
    if (!group) {
      return { descendants: 0, descendantNames: [] as string[], bindings: 0 };
    }
    const descendantIds = getDescendantIds(group.group_id, groups);
    const covered = new Set<number>([group.group_id, ...descendantIds]);
    const nameById = new Map(
      groups.map((item) => [item.group_id, item.group_name])
    );
    return {
      descendants: descendantIds.length,
      descendantNames: descendantIds
        .map((id) => nameById.get(id))
        .filter((name): name is string => Boolean(name)),
      bindings: groups
        .filter((item) => covered.has(item.group_id))
        .reduce((sum, item) => sum + (item.user_count ?? 0), 0),
    };
  }, [group, groups]);

  // A rejection is authoritative about non-emptiness and refreshes the local
  // estimate: its child count when reported (older backends omit it, leaving
  // the tree count), and its direct member count as a lower bound of the
  // subtree bindings when the loaded tree is stale.
  const descendants = rejection?.childCount ?? impact.descendants;
  const bindings = Math.max(impact.bindings, rejection?.memberCount ?? 0);
  const hasChildren = descendants > 0;
  const hasMembers = bindings > 0;
  const hasImpact = hasChildren || hasMembers;
  // Non-empty by the tree, or refused by the backend: both show the cascade
  // confirm. The plain delete button only exists for the empty path.
  const showCascade = hasImpact || rejection !== null;

  const separator = t("tenantResources.groups.nameSeparator");
  const listedChildren = impact.descendantNames.slice(0, MAX_LISTED_NAMES);
  const hiddenChildren = Math.max(0, descendants - listedChildren.length);
  // Without names from the tree the count column already says everything.
  const childDetail =
    listedChildren.length > 0
      ? listedChildren.join(separator) +
        (hiddenChildren > 0
          ? t("tenantResources.groups.cascadeImpactChildrenMore", {
              count: hiddenChildren,
            })
          : "")
      : undefined;

  // The group's own members are named (a capped list); members of child
  // groups are counted, not named. A rejection payload is fresher than the
  // fetched names; without either, the row stays at the count alone.
  const memberNames = rejection?.memberNames?.length
    ? rejection.memberNames
    : fetchedNames;
  const listedMembers = memberNames.slice(0, MAX_LISTED_NAMES);
  const ownMemberTotal =
    rejection?.memberCount ??
    Math.max(group?.user_count ?? 0, memberNames.length);
  const unnamedMembers = Math.max(0, ownMemberTotal - listedMembers.length);
  const memberDetail =
    listedMembers.length > 0
      ? listedMembers.join(separator) +
        (unnamedMembers > 0
          ? t("tenantResources.groups.cascadeImpactMembersMore", {
              count: unnamedMembers,
            })
          : "") +
        (hasChildren
          ? t("tenantResources.groups.cascadeImpactDirectMembers")
          : "")
      : undefined;

  const lines: ImpactLine[] = [];
  if (hasChildren) {
    lines.push({
      key: "children",
      label: t("tenantResources.groups.cascadeImpactChildrenLabel"),
      count: t("tenantResources.groups.cascadeImpactChildrenCount", {
        count: descendants,
      }),
      detail: childDetail,
    });
  }
  if (hasMembers) {
    lines.push({
      key: "members",
      label: t("tenantResources.groups.cascadeImpactMembersLabel"),
      hint: t("tenantResources.groups.cascadeMemberCountHint"),
      count: t("tenantResources.groups.cascadeImpactMembersCount", {
        count: bindings,
      }),
      detail: memberDetail,
    });
  }

  const confirmLabel = (() => {
    if (!hasImpact) {
      return t("tenantResources.groups.cascadeConfirmCheckboxGeneric");
    }
    if (hasChildren && hasMembers) {
      return t("tenantResources.groups.cascadeConfirmCheckbox", {
        descendants,
        members: bindings,
      });
    }
    return hasChildren
      ? t("tenantResources.groups.cascadeConfirmCheckboxChildrenOnly", {
          count: descendants,
        })
      : t("tenantResources.groups.cascadeConfirmCheckboxMembersOnly", {
          count: bindings,
        });
  })();

  const handleDelete = async () => {
    if (!group) return;
    setSubmitting(true);
    try {
      await deleteGroup(group.group_id);
      message.success(t("tenantResources.groups.deleted"));
      onDeleted(group.parent_group_id ?? null);
      onClose();
    } catch (error) {
      if (error instanceof GroupDeleteRejectionError) {
        // Someone filled the group after the dialog opened: switch to the
        // cascade confirm in place. This is a state update, not a failure,
        // so no error toast.
        setRejection(error);
      } else {
        message.error(
          getTenantResourceLimitMessage(error, t) ||
            (error instanceof Error
              ? error.message
              : t("tenantResources.groups.deleteFailed"))
        );
      }
    } finally {
      setSubmitting(false);
    }
  };

  /**
   * Explicit cascade through the existing batch endpoint with this group as
   * the only selected root; success and failure follow the batch dialog's
   * message path, and the owner reselects the parent like a single delete.
   */
  const handleCascadeDelete = async () => {
    if (!group) return;
    setCascading(true);
    try {
      const result = await batchDeleteGroups([group.group_id]);
      message.success(
        t("tenantResources.groups.batchDeleteDone", {
          count: result.deleted_count,
        })
      );
      onDeleted(group.parent_group_id ?? null);
      onClose();
    } catch (error) {
      message.error(
        getTenantResourceLimitMessage(error, t) ||
          (error instanceof Error
            ? error.message
            : t("tenantResources.groups.deleteFailed"))
      );
    } finally {
      setCascading(false);
    }
  };

  return (
    <Modal
      title={
        <DangerModalTitle>
          {t("tenantResources.groups.deleteGroup")}
        </DangerModalTitle>
      }
      open={group !== null}
      onCancel={onClose}
      width={560}
      destroyOnHidden
      footer={
        <div className="flex justify-end gap-4">
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          {/* Distinct keys: the two buttons must not share one antd Button
              instance, or the cascade button would inherit the plain
              button's loading state and flash a spinner when it appears. */}
          {showCascade ? (
            <Button
              key="cascade"
              danger
              type="primary"
              loading={cascading}
              disabled={!cascadeConfirmed}
              onClick={handleCascadeDelete}
            >
              {t("tenantResources.groups.cascadeDelete")}
            </Button>
          ) : (
            <Button
              key="delete"
              danger
              type="primary"
              loading={submitting}
              onClick={handleDelete}
            >
              {t("common.delete")}
            </Button>
          )}
        </div>
      }
    >
      <Text>
        {t("tenantResources.groups.deleteConfirmBody", {
          name: group?.group_name ?? "",
        })}
      </Text>
      {/* A group that is already non-empty mounts unfolded, so the summary is
          simply there on open. The grid transition only animates the
          empty-path rejection switch: the title and the body sentence stay
          where they were while the summary and the checkbox unfold below. */}
      <div
        className={`grid transition-[grid-template-rows] duration-200 ease-out motion-reduce:transition-none ${
          showCascade ? "grid-rows-[1fr]" : "grid-rows-[0fr]"
        }`}
      >
        <div className="min-h-0 overflow-hidden" aria-live="polite">
          {showCascade && group && (
            <div className="pt-4">
              <DeleteImpactSummary
                caption={
                  hasImpact
                    ? t("tenantResources.groups.cascadeImpactCaption")
                    : undefined
                }
                lines={lines}
                note={
                  hasImpact
                    ? undefined
                    : t("tenantResources.groups.cascadeImpactUnavailable")
                }
                warning={t("common.cannotBeUndone")}
              />
              {/* Inline margin: antd's cssinjs `.ant-checkbox-wrapper` margin
                  reset is unlayered and beats Tailwind's layered `mt-*`. */}
              <div style={{ marginTop: 16 }}>
                <Checkbox
                  checked={cascadeConfirmed}
                  onChange={(event) =>
                    setCascadeConfirmed(event.target.checked)
                  }
                >
                  {confirmLabel}
                </Checkbox>
              </div>
            </div>
          )}
        </div>
      </div>
    </Modal>
  );
}
