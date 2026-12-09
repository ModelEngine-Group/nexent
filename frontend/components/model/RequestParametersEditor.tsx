// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect, useRef, useState } from "react";
import { Alert, Input, InputNumber, Select, Switch, Button } from "antd";
import { Plus, Trash2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";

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
  value: unknown;
  children: Row[];
}
let sequence = 0;
const escapeKey = (key: string) =>
  key.replaceAll("~", "~0").replaceAll("/", "~1");
const parameterKey = (key: string, paths: boolean) =>
  paths && !key.startsWith("/") ? "/" + escapeKey(key) : key;
const isNumber = (value: unknown): value is number =>
  typeof value === "number" && Number.isFinite(value);

function row(key: string, value: unknown = ""): Row {
  const kind: Kind =
    value === null
      ? "null"
      : Array.isArray(value)
        ? "array"
        : typeof value === "object"
          ? "object"
          : typeof value === "number"
            ? "number"
            : typeof value === "boolean"
              ? "boolean"
              : "string";
  return {
    id: ++sequence,
    key,
    kind,
    value,
    children:
      kind === "object"
        ? Object.entries(value as Record<string, unknown>).map(([k, v]) =>
            row(k, v)
          )
        : kind === "array"
          ? (value as unknown[]).map((v) => row("", v))
          : [],
  };
}
function parseRow(item: Row): unknown {
  if (item.kind === "object")
    return Object.fromEntries(parseRows(item.children, false));
  if (item.kind === "array") return item.children.map(parseRow);
  if (item.kind === "null") return null;
  if (item.kind === "number" && !isNumber(item.value))
    throw Error("invalid number");
  return item.value;
}
function parseRows(rows: Row[], paths: boolean): Array<[string, unknown]> {
  const used = new Set<string>();
  return rows.map((item) => {
    const key = parameterKey(item.key, paths);
    if (!item.key.trim() || used.has(key)) throw Error("invalid key");
    used.add(key);
    return [key, parseRow(item)];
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
    return row(
      parts.length === 1 && !decoded.startsWith("/") ? decoded : entry.path,
      entry.value
    );
  });
}

/** Keep typed drafts local, including empty and duplicate keys, until they are valid. */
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
  const emitted = useRef(value);
  const [invalid, setInvalid] = useState(false);
  useEffect(() => {
    if (value !== emitted.current) {
      setRows(fromJson(value));
      setInvalid(false);
      onValidityChange?.(true);
      emitted.current = value;
    }
  }, [value, onValidityChange]);
  const update = (next: Row[]) => {
    setRows(next);
    try {
      const serialized = JSON.stringify(
        parseRows(next, true).map(([path, val]) => ({ path, value: val }))
      );
      emitted.current = serialized;
      setInvalid(false);
      onValidityChange?.(true);
      onChange(serialized);
    } catch {
      setInvalid(true);
      onValidityChange?.(false);
    }
  };
  return (
    <div className="space-y-3">
      <p className="text-xs text-muted-foreground">
        {t("modelProfile.extraHelp")}
      </p>
      <Rows rows={rows} onChange={update} disabled={disabled} />
      {invalid && (
        <Alert type="error" title={t("modelProfile.parameterRowsInvalid")} />
      )}
    </div>
  );
}

function Rows({
  rows,
  onChange,
  disabled,
  container,
}: {
  rows: Row[];
  onChange: (rows: Row[]) => void;
  disabled: boolean;
  container?: "object" | "array";
}) {
  const { t } = useTranslation();
  const [newRowId, setNewRowId] = useState<number>();
  const array = container === "array";
  const counts = new Map<string, number>();
  if (!array) {
    for (const item of rows) {
      const key = parameterKey(item.key, !container);
      counts.set(key, (counts.get(key) ?? 0) + 1);
    }
  }
  const replace = (id: number, patch: Partial<Row>) =>
    onChange(
      rows.map((item) => (item.id === id ? { ...item, ...patch } : item))
    );
  return (
    <div className="@container min-w-0 space-y-2.5">
      {rows.map((item, index) => {
        const invalidName =
          !item.key.trim() ||
          (counts.get(parameterKey(item.key, !container)) ?? 0) > 1;
        const invalidNumber = item.kind === "number" && !isNumber(item.value);
        const nested =
          item.kind === "object" || item.kind === "array"
            ? item.kind
            : undefined;
        const valueLabel = `${t("modelProfile.parameterValue")} ${index + 1}`;
        return (
          <div
            key={item.id}
            className={cn(
              "min-w-0 space-y-2",
              container
                ? "border-t border-border/70 pt-2.5 first:border-t-0 first:pt-0"
                : "rounded-lg border border-border bg-muted/30 p-2.5"
            )}
          >
            <div className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-2 @min-[16rem]:grid-cols-[minmax(0,1fr)_minmax(5.25rem,7rem)_auto]">
              {array ? (
                <span className="col-span-2 text-xs tabular-nums text-muted-foreground @min-[16rem]:col-span-1">
                  {t("modelProfile.parameterItem", { index: index + 1 })}
                </span>
              ) : (
                <Input
                  className="col-span-2 min-w-0 @min-[16rem]:col-span-1"
                  aria-label={`${t("modelProfile.parameterName")} ${index + 1}`}
                  aria-invalid={invalidName}
                  status={invalidName ? "error" : undefined}
                  placeholder={t("modelProfile.parameterName")}
                  value={item.key}
                  autoFocus={item.id === newRowId}
                  disabled={disabled}
                  onChange={(e) => replace(item.id, { key: e.target.value })}
                />
              )}
              <Select
                className="w-full min-w-0"
                aria-label={`${t("modelProfile.parameterType")} ${index + 1}`}
                value={item.kind}
                autoFocus={array && item.id === newRowId}
                disabled={disabled}
                getPopupContainer={(trigger) => trigger.parentElement!}
                options={valueTypes.map((kind) => ({
                  value: kind,
                  label: t(`modelProfile.valueType.${kind}`),
                }))}
                onChange={(kind: Kind) =>
                  replace(item.id, {
                    kind,
                    value:
                      kind === "number"
                        ? 0
                        : kind === "boolean"
                          ? false
                          : kind === "null"
                            ? null
                            : "",
                    children: [],
                  })
                }
              />
              <Button
                aria-label={`${t("common.delete")} ${index + 1}`}
                title={t("common.delete")}
                type="text"
                disabled={disabled}
                className="!w-8 !px-0 enabled:!text-muted-foreground enabled:hover:!text-destructive"
                icon={<Trash2 size={14} />}
                onClick={() => onChange(rows.filter((r) => r.id !== item.id))}
              />
            </div>
            {!nested && item.kind !== "null" && (
              <div className="flex min-w-0 items-center gap-2">
                <span className="shrink-0 text-xs text-muted-foreground">
                  {t("modelProfile.parameterValue")}
                </span>
                {item.kind === "string" ? (
                  <Input
                    className="min-w-0 flex-1"
                    aria-label={valueLabel}
                    value={String(item.value)}
                    disabled={disabled}
                    onChange={(e) =>
                      replace(item.id, { value: e.target.value })
                    }
                  />
                ) : item.kind === "number" ? (
                  <InputNumber
                    className="!w-full min-w-0 flex-1"
                    aria-label={valueLabel}
                    aria-invalid={invalidNumber}
                    status={invalidNumber ? "error" : undefined}
                    value={typeof item.value === "number" ? item.value : null}
                    disabled={disabled}
                    onChange={(v) => replace(item.id, { value: v })}
                  />
                ) : item.kind === "boolean" ? (
                  <div className="flex h-8 items-center">
                    <Switch
                      aria-label={valueLabel}
                      checked={item.value === true}
                      disabled={disabled}
                      onChange={(v) => replace(item.id, { value: v })}
                    />
                  </div>
                ) : null}
              </div>
            )}
            {nested && (
              <div className="min-w-0 border-s-2 border-border ps-2">
                <Rows
                  rows={item.children}
                  disabled={disabled}
                  container={nested}
                  onChange={(children) => replace(item.id, { children })}
                />
              </div>
            )}
          </div>
        );
      })}
      <Button
        icon={<Plus size={14} />}
        type={container ? "text" : "dashed"}
        className={container ? "!text-primary" : "!w-full"}
        disabled={disabled}
        onClick={() => {
          const added = row("");
          setNewRowId(added.id);
          onChange([...rows, added]);
        }}
      >
        {t(
          array
            ? "modelProfile.addArrayItem"
            : container
              ? "modelProfile.addObjectField"
              : "modelProfile.addParameter"
        )}
      </Button>
    </div>
  );
}
