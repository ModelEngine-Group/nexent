// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect, useRef, useState } from "react";
import { Alert, Button, Input, Select } from "antd";
import { MinusCircle, Plus } from "lucide-react";
import { useTranslation } from "react-i18next";

type Kind = "string" | "number" | "boolean" | "object" | "array" | "null";
const valueTypes: Kind[] = [
  "string",
  "number",
  "boolean",
  "object",
  "array",
  "null",
];

interface Row {
  id: number;
  key: string;
  kind: Kind;
  text: string;
}

let sequence = 0;

const parameterPath = (key: string) =>
  key.startsWith("/")
    ? key
    : "/" + key.replaceAll("~", "~0").replaceAll("/", "~1");

function valueKind(value: unknown): Kind {
  if (value === null) return "null";
  if (Array.isArray(value)) return "array";
  const kind = typeof value;
  return kind === "object" || kind === "number" || kind === "boolean"
    ? kind
    : "string";
}

function makeRow(key: string, value: unknown = ""): Row {
  const kind = valueKind(value);
  return {
    id: ++sequence,
    key,
    kind,
    text: kind === "string" ? String(value) : JSON.stringify(value),
  };
}

function readValue({ kind, text }: Row): { value: unknown; valid: boolean } {
  if (kind === "string") return { value: text, valid: true };
  try {
    const value: unknown = JSON.parse(text, (_key, parsed: unknown) => {
      if (typeof parsed === "number" && !Number.isFinite(parsed))
        throw new Error("Non-finite JSON number");
      return parsed;
    });
    return { value, valid: valueKind(value) === kind };
  } catch {
    return { value: undefined, valid: false };
  }
}

function validateRows(rows: Row[]) {
  const counts = new Map<string, number>();
  for (const { key } of rows) {
    const path = parameterPath(key);
    counts.set(path, (counts.get(path) ?? 0) + 1);
  }

  return rows.map((row) => {
    const path = parameterPath(row.key);
    const { value, valid } = readValue(row);
    return {
      path,
      value,
      invalidName: !row.key.trim() || counts.get(path) !== 1,
      invalidValue: !valid,
    };
  });
}

export function parseRequestParameters(
  value: string
): Array<{ path: string; value: unknown }> | null {
  try {
    const parsed: unknown = JSON.parse(value);
    return Array.isArray(parsed) &&
      parsed.every(
        (entry) =>
          entry &&
          typeof entry === "object" &&
          typeof entry.path === "string" &&
          Object.hasOwn(entry, "value")
      )
      ? parsed
      : null;
  } catch {
    return null;
  }
}

function fromJson(value: string): Row[] {
  return (parseRequestParameters(value) ?? []).map((entry) => {
    const parts = entry.path.slice(1).split("/");
    const decoded = parts[0].replaceAll("~1", "/").replaceAll("~0", "~");
    return makeRow(
      parts.length === 1 && !decoded.startsWith("/") ? decoded : entry.path,
      entry.value
    );
  });
}

/** Keep incomplete text in the editor until the complete request can be saved. */
export function RequestParametersEditor({
  value,
  onChange,
  disabled = false,
  onValidityChange,
}: {
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
  onValidityChange?: (valid: boolean) => void;
}) {
  const { t } = useTranslation();
  const [rows, setRows] = useState(() => fromJson(value));
  const [newRowId, setNewRowId] = useState<number>();
  const emitted = useRef(value);
  useEffect(() => {
    if (value !== emitted.current) {
      setRows(fromJson(value));
      onValidityChange?.(true);
      emitted.current = value;
    }
  }, [value, onValidityChange]);

  const update = (next: Row[]) => {
    setRows(next);
    const validated = validateRows(next);
    const valid = validated.every(
      ({ invalidName, invalidValue }) => !invalidName && !invalidValue
    );
    onValidityChange?.(valid);
    if (!valid) return;

    const serialized = JSON.stringify(
      validated.map(({ path, value }) => ({ path, value }))
    );
    emitted.current = serialized;
    onChange(serialized);
  };
  const replace = (id: number, patch: Partial<Row>) =>
    update(rows.map((row) => (row.id === id ? { ...row, ...patch } : row)));
  const validated = validateRows(rows);

  return (
    <div className="@container min-w-0 space-y-2">
      <p className="text-xs text-muted-foreground">
        {t("modelProfile.extraHelp")}
      </p>
      <div className="rounded-md border border-border">
        <div
          aria-hidden="true"
          className="hidden grid-cols-[minmax(0,1fr)_minmax(0,1.35fr)_5.5rem_1.75rem] gap-2 rounded-t-md bg-muted/40 px-2.5 py-2 text-xs font-medium text-muted-foreground @min-[21rem]:grid"
        >
          <span>{t("modelProfile.parameterName")}</span>
          <span>{t("modelProfile.parameterValue")}</span>
          <span>{t("modelProfile.parameterType")}</span>
        </div>
        {rows.map((row, index) => {
          const { invalidName, invalidValue } = validated[index];
          return (
            <div
              key={row.id}
              className="grid grid-cols-[minmax(0,1fr)_5.5rem_1.75rem] items-start gap-2 border-border px-2.5 py-1.5 not-first:border-t @min-[21rem]:grid-cols-[minmax(0,1fr)_minmax(0,1.35fr)_5.5rem_1.75rem]"
            >
              <Input
                className="min-w-0 focus-visible:!ring-2 focus-visible:!ring-ring/60"
                aria-label={`${t("modelProfile.parameterName")} ${index + 1}`}
                aria-invalid={invalidName}
                status={invalidName ? "error" : undefined}
                placeholder={t("modelProfile.parameterName")}
                variant={invalidName ? "outlined" : "borderless"}
                value={row.key}
                autoFocus={row.id === newRowId}
                disabled={disabled}
                onChange={(event) =>
                  replace(row.id, { key: event.target.value })
                }
              />
              <Input.TextArea
                className="col-span-3 row-start-2 max-h-28 min-w-0 focus-visible:!ring-2 focus-visible:!ring-ring/60 @min-[21rem]:col-span-1 @min-[21rem]:row-start-auto"
                aria-label={`${t("modelProfile.parameterValue")} ${index + 1}`}
                aria-invalid={invalidValue}
                status={invalidValue ? "error" : undefined}
                rows={1}
                placeholder={t(`modelProfile.parameterExample.${row.kind}`)}
                variant={invalidValue ? "outlined" : "borderless"}
                value={row.text}
                disabled={disabled}
                onChange={(event) =>
                  replace(row.id, { text: event.target.value })
                }
              />
              <Select
                className="w-full min-w-0"
                aria-label={`${t("modelProfile.parameterType")} ${index + 1}`}
                value={row.kind}
                variant="borderless"
                disabled={disabled}
                options={valueTypes.map((kind) => ({
                  value: kind,
                  label: t(`modelProfile.valueType.${kind}`),
                }))}
                onChange={(kind: Kind) => replace(row.id, { kind })}
              />
              <Button
                aria-label={`${t("common.delete")} ${index + 1}`}
                title={t("common.delete")}
                type="text"
                disabled={disabled}
                className="!w-7 !px-0 enabled:!text-muted-foreground enabled:hover:!text-destructive"
                icon={<MinusCircle size={14} />}
                onClick={() =>
                  update(rows.filter((item) => item.id !== row.id))
                }
              />
            </div>
          );
        })}
        <div className="border-border px-1 py-0.5 not-first:border-t">
          <Button
            icon={<Plus size={14} />}
            type="text"
            className="enabled:!text-muted-foreground enabled:hover:!text-primary"
            disabled={disabled}
            onClick={() => {
              const added = makeRow("");
              setNewRowId(added.id);
              update([...rows, added]);
            }}
          >
            {t("modelProfile.addParameter")}
          </Button>
        </div>
      </div>
      {validated.some(
        ({ invalidName, invalidValue }) => invalidName || invalidValue
      ) && (
        <Alert type="error" title={t("modelProfile.parameterRowsInvalid")} />
      )}
    </div>
  );
}
