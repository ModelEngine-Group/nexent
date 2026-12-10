// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect, useState } from "react";
import { Alert, Modal, Spin } from "antd";
import { Info, Trash2 } from "lucide-react";
import { useTranslation } from "react-i18next";

import { ApiError } from "@/services/api";
import {
  deleteUser,
  deleteUsers,
  previewUserDeletion,
} from "@/services/userService";
import type { UserDeletionPreview } from "@/services/userService";

import dialog from "./UserManagementDialog.module.css";

interface RejectedUser {
  user_id: string;
  email: string | null;
  reason: string;
}

interface Props {
  tenantId: string;
  userIds: string[];
  singleUserName?: string;
  onCancel: () => void;
  onDeleted: (userIds: string[]) => void;
}

const translation = "tenantResources.users.";

export default function UserDeletionDialog({
  tenantId,
  userIds,
  singleUserName,
  onDeleted,
  onCancel,
}: Props) {
  const { t } = useTranslation("common");
  const [preview, setPreview] = useState<UserDeletionPreview | null>();
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [rejected, setRejected] = useState<RejectedUser[]>([]);
  const userCount = preview?.user_count ?? userIds.length;
  const personalKnowledgeCount = preview?.personal_kb_count;
  const personalKnowledgeOwners = preview?.personal_kb_owner_count;
  const counting = preview === undefined;
  const hasKnowledgeCounts =
    personalKnowledgeCount != null && personalKnowledgeOwners != null;
  const impact = [
    { label: "deletionUsers", value: userCount },
    {
      label: "deletionOwners",
      value: hasKnowledgeCounts ? personalKnowledgeOwners : null,
    },
    {
      label: "deletionKnowledgeBases",
      value: hasKnowledgeCounts ? personalKnowledgeCount : null,
    },
  ];
  const title = t(
    translation +
      (singleUserName === undefined ? "batchDeleteTitle" : "deleteUser")
  );

  useEffect(() => {
    let active = true;
    previewUserDeletion(tenantId, userIds)
      .then((result) => {
        if (active) setPreview(result);
      })
      .catch(() => {
        if (active) setPreview(null);
      });
    return () => {
      active = false;
    };
  }, [tenantId, userIds]);

  const remove = async () => {
    setSubmitting(true);
    setError("");
    setRejected([]);
    try {
      if (singleUserName !== undefined) {
        await deleteUser(userIds[0]);
      } else {
        await deleteUsers(tenantId, userIds);
      }
      onDeleted(userIds);
    } catch (cause) {
      const code = cause instanceof ApiError ? cause.code : "";
      const errors: Record<string, string> = {
        USER_BULK_OPERATION_RUNNING: "bulkOperationRunning",
        USER_DELETION_REJECTED: "deletionRejected",
        USER_LAST_ADMIN: "lastAdminRoleLocked",
      };
      if (
        cause instanceof ApiError &&
        code === "USER_DELETION_REJECTED" &&
        Array.isArray(cause.details?.users)
      ) {
        setRejected(cause.details.users);
      }
      setError(t(translation + (errors[String(code)] ?? "deleteFailed")));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal
      open
      width={520}
      centered
      className={dialog.modal}
      classNames={dialog}
      title={
        <span className={dialog.heading}>
          <span
            className={`${dialog.headingIcon} ${dialog.deletionIcon}`}
            aria-hidden
          >
            <Trash2 size={20} />
          </span>
          <span className={dialog.headingText}>
            <span className={dialog.headingTitle}>{title}</span>
            {singleUserName !== undefined && (
              <span className={dialog.headingSubtitle}>{singleUserName}</span>
            )}
          </span>
        </span>
      }
      onOk={remove}
      onCancel={onCancel}
      confirmLoading={submitting}
      closable={!submitting}
      keyboard={!submitting}
      mask={{ closable: !submitting }}
      cancelButtonProps={{ disabled: submitting }}
      okButtonProps={{ danger: true, disabled: counting }}
      okText={t("common.delete")}
      cancelText={t("common.cancel")}
    >
      <div className={dialog.stack}>
        <dl className={dialog.deletionImpact} aria-live="polite">
          {impact.map(({ label, value }) => (
            <div key={label}>
              <dt>{t(translation + label)}</dt>
              <dd>{value ?? "—"}</dd>
            </div>
          ))}
        </dl>
        {counting || hasKnowledgeCounts ? (
          <div className={dialog.deletionNote} role="status">
            {counting ? <Spin size="small" /> : <Info size={16} aria-hidden />}
            {t(
              translation +
                (counting ? "countingPersonalKnowledge" : "deletionImpactHint")
            )}
          </div>
        ) : (
          <Alert
            type="warning"
            showIcon
            title={t(translation + "personalKnowledgeCountUnavailable")}
          />
        )}
        {error && (
          <Alert
            type="error"
            showIcon
            title={error}
            description={
              rejected.length > 0 && (
                <ul className="m-0 list-disc pl-5">
                  {rejected.map((user) => (
                    <li key={user.user_id}>
                      {user.email ?? user.user_id} ·{" "}
                      {t(translation + "deletionReason." + user.reason)}
                    </li>
                  ))}
                </ul>
              )
            }
          />
        )}
      </div>
    </Modal>
  );
}
