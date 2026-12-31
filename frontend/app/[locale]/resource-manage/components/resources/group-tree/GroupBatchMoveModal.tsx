// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Alert, Checkbox, Modal, Typography, message } from "antd";
import GroupTreeSelect from "@/components/group/GroupTreeSelect";
import { getDescendantIds } from "@/hooks/group/groupDisplay";
import { batchMoveGroups, type Group } from "@/services/groupService";

interface GroupBatchMoveModalProps {
  open: boolean;
  /** Checked group IDs to move under one new parent. */
  groupIds: number[];
  groups: Group[];
  /** User dismissed the dialog; the owner clears the selection. */
  onClose: () => void;
  /** At least one group moved, so the tree must be refetched. */
  onChanged: () => void;
}

const { Text } = Typography;

/** Failed group names listed before the rest is collapsed into "etc.". */
const MAX_LISTED_FAILURES = 5;

/**
 * Move dialog for a multi-group selection: every checked group ends up under
 * the same new parent (or all become top-level).
 *
 * A group and its whole subtree can never be picked as the destination, since
 * that would create a cycle. Moving to top level is an explicit checkbox
 * rather than "clear the field", because an empty selection and "no parent"
 * would otherwise be indistinguishable and the OK button could not be gated.
 *
 * The backend moves group by group and reports rejections in `failed` instead
 * of aborting the batch, so a partial success keeps the dialog open and lists
 * the groups that stayed where they were; the owner only clears the selection
 * once the dialog is dismissed.
 */
export default function GroupBatchMoveModal({
  open,
  groupIds,
  groups,
  onClose,
  onChanged,
}: GroupBatchMoveModalProps) {
  const { t } = useTranslation("common");
  const [newParentId, setNewParentId] = useState<number | null>(null);
  const [toTopLevel, setToTopLevel] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [failures, setFailures] = useState<{ name: string; reason: string }[]>(
    []
  );

  const byId = useMemo(
    () => new Map(groups.map((group) => [group.group_id, group])),
    [groups]
  );

  // Every selected group plus every descendant of any of them: picking one as
  // the parent would either be a no-op for itself or a cycle for the others.
  const disabledIds = useMemo(() => {
    const ids = new Set<number>(groupIds);
    for (const id of groupIds) {
      for (const descendantId of getDescendantIds(id, groups)) {
        ids.add(descendantId);
      }
    }
    return Array.from(ids);
  }, [groupIds, groups]);

  const disabledLabels = useMemo(() => {
    const labels: Record<number, string> = {};
    for (const id of groupIds) {
      labels[id] = t("tenantResources.groups.movingGroupDisabled");
    }
    return labels;
  }, [groupIds, t]);

  const canSubmit = toTopLevel || newParentId != null;

  const handleOk = async () => {
    if (!canSubmit) return;
    setSubmitting(true);
    setFailures([]);
    try {
      const result = await batchMoveGroups(
        groupIds,
        toTopLevel ? null : newParentId
      );
      if (result.failed.length > 0) {
        // Keep the dialog open so the reason stays readable; the successful
        // groups already moved, hence the refresh before returning.
        setFailures(
          result.failed.map((item) => ({
            name: byId.get(item.group_id)?.group_name ?? String(item.group_id),
            reason: item.reason,
          }))
        );
        message.warning(
          t("tenantResources.groups.batchMovePartialFailed", {
            count: result.failed_count,
          })
        );
        onChanged();
        return;
      }
      message.success(
        t("tenantResources.groups.batchMoveDone", { count: result.moved_count })
      );
      onChanged();
      onClose();
    } catch (error) {
      message.error(
        error instanceof Error
          ? error.message
          : t("tenantResources.groups.moveFailed")
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal
      centered
      title={t("tenantResources.groups.batchMoveTitle", {
        count: groupIds.length,
      })}
      open={open}
      onOk={handleOk}
      onCancel={onClose}
      okText={t("common.confirm")}
      cancelText={t("common.cancel")}
      confirmLoading={submitting}
      okButtonProps={{ disabled: !canSubmit }}
      width={560}
      destroyOnHidden
    >
      <Text type="secondary" className="mb-3 block text-xs">
        {t("tenantResources.groups.batchMoveHint")}
      </Text>
      <div className="mb-1 text-sm">
        {t("tenantResources.groups.parentGroup")}
      </div>
      <GroupTreeSelect
        groups={groups}
        value={newParentId}
        onChange={(value) => {
          setFailures([]);
          setNewParentId((value as number | null) ?? null);
        }}
        disabledIds={disabledIds}
        disabledLabels={disabledLabels}
        placeholder={t("tenantResources.groups.selectParent")}
        allowClear={false}
        disabled={toTopLevel}
      />
      <Checkbox
        className="mt-3"
        checked={toTopLevel}
        onChange={(event) => {
          setFailures([]);
          setToTopLevel(event.target.checked);
        }}
      >
        {t("tenantResources.groups.batchMoveToTopLevel")}
      </Checkbox>
      {failures.length > 0 && (
        <Alert
          className="mt-3"
          type="warning"
          showIcon
          title={t("tenantResources.groups.batchMoveFailedList", {
            names: failures
              .slice(0, MAX_LISTED_FAILURES)
              .map((item) => `${item.name}（${item.reason}）`)
              .join(t("tenantResources.groups.nameSeparator")),
            etc:
              failures.length > MAX_LISTED_FAILURES
                ? t("tenantResources.groups.etcSuffix")
                : "",
          })}
        />
      )}
    </Modal>
  );
}
