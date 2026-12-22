// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useTranslation } from "react-i18next";
import type { Agent } from "@/services/agentVersionService";

type Snapshot = Pick<Agent, "tools" | "skills">;
type Resource = {
  kind: "skill" | "tool";
  name: string;
  version?: number;
  fields: Partial<
    Record<"description" | "body" | "parameters" | "presets", string>
  >;
};

function entries(values: Record<string, unknown> = {}) {
  return Object.keys(values)
    .sort()
    .map((key) => key + " = " + String(values[key]))
    .join("\n");
}

function resources(snapshot: Snapshot) {
  const rows = new Map<string, Resource>();
  for (const skill of snapshot.skills ?? []) {
    rows.set("skill:" + skill.skill_id, {
      kind: "skill",
      name: skill.name || "#" + skill.skill_id,
      version: skill.resource_version_no,
      fields: { description: skill.description, body: skill.content },
    });
  }
  for (const tool of snapshot.tools ?? []) {
    rows.set("tool:" + tool.tool_id + ":" + tool.tool_instance_id, {
      kind: "tool",
      name: tool.name || tool.origin_name || "#" + tool.tool_id,
      version: tool.resource_version_no,
      fields: {
        description: tool.description_override ?? tool.description,
        parameters: entries({
          ...tool.parameter_descriptions,
          ...tool.parameter_description_overrides,
        }),
        // Raw tool params may contain credentials. Use only the server projection.
        presets: entries(tool.visible_params),
      },
    });
  }
  return rows;
}

export function ResourceComparison({
  left,
  right,
  leftLabel,
  rightLabel,
  rollback,
}: {
  left: Snapshot;
  right: Snapshot;
  leftLabel: string;
  rightLabel: string;
  rollback?: boolean;
}) {
  const { t } = useTranslation("common", { keyPrefix: "resourceVersions" });
  const a = resources(left);
  const b = resources(right);
  const keys = [...new Set([...a.keys(), ...b.keys()])];
  if (!keys.length) return null;
  const version = (item?: Resource) =>
    !item ? t("unbound") : item.version ? "v" + item.version : t("legacy");
  return (
    <div className="mt-4 divide-y rounded-lg border text-sm">
      <div className="grid grid-cols-[38%_31%_31%] bg-gray-50 p-3 font-medium">
        <span>{t("title")}</span>
        <span>{leftLabel}</span>
        <span>
          {rollback && t("rollbackTarget") + " · "}
          {rightLabel}
        </span>
      </div>
      {keys.map((key) => {
        const before = a.get(key);
        const after = b.get(key);
        const item = before ?? after!;
        const columns = [
          "description",
          "body",
          "parameters",
          "presets",
        ] as const;
        const changed =
          before?.version !== after?.version ||
          columns.some(
            (field) => before?.fields[field] !== after?.fields[field]
          );
        return (
          <details key={key}>
            <summary className="cursor-pointer p-3 hover:bg-gray-50">
              <div className="inline-grid w-[96%] grid-cols-[36%_32%_32%] align-top">
                <strong className="break-all pr-2">
                  {t(item.kind)} · {item.name}
                </strong>
                <span>{version(before)}</span>
                <span className={changed ? "font-semibold text-blue-600" : ""}>
                  {version(after)}
                </span>
              </div>
            </summary>
            {columns.map((field) => {
              const from = before?.fields[field];
              const to = after?.fields[field];
              if (!from && !to) return null;
              return (
                <div key={field} className="px-3 pb-3">
                  <div className="mb-1 text-gray-500">{t(field)}</div>
                  <div className="grid grid-cols-2 gap-2 whitespace-pre-wrap break-words">
                    <div className="min-w-0 rounded bg-gray-50 p-2">
                      {from || "—"}
                    </div>
                    <div
                      className={
                        "min-w-0 rounded p-2 " +
                        (from !== to ? "bg-green-50" : "bg-gray-50")
                      }
                    >
                      {to || "—"}
                    </div>
                  </div>
                </div>
              );
            })}
          </details>
        );
      })}
    </div>
  );
}
