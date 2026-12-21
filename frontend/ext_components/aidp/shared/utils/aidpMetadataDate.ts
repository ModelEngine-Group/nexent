// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import dayjs, { type Dayjs } from "dayjs";
import utc from "dayjs/plugin/utc";

dayjs.extend(utc);

export const METADATA_DATE_FORMAT = "YYYY-MM-DD HH:mm:ss";
const AIDP_OFFSET_HOURS = 8;
export const metadataDatePickerProps = {
  format: METADATA_DATE_FORMAT,
  showTime: { defaultOpenValue: dayjs().startOf("day") },
  showNow: false,
};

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
  const parsed = dayjs.utc(value);
  return (
    parsed.isValid() &&
    formats.some((format) => parsed.format(format) === value)
  );
}

/** AIDP returns seconds on chunks and wall-clock strings on rule conditions. */
export function parseAidpMetadataDate(value: unknown): Dayjs | null {
  if (dayjs.isDayjs(value)) return value.isValid() ? value : null;
  if (
    (typeof value !== "number" && typeof value !== "string") ||
    !validMetadataDate(value)
  )
    return null;
  // The picker works with calendar components. Keep them in UTC mode so
  // browser time zones and daylight saving cannot shift the displayed wall time.
  return typeof value === "number"
    ? dayjs.utc(value * 1000).add(AIDP_OFFSET_HOURS, "hour")
    : dayjs.utc(value.trim());
}

export const formatAidpMetadataDate = (value: unknown): string =>
  parseAidpMetadataDate(value)?.format(METADATA_DATE_FORMAT) ?? "";

/** A picker selection is a wall time, even when the browser is outside UTC+8. */
export const metadataDateSeconds = (date: Dayjs): number =>
  dayjs
    .utc(date.format(METADATA_DATE_FORMAT))
    .subtract(AIDP_OFFSET_HOURS, "hour")
    .unix();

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
