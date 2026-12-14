// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  Button,
  Checkbox,
  Modal,
  Space,
  Tooltip,
  Typography,
  message,
  theme,
} from "antd";
import type { GlobalToken } from "antd";
import { QuestionCircleOutlined } from "@ant-design/icons";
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
  /** Every group of the tenant, used to size the cascade impact summary. */
  groups: Group[];
  onClose: () => void;
  /** Reports the deleted group's parent so the owner can reselect it. */
  onDeleted: (parentId: number | null) => void;
}

const { Text } = Typography;

/** Names listed in the summary before the rest is folded into a "more" tail. */
const MAX_LISTED_NAMES = 5;

interface ImpactRowProps {
  token: GlobalToken;
  label: string;
  /** Counting rule shown next to the label, never as a paragraph of its own. */
  hint?: string;
  /** Already localized number with its unit, e.g. "2 个". */
  count: string;
  /** Names affected by this row; omitted when the backend named none. */
  detail?: string;
  /** The first row carries no separator. */
  first?: boolean;
}

/** One "label / number / names" line of the impact summary. */
function ImpactRow({
  token,
  label,
  hint,
  count,
  detail,
  first = false,
}: ImpactRowProps) {
  return (
    <div
      className="grid grid-cols-[minmax(5.5rem,max-content)_auto_1fr] items-baseline gap-x-3 py-1 max-sm:grid-cols-[1fr_auto]"
      style={first ? undefined : { borderTop: `1px solid ${token.colorSplit}` }}
    >
      <dt
        className="flex items-center gap-1"
        style={{ color: token.colorTextSecondary }}
      >
        {label}
        {hint && (
          <Tooltip title={hint}>
            <QuestionCircleOutlined
              className="text-body-1"
              style={{ color: token.colorTextTertiary }}
              role="img"
              aria-label={hint}
              tabIndex={0}
            />
          </Tooltip>
        )}
      </dt>
      <dd className="text-body-3 font-semibold tabular-nums">{count}</dd>
      {detail && (
        <dd
          className="text-body-1 max-sm:col-span-2"
          style={{ color: token.colorTextSecondary }}
        >
          {detail}
        </dd>
      )}
    </div>
  );
}

/**
 * Delete confirmation for one group.
 *
 * An empty group is deleted by the plain confirm: one sentence and a danger
 * button. A non-empty group is refused by the conservative single-delete
 * endpoint. The rejection then swaps that button for an explicit cascade
 * exit and states its impact once, in a single neutral summary: how many
 * child groups go with it and how many member bindings are unbound. Rows
 * that do not apply are not rendered, so a group with members but no child
 * groups never sees a "0 child groups" line.
 *
 * The cascade exit reuses the batch delete endpoint with this one group as
 * the selection, so the semantics are exactly the batch dialog's: the whole
 * active subtree is removed and every membership of the removed groups is
 * unbound in one transaction. Because that cannot be undone, the danger
 * button only unlocks after an explicit checkbox confirmation.
 *
 * Counts come from the flat tree, exactly like the batch delete dialog:
 * descendants via the tree, and member bindings as the sum of the direct
 * member counts of the group and its descendants (bindings, not distinct
 * people — a user in several of these groups contributes one binding per
 * group). The backend rejection only adds the names of the group's own
 * members, which an older backend may omit; the summary then shows counts
 * alone. A backend that reports a blocker the loaded tree does not show
 * (stale list) gets a plain note instead of an empty summary.
 */
export default function GroupDeleteModal({
  group,
  groups,
  onClose,
  onDeleted,
}: GroupDeleteModalProps) {
  const { t } = useTranslation("common");
  const { token } = theme.useToken();
  const [rejection, setRejection] = useState<GroupDeleteRejectionError | null>(
    null
  );
  const [submitting, setSubmitting] = useState(false);
  const [cascadeConfirmed, setCascadeConfirmed] = useState(false);
  const [cascading, setCascading] = useState(false);

  const impact = useMemo(() => {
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

  const hasChildren = impact.descendants > 0;
  const hasMembers = impact.bindings > 0;
  const hasImpact = hasChildren || hasMembers;

  const separator = t("tenantResources.groups.nameSeparator");
  const listedChildren = impact.descendantNames.slice(0, MAX_LISTED_NAMES);
  const hiddenChildren = Math.max(
    0,
    impact.descendants - listedChildren.length
  );
  const childDetail =
    listedChildren.join(separator) +
    (hiddenChildren > 0
      ? t("tenantResources.groups.cascadeImpactChildrenMore", {
          count: hiddenChildren,
        })
      : "");

  // The backend names the group's own members (a capped list); members of
  // child groups are counted, not named.
  const memberNames = rejection?.memberNames ?? [];
  const memberTotal = rejection?.memberCount ?? memberNames.length;
  const unnamedMembers = Math.max(0, memberTotal - memberNames.length);
  const memberDetail =
    memberNames.join(separator) +
    (unnamedMembers > 0
      ? t("tenantResources.groups.cascadeImpactMembersMore", {
          count: unnamedMembers,
        })
      : "") +
    (hasChildren ? t("tenantResources.groups.cascadeImpactDirectMembers") : "");

  const confirmLabel = (() => {
    if (!hasImpact) {
      return t("tenantResources.groups.cascadeConfirmCheckboxGeneric");
    }
    if (hasChildren && hasMembers) {
      return t("tenantResources.groups.cascadeConfirmCheckbox", {
        descendants: impact.descendants,
        members: impact.bindings,
      });
    }
    return hasChildren
      ? t("tenantResources.groups.cascadeConfirmCheckboxChildrenOnly", {
          count: impact.descendants,
        })
      : t("tenantResources.groups.cascadeConfirmCheckboxMembersOnly", {
          count: impact.bindings,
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
        <Space style={{ color: token.colorError }}>
          <AlertTriangle className="h-5 w-5" />
          <span>{t("tenantResources.groups.deleteGroup")}</span>
        </Space>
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
          {rejection ? (
            <Button
              key="cascade"
              danger
              type="primary"
              loading={cascading}
              disabled={!cascadeConfirmed}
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
      {/* The rejection-only region grows from zero height instead of popping
          in, so the title and the body sentence stay where they were while
          the summary and the checkbox unfold below them. */}
      <div
        className={`grid transition-[grid-template-rows] duration-200 ease-out motion-reduce:transition-none ${
          rejection ? "grid-rows-[1fr]" : "grid-rows-[0fr]"
        }`}
      >
        <div className="min-h-0 overflow-hidden" aria-live="polite">
          {rejection && group && (
            <div className="pt-3">
              <div
                className="overflow-hidden rounded-lg"
                style={{
                  backgroundColor: token.colorFillQuaternary,
                  boxShadow: `inset 0 0 0 1px ${token.colorBorderSecondary}`,
                }}
              >
                {hasImpact ? (
                  <>
                    <p
                      className="px-4 pt-3 text-body-1"
                      style={{ color: token.colorTextSecondary }}
                    >
                      {t("tenantResources.groups.cascadeImpactCaption")}
                    </p>
                    <dl className="grid px-4 py-2">
                      {hasChildren && (
                        <ImpactRow
                          token={token}
                          first
                          label={t(
                            "tenantResources.groups.cascadeImpactChildrenLabel"
                          )}
                          count={t(
                            "tenantResources.groups.cascadeImpactChildrenCount",
                            { count: impact.descendants }
                          )}
                          detail={childDetail}
                        />
                      )}
                      {hasMembers && (
                        <ImpactRow
                          token={token}
                          first={!hasChildren}
                          label={t(
                            "tenantResources.groups.cascadeImpactMembersLabel"
                          )}
                          hint={t(
                            "tenantResources.groups.cascadeMemberCountHint"
                          )}
                          count={t(
                            "tenantResources.groups.cascadeImpactMembersCount",
                            { count: impact.bindings }
                          )}
                          detail={memberDetail || undefined}
                        />
                      )}
                    </dl>
                  </>
                ) : (
                  <p className="px-4 py-3 text-body-1">
                    {t("tenantResources.groups.cascadeImpactUnavailable")}
                  </p>
                )}
                <p
                  className="flex items-center gap-1.5 px-4 py-2 text-body-1 font-medium"
                  style={{
                    backgroundColor: token.colorWarningBg,
                    borderTop: `1px solid ${token.colorWarningBorder}`,
                    color: token.colorText,
                  }}
                >
                  <AlertTriangle
                    className="h-3.5 w-3.5 shrink-0"
                    style={{ color: token.colorWarning }}
                    aria-hidden="true"
                  />
                  {t("common.cannotBeUndone")}
                </p>
              </div>
              <Checkbox
                className="mt-3"
                checked={cascadeConfirmed}
                onChange={(event) => setCascadeConfirmed(event.target.checked)}
              >
                {confirmLabel}
              </Checkbox>
            </div>
          )}
        </div>
      </div>
    </Modal>
  );
}
