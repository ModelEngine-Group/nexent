// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import dayjs from "dayjs";
import utc from "dayjs/plugin/utc";

dayjs.extend(utc);

export const monitoringTabs = [
  "overview",
  "agent",
  "model",
  "skill",
  "mcp",
] as const;
export type MonitoringTab = (typeof monitoringTabs)[number];
export type ResourceTab = Exclude<MonitoringTab, "overview">;
export type DatePreset = "week" | "month" | "custom";
export type MonitoringRange = [start: string, end: string];

export const dateFormat = "YYYY-MM-DD";
export const maxRangeDays = 366;

// Sentinel filter value for resources that carry no group ownership. Group
// filtering only reads ``group_ids`` and ignores ``ingroup_permission``.
export const UNGROUPED_GROUP = "ungrouped";

export function matchesGroupScope(
  groupIds: readonly number[] | null | undefined,
  group: string
): boolean {
  if (group === "") return true;
  if (groupIds == null) return false;
  if (group === UNGROUPED_GROUP) return groupIds.length === 0;
  const id = Number(group);
  return Number.isInteger(id) && groupIds.includes(id);
}

export function matchesMcpGroupScope(
  service: { type: string; group_ids?: readonly number[] | null },
  group: string
): boolean {
  return (
    group === "" ||
    (service.type !== "builtin" &&
      matchesGroupScope(service.group_ids ?? [], group))
  );
}

export function getMonitoringToday(now = new Date()): string {
  return dayjs.utc(now).format(dateFormat);
}

interface MonitoringFilters {
  tenant: string;
  group: string;
  userGroup: string;
  resources: Partial<Record<ResourceTab, string>>;
  tool: string;
  datePreset: DatePreset;
  customRange: MonitoringRange | null;
}

type FilterAction =
  | { type: "tenant" | "group" | "userGroup" | "tool"; value: string }
  | { type: "resource"; tab: ResourceTab; value: string }
  | { type: "datePreset"; value: DatePreset }
  | { type: "customRange"; value: MonitoringRange | null };

export const initialMonitoringFilters: MonitoringFilters = {
  tenant: "",
  group: "",
  userGroup: "",
  resources: {},
  tool: "",
  datePreset: "week",
  customRange: null,
};

export function updateMonitoringFilters(
  state: MonitoringFilters,
  action: FilterAction
): MonitoringFilters {
  switch (action.type) {
    case "tenant":
      return action.value === state.tenant
        ? state
        : {
            ...state,
            tenant: action.value,
            group: "",
            userGroup: "",
            resources: {},
            tool: "",
          };
    case "resource":
      if (action.value === (state.resources[action.tab] ?? "")) return state;
      return {
        ...state,
        resources: { ...state.resources, [action.tab]: action.value },
        tool: action.tab === "mcp" ? "" : state.tool,
      };
    case "customRange": {
      if (action.value) {
        const [start, end] = action.value;
        const days = dayjs.utc(end).diff(dayjs.utc(start), "day");
        if (!(days >= 0 && days < maxRangeDays) || end > getMonitoringToday())
          return state;
      }
      return { ...state, customRange: action.value };
    }
    default:
      return { ...state, [action.type]: action.value };
  }
}

export function getMonitoringRange(
  preset: DatePreset,
  custom: MonitoringRange | null,
  now = new Date()
): MonitoringRange | null {
  if (preset === "custom") return custom;
  // The deployed Ops default is UTC. Send calendar dates without timestamp conversion.
  const today = getMonitoringToday(now);
  const days = preset === "week" ? 7 : 30;
  return [
    dayjs
      .utc(today)
      .subtract(days - 1, "day")
      .format(dateFormat),
    today,
  ];
}
