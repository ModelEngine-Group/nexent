// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Alert, Modal, message } from "antd";
import GroupTreeSelect from "@/components/group/GroupTreeSelect";
import { getDescendantIds } from "@/hooks/group/groupDisplay";
import { moveGroup, type Group } from "@/services/groupService";

interface GroupMoveModalProps {
  group: Group | null;
  groups: Group[];
  onClose: () => void;
  onMoved: (groupId: number) => void;
}

/**
 * Move dialog with a single-select group tree. The moving group, its whole
 * subtree and its current parent are disabled; backend rejections are shown
 * inside the dialog. Moving to top level is available via drag to blank area.
 */
export default function GroupMoveModal({
  group,
  groups,
  onClose,
  onMoved,
}: GroupMoveModalProps) {
  const { t } = useTranslation("common");
  const [newParentId, setNewParentId] = useState<number | null>(null);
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

  const handleOk = async () => {
    if (!group || newParentId == null) return;
    setSubmitting(true);
    setError(null);
    try {
      await moveGroup(group.group_id, newParentId);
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
      okButtonProps={{ disabled: newParentId == null }}
      width={560}
      destroyOnHidden
    >
      <div
        className="mb-3 text-xs"
        style={{ color: "var(--color-text-secondary)" }}
      >
        {t("tenantResources.groups.moveHint")}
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
      />
      {error && (
        <Alert className="mt-3" type="error" showIcon message={error} />
      )}
    </Modal>
  );
}
