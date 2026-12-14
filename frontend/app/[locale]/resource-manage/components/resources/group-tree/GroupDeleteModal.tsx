// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  Alert,
  Button,
  Checkbox,
  Modal,
  Space,
  Typography,
  message,
} from "antd";
import { AlertTriangle } from "lucide-react";
import { getDescendantIds } from "@/hooks/group/groupDisplay";
import {
  batchDeleteGroups,
  deleteGroup,
  GroupDeleteRejectionError,
  type Group,
} from "@/services/groupService";
import { getTenantResourceLimitMessage } from "@/const/errorMessageI18n";

interface GroupDeleteModalProps {
  group: Group | null;
  /** Every group of the tenant, used to size the cascade impact list. */
  groups: Group[];
  onClose: () => void;
  /** Reports the deleted group's parent so the owner can reselect it. */
  onDeleted: (parentId: number | null) => void;
}

const { Text } = Typography;

/**
 * Delete confirmation with structured backend rejections rendered in place.
 *
 * An empty group is deleted by the plain confirm. A non-empty group is
 * refused by the conservative single-delete endpoint; the rejection then
 * reports every blocker at once (children AND members, when the backend
 * supplies both counts) and offers an explicit cascade exit instead of a
 * dead end.
 *
 * The cascade exit reuses the batch delete endpoint with this one group as
 * the selection, so the semantics are exactly the batch dialog's: the whole
 * active subtree is removed and every membership of the removed groups is
 * unbound in one transaction. Because that cannot be undone, the impact is
 * listed up front and the danger button only unlocks after an explicit
 * checkbox confirmation, following the batch delete dialog's paradigm.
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

  // Cascade impact, counted exactly like the batch delete dialog: descendants
  // via the flat tree, and member bindings as the sum of the direct member
  // counts of the group and its descendants (bindings, not distinct people —
  // a user in several of these groups contributes one binding per group).
  const descendantIds = useMemo(
    () => (group ? getDescendantIds(group.group_id, groups) : []),
    [group, groups]
  );
  const cascadeMemberCount = useMemo(() => {
    if (!group) return 0;
    const covered = new Set<number>([group.group_id, ...descendantIds]);
    return groups
      .filter((item) => covered.has(item.group_id))
      .reduce((sum, item) => sum + (item.user_count ?? 0), 0);
  }, [group, groups, descendantIds]);

  const rejectionText = (() => {
    if (!rejection) return null;
    const members = rejection.memberCount ?? 0;
    const names = (rejection.memberNames ?? []).join(
      t("tenantResources.groups.nameSeparator")
    );
    const etc =
      (rejection.memberNames?.length ?? 0) < members
        ? t("tenantResources.groups.etcSuffix")
        : "";
    // New backends report both blockers at once; older ones only carry the
    // primary reason, so the legacy one-blocker texts stay as the fallback.
    if (
      rejection.childCount !== undefined &&
      rejection.childCount > 0 &&
      members > 0
    ) {
      return t("tenantResources.groups.deleteRejectedHasChildrenAndMembers", {
        children: rejection.childCount,
        members,
        names,
        etc,
      });
    }
    return rejection.reason === "HAS_CHILDREN"
      ? t("tenantResources.groups.deleteRejectedHasChildren")
      : t("tenantResources.groups.deleteRejectedHasMembers", {
          count: members,
          names,
          etc,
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
        rejection ? (
          <Space className="text-red-600">
            <AlertTriangle className="h-5 w-5" />
            <span>{t("tenantResources.groups.deleteGroup")}</span>
          </Space>
        ) : (
          t("tenantResources.groups.deleteGroup")
        )
      }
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
          {rejection && (
            <Button
              danger
              type="primary"
              loading={cascading}
              disabled={!cascadeConfirmed}
              onClick={handleCascadeDelete}
            >
              {t("tenantResources.groups.cascadeDelete")}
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
      {rejectionText && (
        <Alert className="mt-3" type="error" showIcon message={rejectionText} />
      )}
      {rejection && group && (
        <div className="mt-3">
          <Alert
            type="error"
            showIcon
            title={t("common.cannotBeUndone")}
            description={
              <ul className="mt-2 list-disc space-y-1 pl-4">
                <li>
                  {t("tenantResources.groups.cascadeDeleteImpact", {
                    name: group.group_name,
                    descendants: descendantIds.length,
                    members: cascadeMemberCount,
                  })}
                </li>
              </ul>
            }
          />
          <Text type="secondary" className="mt-2 block text-xs">
            {t("tenantResources.groups.cascadeMemberCountHint")}
          </Text>
          <Checkbox
            className="mt-3"
            checked={cascadeConfirmed}
            onChange={(event) => setCascadeConfirmed(event.target.checked)}
          >
            {t("tenantResources.groups.cascadeConfirmCheckbox", {
              descendants: descendantIds.length,
              members: cascadeMemberCount,
            })}
          </Checkbox>
        </div>
      )}
    </Modal>
  );
}
