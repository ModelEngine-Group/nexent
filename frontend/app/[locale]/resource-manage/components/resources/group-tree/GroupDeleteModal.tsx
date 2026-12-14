// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useState } from "react";
import { useTranslation } from "react-i18next";
import { Alert, Button, Modal, Typography, message } from "antd";
import {
  deleteGroup,
  GroupDeleteRejectionError,
  type Group,
} from "@/services/groupService";
import { getTenantResourceLimitMessage } from "@/const/errorMessageI18n";

interface GroupDeleteModalProps {
  group: Group | null;
  onClose: () => void;
  /** Reports the deleted group's parent so the owner can reselect it. */
  onDeleted: (parentId: number | null) => void;
}

const { Text } = Typography;

/**
 * Delete confirmation with structured backend rejections rendered in place:
 * HAS_CHILDREN / HAS_MEMBERS disable the delete button and keep the dialog
 * open so the user can act on the reason; the close button stays available.
 */
export default function GroupDeleteModal({
  group,
  onClose,
  onDeleted,
}: GroupDeleteModalProps) {
  const { t } = useTranslation("common");
  const [rejection, setRejection] = useState<GroupDeleteRejectionError | null>(
    null
  );
  const [submitting, setSubmitting] = useState(false);

  const rejectionText = rejection
    ? rejection.reason === "HAS_CHILDREN"
      ? t("tenantResources.groups.deleteRejectedHasChildren")
      : t("tenantResources.groups.deleteRejectedHasMembers", {
          count: rejection.memberCount ?? 0,
          names: (rejection.memberNames ?? []).join(
            t("tenantResources.groups.nameSeparator")
          ),
          etc:
            (rejection.memberNames?.length ?? 0) < (rejection.memberCount ?? 0)
              ? t("tenantResources.groups.etcSuffix")
              : "",
        })
    : null;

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

  return (
    <Modal
      title={t("tenantResources.groups.deleteGroup")}
      open={group !== null}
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
            disabled={rejection !== null}
            onClick={handleDelete}
          >
            {t("common.delete")}
          </Button>
        </div>
      }
    >
      <Text>
        {t("tenantResources.groups.deleteConfirmBody", {
          name: group?.group_name ?? "",
        })}
      </Text>
      {rejectionText && (
        <Alert className="mt-3" type="error" showIcon message={rejectionText} />
      )}
    </Modal>
  );
}
