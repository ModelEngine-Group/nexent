// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useEffect, useRef, useState } from "react";
import { Input, Button } from "antd";
import { MinusCircle, Plus } from "lucide-react";
import { useTranslation } from "react-i18next";

const snapshotHeaders = (value: Record<string, string | null>) =>
  JSON.stringify(
    Object.entries(value).sort(([left], [right]) => left.localeCompare(right))
  );

const validHeaderNames = (rows: Array<{ name: string }>) => {
  const names = rows.map((row) => row.name.toLowerCase());
  return (
    rows.every((row) => /^[!#$%&'*+.^_`|~0-9A-Za-z-]+$/.test(row.name)) &&
    new Set(names).size === names.length
  );
};

/** Null means retain a named stored header; response values never reach this editor. */
export function HttpHeadersEditor({
  value,
  onChange,
  onValidityChange,
  disabled,
}: {
  value: Record<string, string | null>;
  onChange: (value: Record<string, string | null>) => void;
  onValidityChange?: (valid: boolean) => void;
  disabled?: boolean;
}) {
  const { t } = useTranslation();
  const sequence = useRef(0);
  const [rows, setRows] = useState(() =>
    Object.entries(value).map(([name, value]) => ({
      id: ++sequence.current,
      name,
      value,
    }))
  );
  const snapshot = snapshotHeaders(value);
  const externalSnapshot = useRef(snapshot);
  const emittedSnapshot = useRef(snapshot);
  useEffect(() => {
    if (snapshot === externalSnapshot.current) return;
    externalSnapshot.current = snapshot;
    if (snapshot === emittedSnapshot.current) return;
    emittedSnapshot.current = snapshot;
    const next = Object.entries(value).map(([name, value]) => ({
      id: ++sequence.current,
      name,
      value,
    }));
    setRows(next);
    onValidityChange?.(validHeaderNames(next));
  }, [snapshot, value, onValidityChange]);

  function update(next: typeof rows) {
    setRows(next);
    const valid = validHeaderNames(next);
    onValidityChange?.(valid);
    if (valid) {
      const updated = Object.fromEntries(
        next.map((row) => [row.name.toLowerCase(), row.value])
      );
      emittedSnapshot.current = snapshotHeaders(updated);
      onChange(updated);
    }
  }
  return (
    <div className="@container min-w-0 rounded-md border border-border">
      <div
        aria-hidden="true"
        className="hidden grid-cols-[minmax(0,1fr)_minmax(0,1.35fr)_5.5rem_1.75rem] gap-2 rounded-t-md bg-muted/40 px-2.5 py-2 text-xs font-medium text-muted-foreground @min-[21rem]:grid"
      >
        <span>{t("modelProfile.parameterName")}</span>
        <span>{t("modelProfile.parameterValue")}</span>
        <span>{t("modelProfile.parameterType")}</span>
      </div>
      {rows.map((row) => (
        <div
          key={row.id}
          className="grid grid-cols-[minmax(0,1fr)_5.5rem_1.75rem] items-start gap-2 border-border px-2.5 py-1.5 not-first:border-t @min-[21rem]:grid-cols-[minmax(0,1fr)_minmax(0,1.35fr)_5.5rem_1.75rem]"
        >
          <Input
            className="min-w-0 focus-visible:!ring-2 focus-visible:!ring-ring/60"
            aria-label={t("modelProfile.headerName")}
            placeholder={t("modelProfile.parameterName")}
            variant="borderless"
            value={row.name}
            disabled={disabled}
            onChange={(event) =>
              update(
                rows.map((item) =>
                  item.id === row.id
                    ? { ...item, name: event.target.value }
                    : item
                )
              )
            }
          />
          <Input.Password
            className="col-span-3 row-start-2 min-w-0 focus-within:!ring-2 focus-within:!ring-ring/60 @min-[21rem]:col-span-1 @min-[21rem]:row-start-auto"
            aria-label={t("modelProfile.headerValue")}
            value={row.value ?? ""}
            placeholder={
              row.value === null
                ? t("modelProfile.storedHeader")
                : t("modelProfile.parameterValue")
            }
            variant="borderless"
            visibilityToggle={row.value !== null && !!row.value}
            disabled={disabled}
            onChange={(event) =>
              update(
                rows.map((item) =>
                  item.id === row.id
                    ? { ...item, value: event.target.value }
                    : item
                )
              )
            }
          />
          <span className="min-w-0 self-center px-2 text-sm text-muted-foreground">
            {t("modelProfile.valueType.string")}
          </span>
          <Button
            aria-label={t("common.delete")}
            title={t("common.delete")}
            type="text"
            disabled={disabled}
            className="!w-7 !px-0 enabled:!text-muted-foreground enabled:hover:!text-destructive"
            icon={<MinusCircle size={14} />}
            onClick={() => update(rows.filter((item) => item.id !== row.id))}
          />
        </div>
      ))}
      <div className="border-border px-1 py-0.5 not-first:border-t">
        <Button
          icon={<Plus size={14} />}
          type="text"
          className="enabled:!text-muted-foreground enabled:hover:!text-primary"
          disabled={disabled}
          onClick={() =>
            update([...rows, { id: ++sequence.current, name: "", value: "" }])
          }
        >
          {t("modelProfile.addHeader")}
        </Button>
      </div>
    </div>
  );
}
