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

/** Display audit timestamps in local time. Keep calendar dates free of invented times. */
export const formatAidpDateTime = (value: unknown, fallback = "—"): string => {
  const text = typeof value === "string" ? value.trim() : value;
  if (
    typeof text !== "string" &&
    typeof text !== "number" &&
    !dayjs.isDayjs(text)
  )
    return fallback;
  const dateOnly =
    typeof text === "string" && /^\d{4}[-/]\d{2}[-/]\d{2}$/.test(text);
  const parsed = parseAidpDateTime(
    typeof text === "string" && /^\d+(?:\.\d+)?$/.test(text)
      ? Number(text)
      : text
  );
  return parsed?.isValid()
    ? parsed.format(dateOnly ? "YYYY-MM-DD" : "YYYY-MM-DD HH:mm:ss")
    : fallback;
};
