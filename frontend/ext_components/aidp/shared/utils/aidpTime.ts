// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import dayjs, { type Dayjs } from "dayjs";

/** Parse AIDP audit/date values without treating numeric strings as years. */
export const parseAidpDateTime = (value?: unknown): Dayjs | null => {
  if (dayjs.isDayjs(value)) return value;
  if (value === null || value === undefined || value === "") return null;
  if (typeof value === "number") {
    if (!Number.isFinite(value)) return null;
    return dayjs(value < 1_000_000_000_000 ? value * 1000 : value);
  }
  const text = String(value).trim();
  if (!text) return null;
  if (/^\d{10,13}$/.test(text)) {
    const numeric = Number(text);
    return dayjs(numeric < 1_000_000_000_000 ? numeric * 1000 : numeric);
  }
  const parsed = dayjs(text);
  return parsed.isValid() ? parsed : null;
};

/** Format AIDP audit values, which arrive as ISO strings or Unix seconds/ms. */
export const formatAidpDateTime = (value?: string | number | null): string => {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "string") {
    const text = value.trim();
    if (/^\d{4}-\d{2}-\d{2}$/.test(text)) return text;
    if (/^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}/.test(text)) {
      return text.slice(0, 16).replace("T", " ");
    }
  }
  const parsed = parseAidpDateTime(value);
  return parsed ? parsed.format("YYYY-MM-DD HH:mm") : String(value) || "—";
};

export const formatAidpDate = (value?: string | number | null): string => {
  const formatted = formatAidpDateTime(value);
  return /^\d{4}-\d{2}-\d{2}/.test(formatted)
    ? formatted.slice(0, 10)
    : formatted;
};
