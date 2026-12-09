// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Alert, Button, Modal, Typography, message } from "antd";
import { getDescendantIds } from "@/hooks/group/groupDisplay";
import { batchDeleteGroups, type Group } from "@/services/groupService";
import { getTenantResourceLimitMessage } from "@/const/errorMessageI18n";

interface GroupBatchDeleteModalProps {
  open: boolean;
  /** Checked group IDs; each root cascades into its whole active subtree. */
  groupIds: number[];
  groups: Group[];
  onClose: () => void;
  onDeleted: () => void;
}

const { Text } = Typography;

/** Names listed before the rest is collapsed into an "etc." suffix. */
const MAX_LISTED_NAMES = 8;

/**
 * Cascade delete confirmation for a multi-group selection.
 *
 * Unlike the single-group delete, the backend batch endpoint never rejects a
 * group for still having children or members: it removes each selected root
 * together with its whole active subtree and unbinds every membership of the
 * removed groups in one transaction. Because that cannot be undone, the
 * dialog states up front how many descendants will be taken along and how
 * many memberships will be unbound, and it never enables the button while the
 * selection is empty.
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

  const { names, descendantCount, memberCount } = useMemo(() => {
    const byId = new Map(groups.map((group) => [group.group_id, group]));
    const selected = groupIds
      .map((id) => byId.get(id))
      .filter((group): group is Group => Boolean(group));
    // Descendants of any selected root are removed as well, so count the union
    // instead of summing per root (nested selections would double count).
    const cascade = new Set<number>();
    for (const id of groupIds) {
      for (const descendantId of getDescendantIds(id, groups)) {
        cascade.add(descendantId);
      }
    }
    const covered = new Set<number>([...groupIds, ...cascade]);
    return {
      names: selected.map((group) => group.group_name),
      descendantCount: cascade.size,
      memberCount: groups
        .filter((group) => covered.has(group.group_id))
        .reduce((sum, group) => sum + (group.user_count ?? 0), 0),
    };
  }, [groupIds, groups]);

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
      title={t("tenantResources.groups.batchDeleteTitle")}
      open={open}
      onCancel={onClose}
      width={560}
      destroyOnHidden
      footer={
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}>{t("common.close")}</Button>
          <Button
            danger
            type="primary"
            loading={submitting}
            disabled={groupIds.length === 0}
            onClick={handleDelete}
          >
            {t("common.delete")}
          </Button>
        </div>
      }
    >
      <Text>
        {t("tenantResources.groups.batchDeleteConfirmBody", {
          count: groupIds.length,
          names: names
            .slice(0, MAX_LISTED_NAMES)
            .join(t("tenantResources.groups.nameSeparator")),
          etc:
            names.length > MAX_LISTED_NAMES
              ? t("tenantResources.groups.etcSuffix")
              : "",
        })}
      </Text>
      <Alert
        className="mt-3"
        type="warning"
        showIcon
        message={t("tenantResources.groups.batchDeleteCascadeWarning", {
          descendants: descendantCount,
          members: memberCount,
        })}
      />
    </Modal>
  );
}
