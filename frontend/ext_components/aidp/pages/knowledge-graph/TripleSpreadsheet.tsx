// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState } from "react";
import { useTranslation } from "react-i18next";
import {
  Alert,
  App,
  Button,
  Dropdown,
  Progress,
  Table,
  Typography,
  Upload,
} from "antd";
import {
  DownOutlined,
  DownloadOutlined,
  FileExcelOutlined,
  InboxOutlined,
  UploadOutlined,
} from "@ant-design/icons";
import dayjs from "dayjs";
import { ApiError } from "@/services/api";
import aidpKnowledgeService from "@/ext_components/aidp/shared/services/aidpKnowledgeService";
import type {
  AidpGraphTripleItem,
  TripleSheetGroup,
  TripleSheetPreview,
} from "@/ext_components/aidp/shared/types/graph";
import { getAidpErrorMessage } from "@/ext_components/aidp/shared/utils/aidpErrorUtils";
import { useAddAidpGraphTriples } from "./hooks/useAidpGraphQueries";
import { TripleDrawer } from "./TripleDrawer";

const BATCH_SIZE = 1500;
const MAX_MB = 20;
const isWorkbook = (file: File) =>
  file.name.toLowerCase().endsWith(".xlsx") &&
  file.size <= MAX_MB * 1024 * 1024;

interface ImportProgress {
  completed: number;
  added?: number;
}

const initialProgress: ImportProgress = { completed: 0, added: 0 };

interface Props {
  id: string;
  name: string;
  group: TripleSheetGroup;
  canEdit: boolean;
  disabled: boolean;
  selected: AidpGraphTripleItem[];
  onChanged: () => void;
}

type Download = "template" | "all" | "selected" | "failed" | "remaining";

export function TripleSpreadsheet({
  id,
  name,
  group,
  selected,
  canEdit,
  disabled,
  onChanged,
}: Props) {
  const { t, i18n } = useTranslation();
  const { message } = App.useApp();
  const [open, setOpen] = useState(false);
  const [file, setFile] = useState<File>();
  const [preview, setPreview] = useState<TripleSheetPreview>();
  const [error, setError] = useState("");
  const [checking, setChecking] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [progress, setProgress] = useState(initialProgress);
  const { completed } = progress;
  const [downloading, setDownloading] = useState<Download>();
  const add = useAddAidpGraphTriples(id);
  const mapping = group === "mappings";
  const label = t(
    mapping
      ? "aidpKnowledge.graphSubTabMappings"
      : "aidpKnowledge.graphSubTabTerminology"
  );
  const items = preview?.items ?? [];
  const busy = checking || submitting || !!downloading;
  const canRecheck = !!error && !preview && !!file && isWorkbook(file);
  const canSubmit = !!items.length && !preview?.error_count;
  const submitLabel = canRecheck
    ? t("aidpKnowledge.graphSheetRecheck")
    : error && canSubmit
      ? t("common.retry")
      : t("aidpKnowledge.graphImportSubmit");

  const fields: Record<string, string> = {
    "source.term": t(
      mapping
        ? "aidpKnowledge.graphMappingStandard"
        : "aidpKnowledge.graphTripleSourceTerm"
    ),
    "target.term": t("aidpKnowledge.graphTripleTargetTerm"),
    "target.alias": t("aidpKnowledge.graphMappingEntity"),
    "source.term_code": t(
      mapping
        ? "aidpKnowledge.graphSheetStandardCode"
        : "aidpKnowledge.graphSheetSourceCode"
    ),
    "target.term_code": t("aidpKnowledge.graphSheetTargetCode"),
    relation: t("aidpKnowledge.graphTripleRelation"),
    group_id: t("aidpKnowledge.graphTripleGroupId"),
  };

  const download = async (kind: Download) => {
    if (busy) return;
    setDownloading(kind);
    try {
      const rows =
        kind === "selected"
          ? selected
          : kind === "failed"
            ? items.slice(completed, completed + BATCH_SIZE)
            : kind === "remaining"
              ? items.slice(completed + BATCH_SIZE)
              : undefined;
      const language = i18n.language?.startsWith("en") ? "en" : "zh";
      const blob = await aidpKnowledgeService.exportGraphTriples(id, {
        group,
        language,
        ...(kind === "all" || kind === "template"
          ? { scope: kind }
          : { scope: "rows", items: rows ?? [] }),
      });
      const filename =
        kind === "template"
          ? t("aidpKnowledge.graphSheetTemplateName", { type: label })
          : [
              name,
              label,
              kind === "failed" || kind === "remaining"
                ? t("aidpKnowledge.graphSheetFile." + kind)
                : "",
              dayjs().format("YYYYMMDD"),
            ]
              .filter(Boolean)
              .join("_");
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename.replace(/[\\/:*?"<>|]/g, "_") + ".xlsx";
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (e) {
      const reason = e instanceof ApiError ? e.details?.reason : undefined;
      message.error(
        reason === "overflow" || reason === "incomplete"
          ? t("aidpKnowledge.graphSheetError." + reason)
          : getAidpErrorMessage(e, t, t("aidpKnowledge.graphSheetExportError"))
      );
    } finally {
      setDownloading(undefined);
    }
  };

  const reset = () => {
    setFile(undefined);
    setPreview(undefined);
    setProgress(initialProgress);
    setError("");
  };
  const select = async (next: File) => {
    reset();
    setFile(next);
    if (!isWorkbook(next)) {
      setError(t("aidpKnowledge.graphSheetFormat", { max: MAX_MB }));
      return;
    }
    setChecking(true);
    try {
      setPreview(
        await aidpKnowledgeService.previewGraphTriples(id, group, next)
      );
    } catch (e) {
      setError(
        getAidpErrorMessage(e, t, t("aidpKnowledge.graphSheetError.invalid"))
      );
    } finally {
      setChecking(false);
    }
  };

  const submit = async () => {
    if (busy || disabled || !canEdit) return;
    if (canRecheck) return select(file);
    if (!canSubmit || !preview) return;

    setSubmitting(true);
    setError("");
    // Resume at the first unacknowledged batch, including after repeated failures.
    let { completed: offset, added } = progress;
    try {
      while (offset < items.length) {
        const batch = items.slice(offset, offset + BATCH_SIZE);
        const result = await add.mutateAsync({
          type: mapping ? "alias" : "terminology",
          items: batch,
          is_import: true,
        });
        added =
          added == null || result.added_count == null
            ? undefined
            : added + result.added_count;
        offset += batch.length;
        setProgress({ completed: offset, added });
      }
      message.success(
        added == null
          ? t("aidpKnowledge.graphWriteAccepted")
          : t("aidpKnowledge.graphImportSuccess", {
              count: added,
              total: items.length,
            })
      );
      setOpen(false);
      reset();
    } catch (e) {
      setError(
        t("aidpKnowledge.graphSheetStopped", {
          count: offset,
          from: preview.lines[offset],
          to: preview.lines[Math.min(offset + BATCH_SIZE, items.length) - 1],
          message:
            e instanceof ApiError &&
            e.details?.reason === "triple_submission_timeout"
              ? t("aidpKnowledge.graphSheetTimeout")
              : getAidpErrorMessage(e, t, t("aidpKnowledge.graphImportFailed")),
        })
      );
    } finally {
      setSubmitting(false);
      onChanged();
    }
  };

  const sample = items.slice(0, 5).map((item, index) => ({
    key: preview?.lines[index],
    source: item.source.term,
    ...("relation" in item
      ? { relation: item.relation, target: item.target.term }
      : { target: item.target.alias }),
    group: item.group_id,
  }));

  return (
    <>
      <Dropdown
        trigger={["click"]}
        disabled={busy || disabled}
        menu={{
          items: [
            { key: "all", label: t("aidpKnowledge.graphSheetAll") },
            {
              key: "selected",
              label: t("aidpKnowledge.graphSheetSelected", {
                count: selected.length,
              }),
              disabled: !selected.length,
            },
          ],
          onClick: ({ key }) =>
            void download(key === "all" ? "all" : "selected"),
        }}
      >
        <Button icon={<DownloadOutlined />} loading={!!downloading && !open}>
          {t("aidpKnowledge.graphSheetExport")}
          <DownOutlined />
        </Button>
      </Dropdown>
      {canEdit && (
        <Button
          icon={<UploadOutlined />}
          disabled={busy || disabled}
          onClick={() => {
            reset();
            setOpen(true);
          }}
        >
          {t("aidpKnowledge.graphImportSubmit")}
        </Button>
      )}
      <TripleDrawer
        title={t("aidpKnowledge.graphSheetTitle", { type: label })}
        open={open}
        wide
        busy={submitting || checking}
        disabled={busy || disabled || !canEdit || (!canSubmit && !canRecheck)}
        submitLabel={submitLabel}
        onSubmit={() => void submit()}
        onClose={() => {
          setOpen(false);
          reset();
        }}
      >
        <div className="flex flex-col gap-5">
          <div className="flex items-center justify-between gap-4">
            <div>
              <Typography.Text strong>
                {t("aidpKnowledge.graphSheetFileLabel")}
              </Typography.Text>
              <div className="mt-1 text-sm text-gray-500">
                {t("aidpKnowledge.graphSheetFormat", { max: MAX_MB })}
              </div>
            </div>
            <Button
              icon={<DownloadOutlined />}
              loading={downloading === "template"}
              disabled={busy}
              onClick={() => void download("template")}
            >
              {t("aidpKnowledge.graphImportTemplate")}
            </Button>
          </div>
          <Upload.Dragger
            accept=".xlsx"
            maxCount={1}
            showUploadList={false}
            disabled={busy}
            beforeUpload={(next) => {
              void select(next);
              return Upload.LIST_IGNORE;
            }}
          >
            <div className="flex flex-col items-center gap-2 px-5 py-4">
              {file ? (
                <FileExcelOutlined className="text-3xl" />
              ) : (
                <InboxOutlined className="text-3xl" />
              )}
              <span className="max-w-full break-all">
                {file?.name ?? t("aidpKnowledge.graphSheetDrop")}
              </span>
              {file && (
                <Typography.Text type="secondary">
                  {(file.size / 1024).toFixed(1)} KB
                </Typography.Text>
              )}
            </div>
          </Upload.Dragger>
          {file && (
            <div className="flex items-center justify-between">
              <Typography.Text>
                {checking
                  ? t("aidpKnowledge.graphSheetChecking")
                  : items.length > 0 &&
                    t("aidpKnowledge.graphImportParsed", {
                      count: items.length,
                    })}
              </Typography.Text>
              <Button type="link" disabled={busy} onClick={reset}>
                {t("aidpKnowledge.graphSheetRemove")}
              </Button>
            </div>
          )}
          {!!preview?.error_count && (
            <Alert
              type="error"
              showIcon
              title={t("aidpKnowledge.graphSheetIssues", {
                count: preview.error_count,
              })}
              description={
                <div>
                  {preview.errors.map((issue, i) => (
                    <p key={i}>
                      {issue.line &&
                        t("aidpKnowledge.graphSheetLine", { line: issue.line })}
                      {t("aidpKnowledge.graphSheetError." + issue.code, {
                        field: fields[issue.field ?? ""],
                        first: issue.first,
                      })}
                    </p>
                  ))}
                  {preview.error_count > preview.errors.length &&
                    t("aidpKnowledge.graphImportMoreErrors", {
                      count: preview.error_count - preview.errors.length,
                    })}
                </div>
              }
            />
          )}
          {error && (
            <Alert
              type="error"
              showIcon
              title={error}
              description={
                items.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-2">
                    <p className="w-full">
                      {t("aidpKnowledge.graphSheetRetryHint")}
                    </p>
                    <Button
                      disabled={busy}
                      onClick={() => void download("failed")}
                    >
                      {t("aidpKnowledge.graphSheetFailedBatch")}
                    </Button>
                    {completed + BATCH_SIZE < items.length && (
                      <Button
                        disabled={busy}
                        onClick={() => void download("remaining")}
                      >
                        {t("aidpKnowledge.graphSheetRemaining")}
                      </Button>
                    )}
                  </div>
                )
              }
            />
          )}
          {submitting && (
            <div aria-live="polite">
              {t("aidpKnowledge.graphSheetProgress", {
                count: completed,
                total: items.length,
                batch: Math.min(
                  Math.floor(completed / BATCH_SIZE) + 1,
                  Math.ceil(items.length / BATCH_SIZE)
                ),
                batches: Math.ceil(items.length / BATCH_SIZE),
              })}
              <Progress
                percent={Math.floor((completed * 100) / items.length)}
              />
            </div>
          )}
          {!!sample.length && (
            <Table
              pagination={false}
              size="small"
              dataSource={sample}
              title={() =>
                t("aidpKnowledge.graphSheetPreview", { count: sample.length })
              }
              columns={[
                {
                  title: fields[mapping ? "target.alias" : "source.term"],
                  dataIndex: mapping ? "target" : "source",
                  ellipsis: true,
                },
                ...(!mapping
                  ? [
                      {
                        title: fields.relation,
                        dataIndex: "relation",
                        ellipsis: true,
                      },
                    ]
                  : []),
                {
                  title: fields[mapping ? "source.term" : "target.term"],
                  dataIndex: mapping ? "source" : "target",
                  ellipsis: true,
                },
                {
                  title: fields.group_id,
                  dataIndex: "group",
                  ellipsis: true,
                  render: (value?: string) => value || "—",
                },
              ]}
            />
          )}
        </div>
      </TripleDrawer>
    </>
  );
}
