// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

/**
 * Pixel-width model of the member table's resizable columns.
 *
 * Widths are keyed by column key, never by index: the CAS name column is
 * conditional, and an index-keyed store would shift every stored width onto
 * the wrong column when it appears or disappears. The actions column is
 * fixed and does not participate in resizing.
 */

export const MEMBER_COLUMN_KEYS = [
  "display_name",
  "username",
  "cas_username",
  "role",
  "groups",
] as const;

export type MemberColumnKey = (typeof MEMBER_COLUMN_KEYS)[number];

export type MemberColumnWidths = Record<MemberColumnKey, number>;

/** Fallback widths used until the table container has been measured. */
export const DEFAULT_MEMBER_COLUMN_WIDTHS: MemberColumnWidths = {
  display_name: 180,
  username: 240,
  cas_username: 120,
  role: 140,
  groups: 200,
};

export const MIN_MEMBER_COLUMN_WIDTHS: MemberColumnWidths = {
  display_name: 100,
  username: 160,
  cas_username: 80,
  role: 80,
  groups: 80,
};

/** Width of the fixed actions column; it is not resizable. */
export const ACTIONS_COLUMN_WIDTH = 72;

/** antd's selection column width (the controlHeight token). */
export const SELECTION_COLUMN_WIDTH = 32;

/**
 * Shares of the measured available width, mirroring the user table's
 * proportions: the email gets a share like every other column instead of
 * absorbing all the leftover space, so it never dwarfs its neighbours.
 * Shares sum to 1; the CAS share is folded in only while it is visible.
 */
const COLUMN_SHARES: Record<MemberColumnKey, number> = {
  display_name: 0.22,
  username: 0.29,
  cas_username: 0.09,
  role: 0.16,
  groups: 0.24,
};

/**
 * Initial widths for a measured container. The CAS share is computed even
 * while the column is hidden so a sensible value is ready when it appears;
 * without it the visible shares are renormalised to fill the container.
 */
export function deriveMemberColumnWidths(
  availableWidth: number,
  showCasName: boolean
): MemberColumnWidths {
  const widths = { ...DEFAULT_MEMBER_COLUMN_WIDTHS };
  // Renormalise over the visible shares so the columns always fill the
  // container exactly, regardless of which columns are shown.
  const visibleShare = MEMBER_COLUMN_KEYS.reduce(
    (sum, key) => (key === "cas_username" && !showCasName ? sum : sum + COLUMN_SHARES[key]),
    0
  );
  for (const key of MEMBER_COLUMN_KEYS) {
    widths[key] = Math.max(
      MIN_MEMBER_COLUMN_WIDTHS[key],
      Math.round((availableWidth * COLUMN_SHARES[key]) / visibleShare)
    );
  }
  return widths;
}

/**
 * Clamp a dragged width and compensate the neighboring resizable column so
 * the total stays constant (same contract as the agents table). The neighbor
 * is the next visible column, or the previous one for the last column; a
 * hidden CAS column is skipped so it can never absorb a delta.
 */
export function resizeMemberColumns(
  widths: MemberColumnWidths,
  key: MemberColumnKey,
  width: number,
  visibleKeys: readonly MemberColumnKey[]
): MemberColumnWidths {
  if (!Number.isFinite(width)) return widths;
  const index = visibleKeys.indexOf(key);
  if (index < 0) return widths;
  const nextWidth = Math.round(
    Math.min(4096, Math.max(MIN_MEMBER_COLUMN_WIDTHS[key], width))
  );
  if (visibleKeys.length < 2) return { ...widths, [key]: nextWidth };
  const neighbor =
    visibleKeys[index === visibleKeys.length - 1 ? index - 1 : index + 1];
  const delta = nextWidth - widths[key];
  return {
    ...widths,
    [key]: nextWidth,
    [neighbor]: Math.max(
      MIN_MEMBER_COLUMN_WIDTHS[neighbor],
      widths[neighbor] - delta
    ),
  };
}
