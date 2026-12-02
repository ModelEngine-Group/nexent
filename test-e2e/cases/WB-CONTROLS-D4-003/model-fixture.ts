// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { Page } from "playwright/test";
import { prepareWorkbench } from "../../infra/automation/d4/fixtures/workbench-controls";

type Values = Record<string, unknown>;
type Snapshot = {
  selected_model_id: number | null;
  model_parameter_preferences: Record<string, Values>;
};

const effort = [
  "auto",
  "none",
  "minimal",
  "low",
  "medium",
  "high",
  "xhigh",
  "max",
];
const models = [
  { id: 1, name: "Fixture Model", status: "supported", effort },
  { id: 2, name: "Plain Model", status: "unsupported" },
  {
    id: 3,
    name: "Automatic Model",
    status: "supported",
    effort: ["auto", "low", "high"],
  },
  { id: 4, name: "Missing Capability" },
  { id: 5, name: "unknown Capability", status: "unknown" },
  { id: 6, name: "unsupported Capability", status: "unsupported" },
  { id: 7, name: "Toggle Only Model", status: "supported" },
];

function specification(modelId: number, ordinaryAgent = false) {
  const model = models.find((entry) => entry.id === modelId)!;
  const rule = (
    key: string,
    schema: object,
    ui_group: string,
    editable = true,
  ) => ({
    key,
    schema,
    ui_group,
    editable,
    visible: true,
    required: false,
    allowed_scopes: ["conversation"],
  });
  const field_specs = [
    rule("temperature", { type: "number", minimum: 0, maximum: 2 }, "sampling"),
    rule("top_p", { type: "number", minimum: 0, maximum: 1 }, "sampling"),
    rule(
      "enable_thinking",
      { type: "boolean" },
      "thinking",
      model.status === "supported",
    ),
    ...(model.effort
      ? [
          {
            ...rule(
              "reasoning_effort",
              { type: "string", enum: model.effort },
              "thinking",
            ),
            condition: { key: "enable_thinking", op: "eq", value: true },
          },
        ]
      : []),
  ];
  const defaults = {
    enable_thinking: false,
    ...(model.id === 1
      ? { reasoning_effort: ordinaryAgent ? "high" : "medium" }
      : {}),
  };
  return { field_specs, defaults, status: model.status };
}

export async function prepareReasoningControls(page: Page) {
  const state = await prepareWorkbench(page, 1, {
    reasoning: true,
    modelEffort: "medium",
    agentEffort: "high",
  });
  const snapshots = new Map<number, Snapshot>();
  const preferenceWrites: Array<{ path: string; patch: Values }> = [];
  const snapshot = (id: number) => {
    let state = snapshots.get(id);
    if (!state) {
      state = { selected_model_id: null, model_parameter_preferences: {} };
      snapshots.set(id, state);
    }
    return state;
  };
  let modelIds = [1, 2, 3];
  await page.route("**/api/model/list**", (route) =>
    route.fulfill({
      json: {
        data: models
          .filter((model) => modelIds.includes(model.id))
          .map((model) => ({
            model_id: model.id,
            model_name: model.name,
            display_name: model.name,
            model_type: "llm",
            model_factory: "openai",
            connect_status: "available",
            profile_schema_version: 1,
          })),
      },
    }),
  );
  await page.route(/\/api\/model\/outlets\/\d+$/, (route) => {
    const spec = specification(
      Number(new URL(route.request().url()).pathname.split("/").at(-1)),
    );
    return route.fulfill({
      json: {
        data: {
          config_revision: 1,
          field_specs: spec.field_specs,
          profile: {
            parameter_values: spec.defaults,
            capabilities: spec.status
              ? { reasoning: { status: spec.status, can_disable: true } }
              : {},
          },
        },
      },
    });
  });
  await page.route(
    /\/api\/conversation\/\d+\/model_preferences(?:\/\d+)?$/,
    (route) => {
      const path = new URL(route.request().url()).pathname;
      const [, , , conversationId, , modelId] = path.split("/");
      const saved = snapshot(Number(conversationId));
      if (route.request().method() === "PATCH") {
        const patch = route.request().postDataJSON();
        preferenceWrites.push({ path, patch });
        if (modelId) {
          const values = {
            ...saved.model_parameter_preferences[modelId],
            ...patch.parameter_values,
          };
          for (const key of patch.delete_parameters ?? []) delete values[key];
          saved.model_parameter_preferences[modelId] = values;
        } else {
          saved.selected_model_id = patch.selected_model_id;
        }
      }
      if (!modelId) return route.fulfill({ json: { data: saved } });
      const spec = specification(Number(modelId), true);
      return route.fulfill({
        json: {
          data: {
            config_revision: 1,
            parameter_values: saved.model_parameter_preferences[modelId] ?? {},
            defaults: spec.defaults,
            field_specs: spec.field_specs,
            issues: [],
            reasoning_status: spec.status,
            reasoning_can_disable: true,
          },
        },
      });
    },
  );

  const setHistories = async (histories: Array<Record<string, unknown>>) => {
    await page.route(/\/api\/conversation\/agent_groups(?:\?|$)/, (route) =>
      route.fulfill({
        json: {
          code: 0,
          data: {
            items: [
              {
                group_key: "agent:7",
                agent_id: 7,
                agent_name: "Internal Analyst",
                agent_available: true,
                last_activity_time: histories[0]?.update_time,
                matched_conversation: false,
              },
            ],
            included_items: [],
            pinned_items: [],
            next_cursor: null,
          },
        },
      }),
    );
    await page.route(
      /\/api\/conversation\/agent_groups\/agent(?::|%3[Aa])7\/conversations(?:\?|$)/,
      (route) =>
        route.fulfill({
          json: {
            code: 0,
            data: { items: histories, pinned_items: [], next_cursor: null },
          },
        }),
    );
  };

  const capturePreferences = (body: {
    model_id: number;
    conversation_id?: number;
    model_parameter_preferences?: Record<string, Values>;
  }) => {
    const id = String(body.model_id);
    const saved = body.conversation_id
      ? snapshot(body.conversation_id).model_parameter_preferences[id]
      : undefined;
    return { ...saved, ...body.model_parameter_preferences?.[id] };
  };

  return {
    ...state,
    preferenceWrites,
    setHistories,
    capturePreferences,
    useModels: (ids: number[]) => {
      modelIds = ids;
    },
    bindNewRun: (conversationId: number, modelId: number, values: Values) => {
      const saved = snapshot(conversationId);
      saved.selected_model_id = modelId;
      saved.model_parameter_preferences[String(modelId)] = values;
    },
  };
}
