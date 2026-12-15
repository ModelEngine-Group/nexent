// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, Checkbox, Modal, Typography, message } from "antd";
import { getDescendantIds } from "@/hooks/group/groupDisplay";
import {
  batchDeleteGroups,
  deleteGroup,
  previewGroupsDeletion,
  isSameDeletionScope,
  GroupDeleteRejectionError,
  GroupDeleteScopeChangedError,
  type Group,
  type GroupDeleteImpact,
} from "@/services/groupService";
import { getTenantResourceLimitMessage } from "@/const/errorMessageI18n";
import DeleteImpactSummary, {
  DangerModalTitle,
  type ImpactLine,
} from "./DeleteImpactSummary";

interface GroupDeleteModalProps {
  group: Group | null;
  /** Every group of the tenant; a placeholder estimate while the preview loads. */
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
 * The impact numbers are authoritative: on open the dialog asks the server
 * (POST /groups/delete-impact) to count the whole active subtree and its
 * member bindings with the same de-duplicated collection the cascade delete
 * itself uses. The local tree estimate is only a placeholder while that
 * preview loads, and a fallback with an explicit note when it fails — a
 * stale tree (other administrators adding children or members concurrently)
 * can then never understate the scope being confirmed.
 *
 * An empty group gets the plain confirm: one sentence and a danger button
 * calling the single delete endpoint. A non-empty group opens directly on
 * the cascade confirm: one neutral summary of what goes with it (child
 * groups, member bindings), an explicit checkbox, and the cascade danger
 * button. Rows that do not apply are not rendered. No danger button enables
 * before the preview settles, so a confirmation never refers to placeholder
 * numbers.
 *
 * The cascade exit reuses the batch delete endpoint with this one group as
 * the selection: the whole active subtree is removed and every membership of
 * the removed groups is unbound in one transaction. Because that cannot be
 * undone, the danger button only unlocks after an explicit checkbox
 * confirmation, and the checkbox resets whenever new preview numbers arrive.
 *
 * Immediately before executing the cascade, the dialog re-reads the preview
 * bypassing the cache and compares the whole group ID set plus the binding
 * count with what is on screen: unchanged → execute (passing that scope to the
 * server, which re-validates it under the tenant lock); changed → update the
 * summary, reset the checkbox and ask for a fresh confirmation; recheck failed
 * → do not delete. The plain empty-group delete skips the recheck and calls the
 * single endpoint directly: the server checks emptiness under the tenant lock
 * and refuses a non-empty group, so an unavailable preview never blocks
 * deleting a genuinely empty group.
 *
 * If the single delete is refused because someone filled the group after the
 * dialog opened, the refusal switches the dialog in place to the cascade
 * confirm — a state update, not an error toast — and drops the cached preview
 * so the summary refetches the authoritative subtree impact. The rejection's
 * own counts are direct-child/direct-member numbers and are deliberately not
 * shown as the subtree impact.
 */
export default function GroupDeleteModal({
  group,
  groups,
  onClose,
  onDeleted,
}: GroupDeleteModalProps) {
  const { t } = useTranslation("common");
  const queryClient = useQueryClient();
  const [rejection, setRejection] = useState<GroupDeleteRejectionError | null>(
    null
  );
  const [submitting, setSubmitting] = useState(false);
  const [cascadeConfirmed, setCascadeConfirmed] = useState(false);
  const [cascading, setCascading] = useState(false);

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

  // Authoritative impact from the server; no retries so a failure falls back
  // to the local estimate quickly instead of holding the dialog hostage.
  const previewQuery = useQuery({
    queryKey: ["group-delete-impact", groupId],
    queryFn: () => previewGroupsDeletion([groupId!]),
    enabled: groupId !== null,
    retry: false,
  });
  const preview = previewQuery.data ?? null;
  const previewFailed = previewQuery.isError;

  // A confirmation must refer to the numbers currently on screen: whenever
  // new preview data arrives (first load, refetch, or a pre-execution update)
  // the checkbox resets. A fresh preview also settles any earlier rejection:
  // it is authoritative about whether the group is still non-empty.
  const previewVersion = previewQuery.dataUpdatedAt;
  const [lastPreviewVersion, setLastPreviewVersion] = useState(previewVersion);
  if (previewVersion !== lastPreviewVersion) {
    setLastPreviewVersion(previewVersion);
    setCascadeConfirmed(false);
    if (preview) {
      setRejection(null);
    }
  }

  // Placeholder while the preview loads, fallback when it fails: the local
  // tree's descendants and the sum of direct member counts (bindings, not
  // distinct people — a user in several of these groups contributes one
  // binding per group).
  const localImpact = useMemo(() => {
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

  const descendants = preview
    ? preview.descendant_count
    : localImpact.descendants;
  const bindings = preview
    ? preview.member_binding_count
    : localImpact.bindings;
  const hasChildren = descendants > 0;
  const hasMembers = bindings > 0;
  const hasImpact = hasChildren || hasMembers;
  // Non-empty by the preview (or the placeholder), or refused by the backend:
  // both show the cascade confirm. The plain delete button only exists for
  // the empty path.
  const showCascade = hasImpact || rejection !== null;

  const separator = t("tenantResources.groups.nameSeparator");
  const descendantNames = preview
    ? preview.descendant_names
    : localImpact.descendantNames;
  const listedChildren = descendantNames.slice(0, MAX_LISTED_NAMES);
  const hiddenChildren = Math.max(0, descendants - listedChildren.length);
  // Without names the count column already says everything.
  const childDetail =
    listedChildren.length > 0
      ? listedChildren.join(separator) +
        (hiddenChildren > 0
          ? t("tenantResources.groups.cascadeImpactChildrenMore", {
              count: hiddenChildren,
            })
          : "")
      : undefined;

  // Member names are a bounded sample of the whole subtree, resolved by the
  // server (CAS name, else account email, else user ID). The tail counts the
  // remaining bindings, not people: the metric is per membership row.
  const listedMembers = (preview?.member_names ?? []).slice(
    0,
    MAX_LISTED_NAMES
  );
  const unnamedBindings = Math.max(0, bindings - listedMembers.length);
  const memberDetail =
    listedMembers.length > 0
      ? listedMembers.join(separator) +
        (unnamedBindings > 0
          ? t("tenantResources.groups.cascadeImpactBindingsMore", {
              count: unnamedBindings,
            })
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

  /**
   * Re-read the authoritative impact immediately before executing, bypassing
   * the cache: the confirmation may be minutes old and other administrators
   * may have changed the subtree since. The fresh preview is returned when the
   * scope is unchanged (the caller may execute and pass it as the confirmed
   * scope); "changed" → the summary now shows the fresh numbers and the
   * checkbox is reset, so the caller must not execute; "failed" → the scope is
   * unknown, so the caller must not execute either. The comparison uses the
   * whole group ID set plus the binding count, so an equal-count swap of empty
   * children is still detected. A theoretical window remains between this
   * recheck and the delete itself; it is milliseconds wide and the server-side
   * delete holds the tenant lock and re-validates the confirmed scope, which is
   * acceptable.
   */
  const recheckImpact = async (): Promise<
    GroupDeleteImpact | "changed" | "failed"
  > => {
    let fresh: GroupDeleteImpact;
    try {
      fresh = await previewGroupsDeletion([group!.group_id]);
    } catch {
      return "failed";
    }
    const unchanged = preview
      ? isSameDeletionScope(fresh, preview)
      : fresh.descendant_count === descendants &&
        fresh.member_binding_count === bindings;
    if (unchanged) {
      return fresh;
    }
    queryClient.setQueryData(["group-delete-impact", groupId], fresh);
    setCascadeConfirmed(false);
    message.info(t("tenantResources.groups.deleteImpactChanged"));
    return "changed";
  };

  const handleDelete = async () => {
    if (!group) return;
    setSubmitting(true);
    try {
      // The plain path only runs for a group the local tree judges empty (no
      // descendants, no members, no rejection). It calls the single delete
      // directly without a preview recheck: the server re-checks emptiness
      // under the tenant lock (remove_empty_group) and refuses a non-empty
      // group, which switches this dialog to the cascade confirm below. Gating
      // the plain delete on the preview would make an unavailable preview
      // block deleting a genuinely empty group forever.
      await deleteGroup(group.group_id);
      message.success(t("tenantResources.groups.deleted"));
      onDeleted(group.parent_group_id ?? null);
      onClose();
    } catch (error) {
      if (error instanceof GroupDeleteRejectionError) {
        // Someone filled the group after the dialog opened: switch to the
        // cascade confirm in place. This is a state update, not a failure,
        // so no error toast. The server just refused, so its state changed:
        // drop the cached preview and refetch the authoritative subtree
        // impact instead of showing the rejection's direct counts.
        setRejection(error);
        setCascadeConfirmed(false);
        void queryClient.resetQueries({
          queryKey: ["group-delete-impact", groupId],
        });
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
      const recheck = await recheckImpact();
      if (recheck === "failed") {
        message.error(t("tenantResources.groups.deleteImpactRecheckFailed"));
        return;
      }
      if (recheck === "changed") return;
      const result = await batchDeleteGroups([group.group_id], {
        expectedGroupIds: recheck.group_ids,
        expectedMemberBindingCount: recheck.member_binding_count,
      });
      message.success(
        t("tenantResources.groups.batchDeleteDone", {
          count: result.deleted_count,
        })
      );
      onDeleted(group.parent_group_id ?? null);
      onClose();
    } catch (error) {
      if (error instanceof GroupDeleteScopeChangedError) {
        // The scope changed between the recheck and the locked delete: refresh
        // the preview in place, reset the check and ask again. Not a failure.
        setCascadeConfirmed(false);
        void queryClient.resetQueries({
          queryKey: ["group-delete-impact", groupId],
        });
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
              disabled={!cascadeConfirmed || previewQuery.isLoading}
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
              disabled={previewQuery.isLoading}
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
                    ? previewFailed
                      ? t("tenantResources.groups.deleteImpactPreviewFailed")
                      : undefined
                    : t("tenantResources.groups.cascadeImpactUnavailable")
                }
                warning={t("common.cannotBeUndone")}
              />
              {/* Inline margin: antd's cssinjs `.ant-checkbox-wrapper` margin
                  reset is unlayered and beats Tailwind's layered `mt-*`. */}
              <div style={{ marginTop: 16 }}>
                <Checkbox
                  checked={cascadeConfirmed}
                  disabled={previewQuery.isLoading}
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
