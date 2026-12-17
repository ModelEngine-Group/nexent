// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect, useRef, useState } from "react";
import { CircleHelp, Download } from "lucide-react";
import {
  Alert,
  Button,
  Drawer,
  Grid,
  Steps,
  Table,
  Tag,
  Tooltip,
  Typography,
  Upload,
} from "antd";
import type { TableColumnsType } from "antd";
import { Trans, useTranslation } from "react-i18next";

import { USER_ROLES } from "@/const/auth";
import { getTenantResourceLimitMessage } from "@/const/errorMessageI18n";
import { roleLabelKey } from "@/lib/roles";
import { ApiError } from "@/services/api";
import {
  closeUserImport,
  downloadUserImportWorkbook,
  executeUserImport,
  previewUserImport,
} from "@/services/userImportService";
import type {
  UserImportBatch,
  UserImportRow,
} from "@/services/userImportService";

import PasswordVisibilityButton from "./PasswordVisibilityButton";

interface Props {
  tenantId: string;
  onClose: () => void;
  onImported: () => void;
}

const prefix = "tenantResources.userImport.";
const errors = new Set([
  "workbook_size",
  "workbook_invalid",
  "workbook_headers",
  "workbook_row_limit",
  "workbook_empty",
  "batch_unavailable",
  "batch_capacity",
  "preview_changed",
  "preview_has_problems",
  "last_admin",
  "admin_limit",
]);

function ImportResultPassword({ password }: { password: string }) {
  const [visible, setVisible] = useState(false);
  return (
    <span className="inline-flex max-w-full items-center gap-1">
      <span
        className="min-w-0 font-mono text-body-1 [overflow-wrap:anywhere]"
        aria-hidden={!visible}
      >
        {visible ? password : "••••••••"}
      </span>
      <PasswordVisibilityButton
        visible={visible}
        onToggle={() => setVisible((current) => !current)}
      />
    </span>
  );
}

export default function UserImportDrawer({
  tenantId,
  onClose,
  onImported,
}: Props) {
  const { t } = useTranslation("common");
  const { xs } = Grid.useBreakpoint();
  const [preview, setPreview] = useState<UserImportBatch>();
  const [result, setResult] = useState<UserImportBatch>();
  const [busy, setBusy] = useState(false);
  const [downloaded, setDownloaded] = useState(false);
  const [error, setError] = useState("");
  const batchRef = useRef<string | undefined>(undefined);
  const mounted = useRef(false);
  const step = result ? 2 : preview ? 1 : 0;

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      if (batchRef.current) {
        void closeUserImport(tenantId, batchRef.current).catch(() => undefined);
      }
    };
  }, [tenantId]);

  const run = async (
    action: () => Promise<void>,
    batchUnavailableKey = "batch_unavailable"
  ) => {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (cause) {
      const code = cause instanceof ApiError ? String(cause.code) : "";
      const detail = code === "batch_unavailable" ? batchUnavailableKey : code;
      const key =
        code === "USER_BULK_OPERATION_RUNNING"
          ? "tenantResources.users.bulkOperationRunning"
          : prefix + (errors.has(code) ? `error.${detail}` : "error.generic");
      setError(getTenantResourceLimitMessage(cause, t) ?? t(key));
    } finally {
      setBusy(false);
    }
  };

  const download = (kind: "template" | "problems" | "result") =>
    run(
      async () => {
        await downloadUserImportWorkbook(
          tenantId,
          kind,
          kind === "template" ? undefined : preview?.batch_id
        );
        if (kind === "result") setDownloaded(true);
      },
      kind === "result" ? "result_unavailable" : undefined
    );

  const reset = (close: boolean) =>
    run(async () => {
      if (preview) await closeUserImport(tenantId, preview.batch_id);
      batchRef.current = undefined;
      if (close) onClose();
      else setPreview(undefined);
    });

  const execute = () =>
    run(async () => {
      if (!preview) return;
      setResult(await executeUserImport(tenantId, preview.batch_id));
      onImported();
    });

  const identityColumns: TableColumnsType<UserImportRow> = [
    {
      title: t(prefix + "email"),
      dataIndex: "email",
      render: (email: string) => (
        <span className="font-medium [overflow-wrap:anywhere]">{email}</span>
      ),
    },
    { title: t(prefix + "name"), dataIndex: "name" },
  ];
  const renderRoles = (roles: string) =>
    roles
      .split(/[,，]/)
      .map((value) => value.trim())
      .filter(Boolean)
      .map((role) => {
        const key = roleLabelKey(role);
        return key === "common.unknown" ? role : t(key);
      })
      .join(t(prefix + "valueSeparator"));
  const roleColumn = {
    title: t(prefix + "roles"),
    dataIndex: "roles",
    render: (roles: string, row: UserImportRow) =>
      renderRoles(
        roles?.trim() || (row.action === "create" ? USER_ROLES.USER : "")
      ),
  };
  const groupColumn = {
    title: t(prefix + "groups"),
    dataIndex: "groups",
    render: (groups: string) => (
      <span className="[overflow-wrap:anywhere]">{groups}</span>
    ),
  };
  const previewColumns: TableColumnsType<UserImportRow> = [
    {
      title: t(prefix + "status"),
      dataIndex: "action",
      width: 80,
      render: (_, row) => (
        <Tag
          color={
            { create: "green", update: "blue", problem: "orange" }[row.action]
          }
        >
          {t(prefix + row.action)}
        </Tag>
      ),
    },
    ...identityColumns,
    roleColumn,
    groupColumn,
    {
      title: t(prefix + "details"),
      render: (_, row) => (
        <Typography.Text
          type={row.issues?.length ? "danger" : "success"}
          style={{
            color: row.issues?.length
              ? "var(--color-error)"
              : "var(--color-success-active)",
          }}
        >
          {row.issues?.length
            ? row.issues
                .map((issue) =>
                  t(prefix + "issue." + issue.code, { value: issue.value })
                )
                .join(" / ")
            : t(
                prefix +
                  (row.action === "update" && (!row.roles || !row.groups)
                    ? "preserveBlank"
                    : row.action === "update"
                      ? "preserveUsername"
                      : "passed")
              )}
        </Typography.Text>
      ),
    },
  ];
  const resultColumns: TableColumnsType<UserImportRow> = [
    ...identityColumns,
    roleColumn,
    groupColumn,
    {
      title: (
        <span className="inline-flex items-center gap-1">
          {t(prefix + "password")}
          <Tooltip
            title={t(prefix + "resultHint")}
            trigger={["hover", "focus"]}
          >
            <Button
              type="text"
              size="small"
              icon={<CircleHelp size={16} aria-hidden />}
              aria-label={t(prefix + "resultHint")}
            />
          </Tooltip>
        </span>
      ),
      dataIndex: "password",
      render: (password: string) =>
        password ? (
          <ImportResultPassword password={password} />
        ) : (
          <Typography.Text type="secondary">
            {t(prefix + "passwordUnchanged")}
          </Typography.Text>
        ),
    },
  ];

  return (
    <Drawer
      open
      title={t(prefix + "title")}
      size="min(1120px, 100vw)"
      onClose={() => void reset(true)}
      closable={{ placement: "end", disabled: busy }}
      keyboard={!busy}
      mask={{ closable: !busy }}
      classNames={{
        title: "!text-body-3 !font-semibold",
        header: "!px-4 sm:!px-6",
        body: "!px-4 sm:!px-6",
        footer: "!px-4 !py-3 sm:!px-6",
      }}
      footer={
        <div className="flex flex-wrap justify-end gap-2">
          {step !== 2 && (
            <Button disabled={busy} onClick={() => void reset(true)}>
              {t("common.cancel")}
            </Button>
          )}
          {step === 1 && (
            <>
              <Button disabled={busy} onClick={() => void reset(false)}>
                {t(prefix + "uploadAgain")}
              </Button>
              <Button
                type="primary"
                loading={busy}
                disabled={Boolean(preview?.summary.problem)}
                onClick={() => void execute()}
              >
                {t(prefix + "confirm")}
              </Button>
            </>
          )}
          {step === 2 && (
            <>
              <Button
                type="primary"
                icon={<Download size={16} aria-hidden />}
                loading={busy}
                disabled={downloaded || result?.result_available === false}
                onClick={() => void download("result")}
              >
                {t(prefix + "download")}
              </Button>
              <Button disabled={busy} onClick={() => void reset(true)}>
                {t("common.close")}
              </Button>
            </>
          )}
        </div>
      }
    >
      <div className="mb-5 border-b border-[var(--color-border-separator)] pb-4">
        <Steps
          current={step}
          size="small"
          responsive={false}
          titlePlacement={xs ? "vertical" : "horizontal"}
          items={["upload", "check", "result"].map((key) => ({
            title: t(prefix + key),
          }))}
          className="w-full"
        />
      </div>
      {error && (
        <Alert
          type="error"
          showIcon
          style={{ marginBottom: 16 }}
          title={error}
        />
      )}
      {step === 0 && (
        <div>
          <Typography.Paragraph type="secondary" className="max-w-prose">
            {t(prefix + "uploadHint")}
          </Typography.Paragraph>
          <Upload.Dragger
            accept=".xlsx"
            height={132}
            showUploadList={false}
            disabled={busy}
            beforeUpload={(file) => {
              if (!file.name.toLowerCase().endsWith(".xlsx")) {
                setError(t(prefix + "error.workbook_invalid"));
              } else {
                void run(async () => {
                  const next = await previewUserImport(tenantId, file);
                  if (!mounted.current) {
                    await closeUserImport(tenantId, next.batch_id);
                    return;
                  }
                  batchRef.current = next.batch_id;
                  setPreview(next);
                });
              }
              return Upload.LIST_IGNORE;
            }}
          >
            <div className="px-2">
              <Typography.Text strong className="block text-base">
                {t(prefix + "dropFile")}
              </Typography.Text>
              <Typography.Text
                type="secondary"
                className="mt-1 block text-body-1"
              >
                {t(prefix + "fileLimit")}
              </Typography.Text>
            </div>
          </Upload.Dragger>
          <Button
            type="link"
            icon={<Download size={16} aria-hidden />}
            style={{ marginTop: 12, paddingInline: 0 }}
            disabled={busy}
            onClick={() => void download("template")}
          >
            {t(prefix + "template")}
          </Button>
        </div>
      )}
      {step === 1 && preview && (
        <div className="flex flex-col gap-4">
          <div className="flex min-h-12 flex-wrap items-center justify-between gap-x-4 gap-y-1 rounded-base border border-[var(--color-border-separator)] px-3 py-2 text-body-2 tabular-nums">
            <span>
              <Trans
                t={t}
                i18nKey={prefix + "previewSummary"}
                values={preview.summary}
                components={{
                  issues: (
                    <Typography.Text
                      type={preview.summary.problem ? "danger" : undefined}
                      strong={Boolean(preview.summary.problem)}
                      style={{
                        color: preview.summary.problem
                          ? "var(--color-error)"
                          : undefined,
                      }}
                    />
                  ),
                }}
              />
            </span>
            {preview.summary.problem > 0 && (
              <Button
                type="link"
                icon={<Download size={16} aria-hidden />}
                style={{ paddingInline: 0 }}
                disabled={busy}
                onClick={() => void download("problems")}
              >
                {t(prefix + "downloadProblems")}
              </Button>
            )}
          </div>
          {preview.summary.problem > 0 && (
            <Alert
              type="warning"
              showIcon
              title={t(prefix + "resolveProblems")}
            />
          )}
          <Table
            size="small"
            rowKey="line"
            columns={previewColumns}
            dataSource={preview.rows}
            pagination={{ hideOnSinglePage: true }}
            scroll={{ x: 620 }}
          />
        </div>
      )}
      {result && (
        <>
          <Alert
            style={{ marginBottom: 16 }}
            type="success"
            showIcon
            title={
              <Typography.Text strong className="tabular-nums">
                {t(prefix + "resultSummary", result.summary)}
              </Typography.Text>
            }
          />
          <Table
            size="small"
            rowKey="email"
            columns={resultColumns}
            dataSource={result.rows}
            pagination={{ hideOnSinglePage: true }}
            scroll={{ x: 620 }}
          />
          {result.result_available === false && (
            <Alert
              className="mt-3"
              type="warning"
              showIcon
              title={t(prefix + "error.result_unavailable")}
            />
          )}
        </>
      )}
    </Drawer>
  );
}
