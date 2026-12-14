// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Button, Checkbox, Modal, Typography, message } from "antd";
import { getDescendantIds } from "@/hooks/group/groupDisplay";
import { batchDeleteGroups, type Group } from "@/services/groupService";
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
 * transaction. The dialog therefore states that impact up front, in the same
 * summary the single-group delete shows once it has been refused: which
 * groups were selected, how many child groups go with them and how many
 * member bindings are unbound.
 *
 * Because a cascade cannot be undone, the danger button only unlocks after
 * an explicit checkbox confirmation — the same gate as the single-group
 * cascade. A selection that takes nothing along (no child groups, no member
 * bindings) deletes like an empty group in the single dialog: no checkbox.
 * The button never enables while the selection is empty.
 */
export default function GroupBatchDeleteModal({
  open,
  groupIds,
  groups,
  onClose,
  onDeleted,
}: GroupBatchDeleteModalProps) {
  const { t } = useTranslation("common");
  const [submitting, setSubmitting] = useState(false);
  const [confirmed, setConfirmed] = useState(false);

  const { names, descendantNames, descendantCount, memberCount } =
    useMemo(() => {
      const byId = new Map(groups.map((group) => [group.group_id, group]));
      const selected = groupIds
        .map((id) => byId.get(id))
        .filter((group): group is Group => Boolean(group));
      // Descendants of any selected root are removed as well, so count the
      // union instead of summing per root (nested selections would double
      // count). A root that is itself below another selected root is already
      // part of the selection and is not counted again as a descendant.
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
        count: groupIds.length,
      }),
      detail: listNames(names, groupIds.length) || undefined,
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
      count: groupIds.length,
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
    setSubmitting(true);
    try {
      const result = await batchDeleteGroups(groupIds);
      message.success(
        t("tenantResources.groups.batchDeleteDone", {
          count: result.deleted_count,
        })
      );
      onDeleted();
      onClose();
    } catch (error) {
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
            disabled={groupIds.length === 0 || (needsConfirm && !confirmed)}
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
          warning={t("common.cannotBeUndone")}
        />
        {/* Inline margin: antd's cssinjs `.ant-checkbox-wrapper` margin
            reset is unlayered and beats Tailwind's layered `mt-*`. */}
        {needsConfirm && (
          <div style={{ marginTop: 16 }}>
            <Checkbox
              checked={confirmed}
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
