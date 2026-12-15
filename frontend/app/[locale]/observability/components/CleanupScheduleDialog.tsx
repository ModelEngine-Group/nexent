// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState } from "react";
import { Alert, InputNumber, Spin, Switch, Button, Modal } from "antd";
import { useTranslation } from "react-i18next";
import { MAX_TRAJECTORY_CLEANUP_DAYS } from "@/const/trajectory";
import { useCleanupSchedule } from "@/hooks/trajectory/useCleanupSchedule";
import { useConfirmModal } from "@/hooks/useConfirmModal";
import { TrajectoryError } from "./TrajectoryFeedback";

interface CleanupScheduleDialogProps {
  scope: string;
  tenantId?: string;
  allTenants?: boolean;
  onClose: () => void;
}

export function CleanupScheduleDialog({
  scope,
  tenantId,
  allTenants = false,
  onClose,
}: CleanupScheduleDialogProps) {
  const { t } = useTranslation();
  const daysLabel = t("trajectory.beforeDays", {
    maxDays: MAX_TRAJECTORY_CLEANUP_DAYS,
  });
  const { query, mutation } = useCleanupSchedule(scope, tenantId, allTenants);
  const { confirm } = useConfirmModal();
  const [editedDays, setEditedDays] = useState<number | null | undefined>();
  const [editedEnabled, setEditedEnabled] = useState<boolean | undefined>();
  const days =
    editedDays === undefined ? query.data?.retention_days : editedDays;
  const enabled = editedEnabled ?? query.data?.enabled ?? false;
  const valid =
    days != null &&
    Number.isInteger(days) &&
    days >= 1 &&
    days <= MAX_TRAJECTORY_CLEANUP_DAYS;
  const save = () => {
    if (!valid || !query.data || query.isError || mutation.isPending) return;
    mutation.mutate(
      { enabled, retention_days: days! },
      {
        onSuccess: () => {
          setEditedDays(undefined);
          setEditedEnabled(undefined);
        },
      }
    );
  };
  return (
    <Modal
      open
      title={t("trajectory.scheduledCleanup")}
      centered
      closable={{ "aria-label": t("trajectory.close") }}
      mask={{ closable: false }}
      cancelText={t("trajectory.close")}
      onCancel={onClose}
      footer={
        <div className="flex justify-end gap-4">
          <Button onClick={onClose}>{t("trajectory.close")}</Button>
          <Button
            type="primary"
            disabled={
              !valid || !query.data || query.isError || mutation.isPending
            }
            onClick={() => {
              if (allTenants) {
                confirm({
                  title: t("trajectory.confirmScheduleAll"),
                  content: t("trajectory.scheduleAllHelp"),
                  okText: t("trajectory.syncAllTenants"),
                  danger: false,
                  onOk: save,
                });
              } else save();
            }}
          >
            {t(
              mutation.isPending
                ? "trajectory.savingSchedule"
                : "trajectory.saveSchedule"
            )}
          </Button>
        </div>
      }
    >
      <div className="flex flex-col gap-4">
        {query.isPending && <Spin />}
        {query.isError && (
          <TrajectoryError
            error={query.error}
            retry={() => void query.refetch()}
          />
        )}
        {query.data && !query.isError && (
          <>
            {allTenants && query.data.mixed && (
              <Alert
                type="warning"
                showIcon
                title={t("trajectory.scheduleMixed")}
              />
            )}
            <label className="flex items-center justify-between gap-3">
              <span>{t("trajectory.scheduleEnabled")}</span>
              <Switch
                aria-label={t("trajectory.scheduleEnabled")}
                checked={enabled}
                disabled={mutation.isPending}
                onChange={(value) => {
                  setEditedEnabled(value);
                  mutation.reset();
                }}
              />
            </label>
            <label className="flex items-center gap-3">
              <span>{daysLabel}</span>
              <InputNumber
                aria-label={daysLabel}
                min={1}
                max={MAX_TRAJECTORY_CLEANUP_DAYS}
                precision={0}
                value={days}
                disabled={!enabled || mutation.isPending}
                onInput={(value) => {
                  setEditedDays(value.trim() === "" ? null : Number(value));
                  mutation.reset();
                }}
                onChange={(value) => {
                  setEditedDays(value);
                  mutation.reset();
                }}
              />
            </label>
            <Alert
              type="info"
              showIcon
              title={t("trajectory.scheduleTime")}
              description={t(
                allTenants
                  ? "trajectory.scheduleAllHelp"
                  : "trajectory.scheduleHelp"
              )}
            />
          </>
        )}
        {mutation.isError && (
          <TrajectoryError error={mutation.error} retry={save} />
        )}
        {mutation.isSuccess && (
          <Alert
            type="success"
            showIcon
            title={t(
              allTenants
                ? "trajectory.scheduleSynced"
                : "trajectory.scheduleSaved",
              {
                count: mutation.data?.tenant_count ?? 0,
              }
            )}
          />
        )}
      </div>
    </Modal>
  );
}
