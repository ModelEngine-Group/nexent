// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, Checkbox, Modal, Typography, message } from "antd";
import { getDescendantIds } from "@/hooks/group/groupDisplay";
import {
  batchDeleteGroups,
  previewGroupsDeletion,
  isSameDeletionScope,
  GroupDeleteScopeChangedError,
  type Group,
} from "@/services/groupService";
import { getTenantResourceLimitMessage } from "@/const/errorMessageI18n";
import DeleteImpactSummary, {
  DangerModalTitle,
  type ImpactLine,
} from "./DeleteImpactSummary";

interface GroupBatchDeleteModalProps {
  open: boolean;
  /** Checked group IDs; each root cascades into its whole active subtree. */
  groupIds: number[];
  groups: Group[];
  onClose: () => void;
  onDeleted: () => void;
}

const { Text } = Typography;

/** Names listed before the rest is folded into a "more" tail. */
const MAX_LISTED_NAMES = 8;

/**
 * Cascade delete confirmation for a multi-group selection.
 *
 * The backend batch endpoint never rejects a group for still having children
 * or members: it removes each selected root together with its whole active
 * subtree and unbinds every membership of the removed groups in one
 * transaction. The dialog states that impact up front, in the same summary
 * the single-group delete shows: which groups were selected, how many child
 * groups go with them and how many member bindings are unbound.
 *
 * The numbers are authoritative: on open (and on every selection change) the
 * dialog asks the server (POST /groups/delete-impact) to count the actual
 * deletion scope with the same de-duplicated union the delete itself uses —
 * a nested selection counts once, and a stale local tree can never understate
 * the impact. The local tree estimate is only a placeholder while the preview
 * loads, and a fallback with an explicit note when it fails. No delete button
 * enables before the preview settles.
 *
 * Because a cascade cannot be undone, the danger button only unlocks after
 * an explicit checkbox confirmation — the same gate as the single-group
 * cascade, and the checkbox resets whenever the selection or the preview
 * numbers change. A selection that takes nothing along (no child groups, no
 * member bindings) deletes like an empty group in the single dialog: no
 * checkbox. The button never enables while the selection is empty.
 *
 * Immediately before executing, the dialog re-reads the preview bypassing the
 * cache and compares the whole group ID set plus the binding count with what is
 * on screen: unchanged → execute; changed → update the summary, reset the
 * checkbox and ask for a fresh confirmation; recheck failed → do not delete.
 * The confirmed scope is sent with the delete, and the server re-validates it
 * under the tenant lock, so the residual millisecond window between recheck and
 * execution cannot remove a different set of groups: a changed scope comes back
 * as a conflict that refreshes the preview and asks again.
 */
export default function GroupBatchDeleteModal({
  open,
  groupIds,
  groups,
  onClose,
  onDeleted,
}: GroupBatchDeleteModalProps) {
  const { t } = useTranslation("common");
  const queryClient = useQueryClient();
  const [submitting, setSubmitting] = useState(false);
  const [confirmed, setConfirmed] = useState(false);

  // Sorted IDs keep one cache entry per selection regardless of check order.
  const sortedIds = useMemo(
    () => [...groupIds].sort((a, b) => a - b),
    [groupIds]
  );
  const selectionKey = sortedIds.join(",");
  const previewQueryKey = ["group-delete-impact", selectionKey];
  const previewQuery = useQuery({
    queryKey: previewQueryKey,
    queryFn: () => previewGroupsDeletion(sortedIds),
    enabled: open && sortedIds.length > 0,
    retry: false,
  });
  const preview = previewQuery.data ?? null;
  const previewFailed = previewQuery.isError;

  // A new selection starts without a previous check, and a confirmation must
  // refer to the numbers currently on screen: whenever new preview data
  // arrives the checkbox resets. Adjust during render (the React pattern for
  // prop-driven resets) so the first paint is already clean.
  const [lastSelectionKey, setLastSelectionKey] = useState(selectionKey);
  if (selectionKey !== lastSelectionKey) {
    setLastSelectionKey(selectionKey);
    setConfirmed(false);
  }
  const previewVersion = previewQuery.dataUpdatedAt;
  const [lastPreviewVersion, setLastPreviewVersion] = useState(previewVersion);
  if (previewVersion !== lastPreviewVersion) {
    setLastPreviewVersion(previewVersion);
    setConfirmed(false);
  }

  // Placeholder while the preview loads, fallback when it fails. Descendants
  // of any selected root are removed as well, so count the union instead of
  // summing per root (nested selections would double count). A root that is
  // itself below another selected root is already part of the selection and
  // is not counted again as a descendant.
  const local = useMemo(() => {
    const byId = new Map(groups.map((group) => [group.group_id, group]));
    const selected = groupIds
      .map((id) => byId.get(id))
      .filter((group): group is Group => Boolean(group));
    const selectedIds = new Set(groupIds);
    const cascade = new Set<number>();
    for (const id of groupIds) {
      for (const descendantId of getDescendantIds(id, groups)) {
        if (!selectedIds.has(descendantId)) cascade.add(descendantId);
      }
    }
    const covered = new Set<number>([...groupIds, ...cascade]);
    return {
      names: selected.map((group) => group.group_name),
      descendantNames: [...cascade]
        .map((id) => byId.get(id)?.group_name)
        .filter((name): name is string => Boolean(name)),
      descendantCount: cascade.size,
      memberCount: groups
        .filter((group) => covered.has(group.group_id))
        .reduce((sum, group) => sum + (group.user_count ?? 0), 0),
    };
  }, [groupIds, groups]);

  const selectedCount = preview ? preview.selected_count : groupIds.length;
  const selectedNames = preview ? preview.group_names : local.names;
  const descendantCount = preview
    ? preview.descendant_count
    : local.descendantCount;
  const descendantNames = preview
    ? preview.descendant_names
    : local.descendantNames;
  const memberCount = preview
    ? preview.member_binding_count
    : local.memberCount;

  const separator = t("tenantResources.groups.nameSeparator");
  /** Up to MAX_LISTED_NAMES names, then a tail counting the rest. */
  const listNames = (all: string[], total: number) => {
    const listed = all.slice(0, MAX_LISTED_NAMES);
    const hidden = Math.max(0, total - listed.length);
    return (
      listed.join(separator) +
      (hidden > 0
        ? t("tenantResources.groups.cascadeImpactChildrenMore", {
            count: hidden,
          })
        : "")
    );
  };

  const lines: ImpactLine[] = [
    {
      key: "selected",
      label: t("tenantResources.groups.batchDeleteSelectedLabel"),
      count: t("tenantResources.groups.batchDeleteSelectedCount", {
        count: selectedCount,
      }),
      detail: listNames(selectedNames, selectedCount) || undefined,
    },
  ];
  if (descendantCount > 0) {
    lines.push({
      key: "children",
      label: t("tenantResources.groups.cascadeImpactChildrenLabel"),
      count: t("tenantResources.groups.cascadeImpactChildrenCount", {
        count: descendantCount,
      }),
      detail: listNames(descendantNames, descendantCount) || undefined,
    });
  }
  if (memberCount > 0) {
    lines.push({
      key: "members",
      label: t("tenantResources.groups.cascadeImpactMembersLabel"),
      hint: t("tenantResources.groups.cascadeMemberCountHint"),
      count: t("tenantResources.groups.cascadeImpactMembersCount", {
        count: memberCount,
      }),
    });
  }

  // Nothing is taken along beyond the selected groups themselves: delete
  // directly, like an empty group in the single dialog.
  const needsConfirm = descendantCount > 0 || memberCount > 0;
  const confirmLabel = (() => {
    if (!needsConfirm) return "";
    const selected = t("tenantResources.groups.batchDeleteConfirmSelected", {
      count: selectedCount,
    });
    const children = t("tenantResources.groups.batchDeleteConfirmChildren", {
      count: descendantCount,
    });
    const members = t("tenantResources.groups.batchDeleteConfirmMembers", {
      count: memberCount,
    });
    if (descendantCount > 0 && memberCount > 0) {
      return t("tenantResources.groups.batchDeleteConfirmCheckbox", {
        selected,
        descendants: children,
        members,
      });
    }
    return descendantCount > 0
      ? t("tenantResources.groups.batchDeleteConfirmCheckboxChildrenOnly", {
          selected,
          descendants: children,
        })
      : t("tenantResources.groups.batchDeleteConfirmCheckboxMembersOnly", {
          selected,
          members,
        });
  })();

  const handleDelete = async () => {
    if (groupIds.length === 0) return;
    setSubmitting(true);
    try {
      // Re-read the authoritative impact immediately before executing,
      // bypassing the cache: other administrators may have changed the
      // subtrees since the confirmation. A changed scope updates the summary
      // and resets the checkbox instead of deleting; a failed recheck leaves
      // the scope unknown, so nothing is deleted either.
      let fresh;
      try {
        fresh = await previewGroupsDeletion(sortedIds);
      } catch {
        message.error(t("tenantResources.groups.deleteImpactRecheckFailed"));
        return;
      }
      if (
        preview
          ? !isSameDeletionScope(fresh, preview)
          : fresh.selected_count !== selectedCount ||
            fresh.descendant_count !== descendantCount ||
            fresh.member_binding_count !== memberCount
      ) {
        queryClient.setQueryData(previewQueryKey, fresh);
        setConfirmed(false);
        message.info(t("tenantResources.groups.deleteImpactChanged"));
        return;
      }
      const result = await batchDeleteGroups(groupIds, {
        expectedGroupIds: fresh.group_ids,
        expectedMemberBindingCount: fresh.member_binding_count,
      });
      message.success(
        t("tenantResources.groups.batchDeleteDone", {
          count: result.deleted_count,
        })
      );
      onDeleted();
      onClose();
    } catch (error) {
      if (error instanceof GroupDeleteScopeChangedError) {
        // The scope changed between the recheck and the locked delete: refresh
        // the preview in place, reset the check and ask again. Not a failure.
        setConfirmed(false);
        void queryClient.resetQueries({ queryKey: previewQueryKey });
        message.info(t("tenantResources.groups.deleteImpactChanged"));
        return;
      }
      message.error(
        getTenantResourceLimitMessage(error, t) ||
          (error instanceof Error
            ? error.message
            : t("tenantResources.groups.deleteFailed"))
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal
      title={
        <DangerModalTitle>
          {t("tenantResources.groups.batchDeleteTitle")}
        </DangerModalTitle>
      }
      open={open}
      onCancel={onClose}
      width={560}
      destroyOnHidden
      footer={
        <div className="flex justify-end gap-4">
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button
            danger
            type="primary"
            loading={submitting}
            disabled={
              groupIds.length === 0 ||
              previewQuery.isLoading ||
              (needsConfirm && !confirmed)
            }
            onClick={handleDelete}
          >
            {t("common.delete")}
          </Button>
        </div>
      }
    >
      <Text>
        {t("tenantResources.groups.batchDeleteConfirmQuestion", {
          count: groupIds.length,
        })}
      </Text>
      <div className="mt-4">
        <DeleteImpactSummary
          lines={lines}
          note={
            previewFailed
              ? t("tenantResources.groups.deleteImpactPreviewFailed")
              : undefined
          }
          warning={t("common.cannotBeUndone")}
        />
        {/* Inline margin: antd's cssinjs `.ant-checkbox-wrapper` margin
            reset is unlayered and beats Tailwind's layered `mt-*`. */}
        {needsConfirm && (
          <div style={{ marginTop: 16 }}>
            <Checkbox
              checked={confirmed}
              disabled={previewQuery.isLoading}
              onChange={(event) => setConfirmed(event.target.checked)}
            >
              {confirmLabel}
            </Checkbox>
          </div>
        )}
      </div>
    </Modal>
  );
}
