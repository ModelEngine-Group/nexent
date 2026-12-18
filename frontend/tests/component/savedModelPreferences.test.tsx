// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App } from "antd";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import {
  ConversationModelParameters,
  ConversationModelParameterSummary,
} from "@/components/model/ConversationModelParameters";
import { ApiError } from "@/services/api";
import {
  bindModelDrafts,
  patchModelDraft,
  readModelDraft,
} from "@/lib/conversationModelDrafts";

const api = vi.hoisted(() => ({
  getModelOutlet: vi.fn(),
  getConversationModelPreferences: vi.fn(),
  patchConversationModelPreferences: vi.fn(),
}));
vi.mock("@/services/modelProfileService", () => api);
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
const rule = (key: string, schema: Record<string, unknown>) => ({
  key,
  schema,
  visible: true,
  editable: true,
  required: false,
  allowed_scopes: ["conversation"],
});
const view = () => ({
  parameter_values: {},
  defaults: { enable_thinking: false, temperature: 0, top_p: 0.9 },
  field_specs: [
    rule("enable_thinking", { type: "boolean" }),
    {
      ...rule("reasoning_effort", {
        type: "string",
        enum: ["low", "medium", "high"],
      }),
      condition: { key: "enable_thinking", op: "eq", value: true },
    },
    rule("temperature", { type: "number", minimum: 0, maximum: 2 }),
    rule("top_p", { type: "number", minimum: 0.01, maximum: 1 }),
  ],
  issues: [],
  reasoning_status: "supported",
  output_limit: 102400,
});
function setup(
  conversationId?: number,
  draftScope = "saved-default-regression"
) {
  const props = {
    conversationId,
    draftScope,
    modelId: 129,
    agentDefaults: {
      enable_thinking: true,
      reasoning_effort: "auto",
      temperature: 1,
    },
  };
  return render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <App>
        <ConversationModelParameterSummary {...props} />
        <ConversationModelParameters {...props} />
      </App>
    </QueryClientProvider>
  );
}
beforeEach(() => {
  Object.values(api).forEach((fn) => fn.mockReset());
  api.getConversationModelPreferences.mockResolvedValue(view());
  api.getModelOutlet.mockResolvedValue({
    config_revision: 10,
    profile: {
      parameter_values: view().defaults,
      parameter_rules: view().field_specs,
      capabilities: { reasoning: { status: "supported" } },
    },
  });
  api.patchConversationModelPreferences.mockResolvedValue({});
});

it("enables saved thinking with the service default and no implicit effort", async () => {
  const saved = view();
  api.getConversationModelPreferences.mockImplementation(async () =>
    structuredClone(saved)
  );
  api.patchConversationModelPreferences.mockImplementation(
    async (_conversationId, _modelId, patch) => {
      saved.parameter_values = { ...patch.parameter_values };
    }
  );
  setup(766);
  const toggle = await screen.findByRole("switch");
  await waitFor(() => expect(toggle).toBeEnabled());
  expect(toggle).not.toBeChecked();
  expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
  expect(
    screen.queryByText("modelProfile.thinkingLevel.auto")
  ).not.toBeInTheDocument();
  expect(api.patchConversationModelPreferences).not.toHaveBeenCalled();
  fireEvent.click(toggle);
  await waitFor(() =>
    expect(api.patchConversationModelPreferences).toHaveBeenCalledWith(
      766,
      129,
      {
        parameter_values: { enable_thinking: true },
        delete_parameters: [],
      }
    )
  );
  await waitFor(() =>
    expect(
      screen.getAllByText("modelProfile.thinkingModeOption.default")
    ).toHaveLength(2)
  );
  expect(saved.defaults.enable_thinking).toBe(false);
});

it("unsaved drafts still merge local Agent values without writing or resetting preferences", async () => {
  const before = readModelDraft("saved-default-regression", 129);
  setup();
  await waitFor(() => expect(screen.getByRole("switch")).toBeChecked());
  expect(
    await screen.findByText("modelProfile.thinkingLevel.auto")
  ).toBeVisible();
  expect(readModelDraft("saved-default-regression", 129)).toEqual(before);
  expect(api.getConversationModelPreferences).not.toHaveBeenCalled();
  expect(api.patchConversationModelPreferences).not.toHaveBeenCalled();
});

it("displays retained first-turn parameters without replaying them over a later edit", async () => {
  const scope = "first-turn-parameters";
  patchModelDraft(scope, 129, { enable_thinking: true, temperature: 0 }, []);
  bindModelDrafts(scope, 766);
  setup(766, scope);
  const toggle = await screen.findByRole("switch");
  await waitFor(() => expect(toggle).toBeEnabled());
  expect(toggle).toBeChecked();
  expect(api.patchConversationModelPreferences).not.toHaveBeenCalled();
  fireEvent.click(toggle);
  await waitFor(() => expect(toggle).not.toBeChecked());
  expect(api.patchConversationModelPreferences).toHaveBeenCalledWith(766, 129, {
    parameter_values: { enable_thinking: false, temperature: 0 },
    delete_parameters: ["reasoning_effort"],
  });
  expect(readModelDraft(scope, 129, 766)).toEqual({});
});

it("quick edits show the structured dependency error and retain server state", async () => {
  api.patchConversationModelPreferences.mockRejectedValue(
    new ApiError("PARAMETER_DEPENDENCY", "private details", {
      field: "/reasoning_effort",
    })
  );
  setup(766);
  const toggle = await screen.findByRole("switch");
  await waitFor(() => expect(toggle).toBeEnabled());
  fireEvent.click(toggle);
  expect(
    await screen.findByText("modelProfile.validation.dependency")
  ).toBeVisible();
  expect(toggle).not.toBeChecked();
  expect(
    screen.queryByText("modelProfile.preferencesConflict")
  ).not.toBeInTheDocument();
  expect(screen.queryByText("private details")).not.toBeInTheDocument();
});

it("advanced edits display the validation category and preserve explicit server zero on failure", async () => {
  api.patchConversationModelPreferences.mockRejectedValue(
    new ApiError("FIXED_PARAMETER", "private", { field: "/temperature" })
  );
  setup(766);
  const advanced = await screen.findByRole("button", {
    name: "workbench.controls.advanced",
  });
  await waitFor(() => expect(advanced).toBeEnabled());
  fireEvent.click(advanced);
  const input = await screen.findByRole("spinbutton", {
    name: "workbench.controls.temperature",
  });
  expect(input).toHaveValue("0");
  fireEvent.input(input, { target: { value: "0.5" } });
  fireEvent.blur(input);
  await waitFor(() =>
    expect(api.patchConversationModelPreferences).toHaveBeenCalledWith(
      766,
      129,
      { parameter_values: { temperature: 0.5 }, delete_parameters: [] }
    )
  );
  expect(
    (await screen.findAllByText("modelProfile.validation.fixed")).length
  ).toBeGreaterThan(0);
  expect(input).toHaveValue("0.5");
  const saved = await api.getConversationModelPreferences.mock.results[0].value;
  expect(saved.defaults.temperature).toBe(0);
  expect(saved.parameter_values).toEqual({});
  api.patchConversationModelPreferences.mockResolvedValueOnce({});
  fireEvent.click(screen.getByRole("button", { name: "common.retry" }));
  await waitFor(() =>
    expect(api.patchConversationModelPreferences).toHaveBeenCalledTimes(2)
  );
  expect(api.patchConversationModelPreferences.mock.calls[1][2]).toEqual({
    parameter_values: { temperature: 0.5 },
    delete_parameters: [],
  });
});

it("preserves consecutive sampling edits while the first patch is in flight", async () => {
  let release!: () => void;
  const first = new Promise<void>((resolve) => { release = resolve; });
  const saved: Record<string, number> = {};
  api.getConversationModelPreferences.mockImplementation(async () => ({
    ...view(),
    defaults: { ...view().defaults, temperature: 0.7 },
    parameter_values: { ...saved },
  }));
  api.patchConversationModelPreferences.mockImplementation(async (_conversation, _model, patch) => {
    if (Object.hasOwn(patch.parameter_values, "temperature")) await first;
    Object.assign(saved, patch.parameter_values);
  });
  setup(766);
  const advanced = await screen.findByRole("button", {
    name: "workbench.controls.advanced",
  });
  await waitFor(() => expect(advanced).toBeEnabled());
  fireEvent.click(advanced);
  const temperature = await screen.findByRole("spinbutton", {
    name: "workbench.controls.temperature",
  });
  const topP = screen.getByRole("spinbutton", { name: "Top P" });

  fireEvent.input(temperature, { target: { value: "0" } });
  fireEvent.blur(temperature);
  await waitFor(() => expect(api.patchConversationModelPreferences).toHaveBeenCalledTimes(1));
  expect(topP).toBeEnabled();
  fireEvent.input(topP, { target: { value: "0.8" } });
  fireEvent.blur(topP);
  expect(topP).toHaveValue("0.8");
  expect(api.patchConversationModelPreferences).toHaveBeenCalledTimes(1);
  await act(async () => release());
  await waitFor(() => expect(saved).toEqual({ temperature: 0, top_p: 0.8 }));
  expect(api.patchConversationModelPreferences.mock.calls.map((call) => call[2])).toEqual([
    { parameter_values: { temperature: 0 }, delete_parameters: [] },
    { parameter_values: { top_p: 0.8 }, delete_parameters: [] },
  ]);
});
