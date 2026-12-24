// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Alert, Checkbox, Modal, Typography, message } from "antd";
import GroupTreeSelect from "@/components/group/GroupTreeSelect";
import { getDescendantIds } from "@/hooks/group/groupDisplay";
import { moveGroup, type Group } from "@/services/groupService";

interface GroupMoveModalProps {
  group: Group | null;
  groups: Group[];
  onClose: () => void;
  onMoved: (groupId: number) => void;
}

const { Text } = Typography;

/**
 * Move dialog with a single-select group tree. The moving group, its whole
 * subtree and its current parent are disabled; backend rejections are shown
 * inside the dialog.
 *
 * Moving to top level is an explicit checkbox, the same control the batch
 * move dialog uses: the backend accepts a null parent, and "no parent" must
 * not depend on clearing the field, which would be indistinguishable from
 * "nothing selected yet" and would leave the OK button without a rule.
 */
export default function GroupMoveModal({
  group,
  groups,
  onClose,
  onMoved,
}: GroupMoveModalProps) {
  const { t } = useTranslation("common");
  const [newParentId, setNewParentId] = useState<number | null>(null);
  const [toTopLevel, setToTopLevel] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const disabledIds = useMemo(() => {
    if (!group) return [];
    const ids = [group.group_id, ...getDescendantIds(group.group_id, groups)];
    if (group.parent_group_id != null) ids.push(group.parent_group_id);
    return ids;
  }, [group, groups]);

  const disabledLabels = useMemo(() => {
    if (!group) return {};
    const labels: Record<number, string> = {
      [group.group_id]: t("tenantResources.groups.movingGroupDisabled"),
    };
    if (group.parent_group_id != null) {
      labels[group.parent_group_id] = t(
        "tenantResources.groups.currentLocation"
      );
    }
    return labels;
  }, [group, t]);

  const canSubmit = toTopLevel || newParentId != null;

  const handleOk = async () => {
    if (!group || !canSubmit) return;
    setSubmitting(true);
    setError(null);
    try {
      await moveGroup(group.group_id, toTopLevel ? null : newParentId);
      message.success(t("tenantResources.groups.moved"));
      onMoved(group.group_id);
      onClose();
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : t("tenantResources.groups.moveFailed")
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal
      title={t("tenantResources.groups.moveTitle", {
        name: group?.group_name ?? "",
      })}
      open={group !== null}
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
        {t("tenantResources.groups.moveHint")}
      </Text>
      <div className="mb-1 text-sm">
        {t("tenantResources.groups.parentGroup")}
      </div>
      <GroupTreeSelect
        groups={groups}
        value={newParentId}
        onChange={(value) => {
          setError(null);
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
          setError(null);
          setToTopLevel(event.target.checked);
        }}
      >
        {t("tenantResources.groups.batchMoveToTopLevel")}
      </Checkbox>
      {error && (
        <Alert className="mt-3" type="error" showIcon message={error} />
      )}
    </Modal>
  );
}
