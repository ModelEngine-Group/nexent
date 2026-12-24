// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import React, { useMemo, useState } from "react";
import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";
import { Button, DatePicker, Input, Modal, Select, Tooltip } from "antd";
import { DeleteOutlined, InfoCircleOutlined } from "@ant-design/icons";

import {
  byteCountText,
  metadataTextTooLong,
  METADATA_VALUE_MAX_BYTES,
  numericInputError,
} from "@/ext_components/aidp/shared/utils/aidpOntologyValidation";
import type { AidpOntologyMetadataField } from "@/ext_components/aidp/shared/types/ontology";
import {
  formatAidpMetadataDate,
  validMetadataDate,
  metadataDatePickerProps,
  METADATA_DATE_FORMAT,
  parseAidpMetadataDate,
} from "@/ext_components/aidp/shared/utils/aidpMetadataDate";
import styles from "./AidpSemanticChunks.module.css";

export const AIDP_METADATA_ROW_LIMIT = 20;

export interface AidpMetadataRow {
  fieldName: string;
  value: string | number | null;
  numberDraft?: string;
  numberError?: string | null;
}

/** Parse both existing chunk values and JSON imports against the field definition. */
export function parseMetadataValue(
  field: AidpOntologyMetadataField,
  raw: unknown
) {
  if (raw == null || String(raw).trim() === "") return "";
  if (field.field_type === "date") {
    return formatAidpMetadataDate(raw);
  }
  if (field.field_type !== "number") return String(raw);
  const number = Number(raw);
  return Number.isFinite(number) &&
    (!Number.isInteger(number) || Number.isSafeInteger(number))
    ? number
    : undefined;
}

export function metadataFromRows(rows: AidpMetadataRow[]) {
  const values: Record<string, string | number | null> = {};
  for (const row of rows) {
    const value = typeof row.value === "string" ? row.value.trim() : row.value;
    if (row.fieldName && value !== "") values[row.fieldName] = value;
  }
  return values;
}

export const metadataRowTooLong = (
  row: AidpMetadataRow,
  fields: AidpOntologyMetadataField[]
) =>
  typeof row.value === "string" &&
  metadataTextTooLong(row.value) &&
  fields.some(
    (field) =>
      field.field_name === row.fieldName && field.field_type === "string"
  );

function parseMetadataDraft(
  jsonDraft: string,
  fields: AidpOntologyMetadataField[],
  batch: boolean,
  t: TFunction
): AidpMetadataRow[] | string {
  let parsed: unknown;
  // Compare against the numeric token before JSON.parse rounds it to a double.
  const numberSources = new Map<string, string>();
  try {
    parsed = JSON.parse(
      jsonDraft,
      (key, value, context?: { source?: string }) => {
        if (typeof value === "number" && context?.source)
          numberSources.set(key, context.source);
        return value;
      }
    );
  } catch {
    return t("aidpKnowledge.chunkMetadataJsonInvalid");
  }
  if (!parsed || Array.isArray(parsed) || typeof parsed !== "object")
    return t("aidpKnowledge.chunkMetadataJsonInvalid");
  const entries = Object.entries(parsed);
  if (batch && !entries.length)
    return t("aidpKnowledge.chunkMetadataAtLeastOne");
  if (entries.length > AIDP_METADATA_ROW_LIMIT)
    return t("aidpKnowledge.chunkMetadataRowLimit", {
      limit: AIDP_METADATA_ROW_LIMIT,
    });
  const matched: AidpMetadataRow[] = [];
  for (const [key, raw] of entries) {
    const field = fields.find((item) => item.field_name === key);
    if (
      !field ||
      (raw !== null && typeof raw !== "string" && typeof raw !== "number")
    )
      return t("aidpKnowledge.chunkMetadataJsonUnmatched");
    if (raw !== null) {
      if (field.field_type === "date" && !validMetadataDate(raw))
        return t("aidpKnowledge.validation.metadataDate", { field: key });
      if (field.field_type === "string" && typeof raw !== "string")
        return t("aidpKnowledge.chunkMetadataJsonUnmatched");
      if (field.field_type === "number") {
        if (typeof raw !== "number" || !Number.isFinite(raw))
          return t("aidpKnowledge.chunkMetadataInvalidNumber", { field: key });
        const error = numericInputError(
          numberSources.get(key) ?? String(raw),
          "metadata"
        );
        if (error) return t(error);
      }
    }
    const row = {
      fieldName: key,
      value: raw === null ? null : (parseMetadataValue(field, raw) ?? ""),
    };
    if (metadataRowTooLong(row, fields))
      return t("aidpKnowledge.validation.metadataBytes", { field: key });
    matched.push(row);
  }
  return matched;
}

interface AidpMetadataEditorProps {
  batch?: boolean;
  /** Metadata fields defined by the bound ontology domain. */
  fields: AidpOntologyMetadataField[];
  rows: AidpMetadataRow[];
  onChange: (rows: AidpMetadataRow[]) => void;
  submitting?: boolean;
  /** Consumer decides when the "at least one field" error should show. */
  showEmptyError?: boolean;
}

/**
 * Metadata rows editor shared by chunk editing and whole-file metadata.
 *
 * Each row picks one ontology field, shows its declared type and edits a
 * value with the matching control. The JSON dialog is generated from the
 * current rows, validates syntax and ontology keys while typing, and then
 * renders the parsed map back into the rows.
 */
const AidpMetadataEditor: React.FC<AidpMetadataEditorProps> = ({
  fields,
  rows,
  onChange,
  submitting = false,
  showEmptyError = false,
  batch = false,
}) => {
  const { t } = useTranslation();
  const [jsonOpen, setJsonOpen] = useState(false);
  const [jsonDraft, setJsonDraft] = useState("");

  const usedFields = useMemo(
    () => new Set(rows.map((row) => row.fieldName)),
    [rows]
  );
  const addableFields = fields.filter(
    (field) => !usedFields.has(field.field_name)
  );

  const handleAddRow = () => {
    const next = addableFields[0];
    if (!next || rows.length >= AIDP_METADATA_ROW_LIMIT) return;
    onChange([...rows, { fieldName: next.field_name, value: "" }]);
  };

  const handleRemoveRow = (index: number) => {
    onChange(rows.filter((_, idx) => idx !== index));
  };

  const handleRowFieldChange = (index: number, fieldName: string) => {
    onChange(
      rows.map((row, idx) => (idx === index ? { fieldName, value: "" } : row))
    );
  };

  const handleRowValueChange = (
    index: number,
    value: string | number,
    numberDraft?: string,
    numberError?: string | null
  ) => {
    onChange(
      rows.map((row, idx) =>
        idx === index ? { ...row, value, numberDraft, numberError } : row
      )
    );
  };

  const draft = jsonOpen
    ? parseMetadataDraft(jsonDraft, fields, batch, t)
    : null;
  const jsonError = typeof draft === "string" ? draft : null;
  const handleApplyJson = () => {
    if (!Array.isArray(draft)) return;
    onChange(draft);
    setJsonOpen(false);
    setJsonDraft("");
  };

  const renderValueControl = (row: AidpMetadataRow, index: number) => {
    const field = fields.find((item) => item.field_name === row.fieldName);
    if (field?.field_type === "date") {
      return (
        <DatePicker
          className={styles.metadataFieldControl}
          {...metadataDatePickerProps}
          value={parseAidpMetadataDate(row.value)}
          onChange={(date) =>
            handleRowValueChange(
              index,
              date ? date.format(METADATA_DATE_FORMAT) : ""
            )
          }
          placeholder={t("aidpKnowledge.chunkMetadataDatePlaceholder")}
          disabled={submitting}
        />
      );
    }
    if (field?.field_type === "number") {
      return (
        <Input
          className={styles.metadataFieldControl}
          inputMode="decimal"
          status={row.numberError ? "error" : undefined}
          value={row.numberDraft ?? row.value ?? ""}
          onChange={(event) => {
            const raw = event.target.value;
            const error = raw.trim()
              ? numericInputError(raw, "metadata")
              : null;
            handleRowValueChange(
              index,
              error || !raw.trim() ? raw : Number(raw),
              raw,
              error
            );
          }}
          placeholder={t("aidpKnowledge.chunkMetadataNumberPlaceholder")}
          disabled={submitting}
        />
      );
    }
    return (
      <Input
        showCount={{
          formatter: ({ value }) =>
            byteCountText(
              value,
              METADATA_VALUE_MAX_BYTES,
              t("aidpKnowledge.ontologyBytesUnit")
            ),
        }}
        status={metadataRowTooLong(row, fields) ? "error" : undefined}
        className={styles.metadataFieldControl}
        value={row.value ?? ""}
        onChange={(event) => handleRowValueChange(index, event.target.value)}
        placeholder={t("aidpKnowledge.chunkMetadataTextPlaceholder")}
        disabled={submitting}
      />
    );
  };

  return (
    <div>
      <div className={styles.fieldLabelRow}>
        <span className={styles.fieldLabel}>
          {t("aidpKnowledge.chunkMetadata")}
        </span>
        <Tooltip title={t("aidpKnowledge.chunkMetadataSchemaHint")}>
          <InfoCircleOutlined className={styles.fieldInfoIcon} />
        </Tooltip>
        <Button
          type="primary"
          size="small"
          className={styles.jsonButton}
          disabled={submitting}
          onClick={() => {
            const current: Record<string, string | number | null> = {};
            for (const row of rows) {
              if (!row.fieldName) continue;
              current[row.fieldName] =
                typeof row.value === "string" ? row.value.trim() : row.value;
            }
            setJsonDraft(JSON.stringify(current, null, 2));

            setJsonOpen(true);
          }}
        >
          {t("aidpKnowledge.chunkMetadataInputJson")}
        </Button>
      </div>
      <div className={styles.metadataTableHead}>
        <span className={styles.headRequired}>
          {t("aidpKnowledge.chunkMetadataFieldName")}
        </span>
        <Tooltip title={t("aidpKnowledge.chunkMetadataTypeHint")}>
          <span>{t("aidpKnowledge.chunkMetadataType")}</span>
        </Tooltip>
        <span>{t("aidpKnowledge.chunkMetadataValue")}</span>
        <span>{t("aidpKnowledge.chunkMetadataOperation")}</span>
      </div>
      {rows.map((row, index) => {
        const field = fields.find((item) => item.field_name === row.fieldName);
        return (
          <div
            key={`${row.fieldName}-${index}`}
            className={styles.metadataTableRow}
          >
            <Select
              className={styles.metadataFieldControl}
              value={row.fieldName}
              showSearch
              optionFilterProp="label"
              options={fields
                .filter(
                  (item) =>
                    item.field_name === row.fieldName ||
                    !usedFields.has(item.field_name)
                )
                .map((item) => ({
                  value: item.field_name,
                  label: item.field_name,
                }))}
              onChange={(value: string) => handleRowFieldChange(index, value)}
              disabled={submitting}
            />
            <span className={styles.metadataTypeCell}>
              {field?.field_type ?? "—"}
            </span>
            <div className="flex min-w-0 flex-col">
              {renderValueControl(row, index)}
              {row.value === null && (
                <span>{t("aidpKnowledge.metadataWillClear")}</span>
              )}
              {row.numberError ? (
                <p role="alert" className={styles.errorText}>
                  {t(row.numberError)}
                </p>
              ) : (
                metadataRowTooLong(row, fields) && (
                  <p role="alert" className={styles.errorText}>
                    {t("aidpKnowledge.validation.metadataBytes", {
                      field: row.fieldName,
                    })}
                  </p>
                )
              )}
            </div>
            <Button
              type="text"
              size="small"
              aria-label={t("aidpKnowledge.chunkMetadataRemoveRow")}
              icon={<DeleteOutlined />}
              disabled={submitting}
              onClick={() => handleRemoveRow(index)}
            />
          </div>
        );
      })}
      <Button
        type="link"
        size="small"
        className={styles.metadataAddRow}
        disabled={
          submitting ||
          addableFields.length === 0 ||
          rows.length >= AIDP_METADATA_ROW_LIMIT
        }
        onClick={handleAddRow}
      >
        {t("aidpKnowledge.chunkMetadataAddRow", {
          count: rows.length,
          limit: AIDP_METADATA_ROW_LIMIT,
        })}
      </Button>
      {showEmptyError && (
        <p className={styles.errorText}>
          {t("aidpKnowledge.chunkMetadataAtLeastOne")}
        </p>
      )}

      <Modal
        open={jsonOpen}
        title={t("aidpKnowledge.chunkMetadataJsonTitle")}
        okText={t("aidpKnowledge.chunkMetadataJsonApply")}
        cancelText={t("common.cancel")}
        onOk={handleApplyJson}
        okButtonProps={{ disabled: !!jsonError }}
        onCancel={() => setJsonOpen(false)}
        destroyOnHidden
      >
        <p className={styles.formHint}>
          {t("aidpKnowledge.chunkMetadataJsonHint")}
        </p>
        <Input.TextArea
          rows={8}
          status={jsonError ? "error" : undefined}
          aria-invalid={!!jsonError}
          value={jsonDraft}
          onChange={(event) => {
            setJsonDraft(event.target.value);
          }}
          placeholder='{"field_name": "value"}'
        />
        {jsonError && <p className={styles.errorText}>{jsonError}</p>}
      </Modal>
    </div>
  );
};

export default AidpMetadataEditor;
