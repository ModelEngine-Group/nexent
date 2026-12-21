// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import dayjs, { type Dayjs } from "dayjs";

import { formatAidpDateTime } from "@/ext_components/aidp/shared/utils/aidpTime";

/** Validate the original JSON value before Day.js can normalize invalid dates. */
export function validMetadataDate(raw: string | number) {
  if (typeof raw === "number")
    return Number.isInteger(raw) && dayjs.unix(raw).isValid();
  const value = raw.trim();
  const formats = [
    "YYYY-MM-DD",
    "YYYY/MM/DD",
    "YYYY-MM-DD HH:mm",
    "YYYY-MM-DD HH:mm:ss",
    "YYYY-MM-DDTHH:mm:ss",
  ];
  const parsed = dayjs(value);
  return (
    parsed.isValid() &&
    formats.some((format) => parsed.format(format) === value)
  );
}

const EPOCH_SECONDS_LIMIT = 1_000_000_000_000;

/** Parse AIDP date metadata without letting Day.js treat numeric strings as years. */
export const parseAidpMetadataDate = (value: unknown): Dayjs | null => {
  if (dayjs.isDayjs(value)) return value;
  if (typeof value === "number" && Number.isFinite(value)) {
    return dayjs(value < EPOCH_SECONDS_LIMIT ? value * 1000 : value);
  }
  if (typeof value !== "string") return null;
  const text = value.trim();
  if (!text) return null;
  if (/^\d+(?:\.\d+)?$/.test(text)) {
    const numeric = Number(text);
    if (!Number.isFinite(numeric)) return null;
    return dayjs(numeric < EPOCH_SECONDS_LIMIT ? numeric * 1000 : numeric);
  }
  const parsed = dayjs(text);
  return parsed.isValid() ? parsed : null;
};

/** Empty metadata must stay empty when editing a chunk. */
export const formatAidpMetadataDate = (value: unknown): string =>
  formatAidpDateTime(value, "");

/** Format a metadata value according to its ontology field type. */
export const formatAidpMetadataValue = (
  value: unknown,
  fieldType?: string
): string => {
  if (fieldType === "date") return formatAidpMetadataDate(value);
  if (value === null || value === undefined) return "";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  try {
    return JSON.stringify(value) ?? String(value);
  } catch {
    return String(value);
  }
};
