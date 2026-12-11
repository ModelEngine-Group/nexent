// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App } from "antd";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { readModelDraft } from "../../lib/conversationModelDrafts";
import { ModelSelector } from "../../app/[locale]/newchat/ui/model-selector";
import type {
  ConversationModelPreferenceView,
  ModelParameterRule,
} from "../../types/modelProfile";

const api = vi.hoisted(() => ({
  getModelOutlet: vi.fn(),
  getConversationModelPreferences: vi.fn(),
  patchConversationModelPreferences: vi.fn(),
}));
vi.mock("../../services/modelProfileService", () => api);
vi.mock("@assistant-ui/react", () => ({
  useAui: () => ({ modelContext: () => ({ register: () => () => undefined }) }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
const numeric = (key: string): ModelParameterRule => ({
  key,
  visible: true,
  editable: true,
  required: false,
  ui_group: "sampling",
  allowed_scopes: ["conversation"],
  schema: {
    type: "number",
    minimum: 0,
    maximum: key === "temperature" ? 2 : 1,
  },
});
let saved: ConversationModelPreferenceView;
beforeEach(() => {
  vi.clearAllMocks();
  saved = {
    config_revision: 7,
    parameter_values: {},
    defaults: { temperature: 0.7, top_p: 1, enable_thinking: false },
    issues: [],
    field_specs: [
      numeric("temperature"),
      numeric("top_p"),
      {
        key: "enable_thinking",
        required: false,
        ui_group: "thinking",
        visible: true,
        editable: true,
        allowed_scopes: ["conversation"],
        schema: { type: "boolean" },
      },
    ],
  };
  api.getModelOutlet.mockImplementation(async () => ({
    config_revision: 7,
    profile: { parameter_values: saved.defaults },
    field_specs: saved.field_specs,
  }));
  api.getConversationModelPreferences.mockImplementation(async () =>
    structuredClone(saved)
  );
  api.patchConversationModelPreferences.mockImplementation(
    async (_cid, _mid, patch) => {
      saved.parameter_values = {
        ...saved.parameter_values,
        ...patch.parameter_values,
      };
      patch.delete_parameters.forEach(
        (key: string) => delete saved.parameter_values[key]
      );
    }
  );
});
function setup(
  conversationId: number | undefined,
  draftScope = "fresh-thread",
  options: {
    agentDefaults?: Record<string, unknown>;
    showEffort?: boolean;
  } = {}
) {
  return render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <App>
        <ModelSelector
          conversationId={conversationId}
          parameterSettingsScopeKey={draftScope}
          defaultOpen
          showEffort={options.showEffort}
          models={[
            {
              id: "42",
              name: "Profile model",
              profileSchemaVersion: 1,
              agentParameterDefaults: options.agentDefaults ?? {
                temperature: 0.5,
              },
            },
          ]}
          value="42"
        />
      </App>
    </QueryClientProvider>
  );
}
const temperatureName = "workbench.controls.temperature";
const advancedName = "workbench.controls.advanced";
async function openAdvanced() {
  if (!screen.queryByRole("button", { name: advancedName }))
    fireEvent.click(screen.getByRole("combobox"));
  const advanced = await screen.findByRole("button", { name: advancedName });
  await waitFor(() => expect(advanced).toBeEnabled());
  fireEvent.click(advanced);
  return screen.findByRole("spinbutton", { name: temperatureName });
}
async function changeSampling(name: string, value: string) {
  const field = await waitFor(() => {
    const current = screen.getByRole("spinbutton", { name });
    expect(current).toBeEnabled();
    return current;
  });
  fireEvent.change(field, { target: { value } });
  fireEvent.blur(field);
}
it("UI-SESSION-15 uses shared steppers, persists native values and resets by deletion", async () => {
  // The saved view already includes the Agent sampling default.
  saved.defaults.temperature = 0.5;
  setup(11);
  expect(
    screen.queryByRole("button", { name: "modelProfile.parameters" })
  ).not.toBeInTheDocument();
  const thinking = screen.getByRole("switch", {
    name: "chat.modelSelector.deepThinking",
  });
  await waitFor(() => expect(thinking).toBeEnabled());
  fireEvent.click(thinking);
  await waitFor(() => expect(thinking).toHaveAttribute("aria-checked", "true"));
  expect(await openAdvanced()).toHaveValue("0.5");
  expect(screen.queryByRole("slider")).not.toBeInTheDocument();
  expect(screen.getAllByRole("button", { name: "Increase Value" })).toHaveLength(2);
  await changeSampling(temperatureName, "0");
  await waitFor(() => expect(saved.parameter_values.temperature).toBe(0));
  await changeSampling(temperatureName, "");
  await waitFor(() => expect(saved.parameter_values.temperature).toBeUndefined());
  expect(screen.getByRole("spinbutton", { name: temperatureName })).toHaveValue("0.5");
  await changeSampling(temperatureName, "0.31");
  await waitFor(() => expect(saved.parameter_values.temperature).toBe(0.31));
  await changeSampling("Top P", "0.72");
  await waitFor(() => expect(saved.parameter_values.top_p).toBe(0.72));
  expect(api.patchConversationModelPreferences).toHaveBeenLastCalledWith(
    11,
    42,
    {
      parameter_values: { top_p: 0.72 },
      delete_parameters: [],
    }
  );
  expect(saved.parameter_values.temperature).toBe(0.31);
  const panel = await screen.findByRole("region", { name: advancedName });
  fireEvent.keyDown(panel, { key: "Escape" });
  expect(await openAdvanced()).toHaveValue("0.31");
  expect(screen.getByRole("spinbutton", { name: "Top P" })).toHaveValue("0.72");
  const clearSampling = (name: string) => {
    const input = screen.getByRole("spinbutton", { name });
    return within(input.closest<HTMLElement>(".ant-input-number")!)
      .getByRole("button", { name: "modelProfile.clearParameter" });
  };
  fireEvent.click(clearSampling(temperatureName));
  await waitFor(() =>
    expect(saved.parameter_values).toEqual({ enable_thinking: true, top_p: 0.72 })
  );
  expect(api.patchConversationModelPreferences).toHaveBeenLastCalledWith(
    11, 42, { parameter_values: {}, delete_parameters: ["temperature"] }
  );
  await waitFor(() => expect(clearSampling("Top P")).toBeEnabled());
  fireEvent.click(clearSampling("Top P"));
  await waitFor(() =>
    expect(saved.parameter_values).toEqual({ enable_thinking: true })
  );
  expect(api.patchConversationModelPreferences).toHaveBeenLastCalledWith(
    11, 42, { parameter_values: {}, delete_parameters: ["top_p"] }
  );
});
it("UI-SESSION-15 edits unsent conversation drafts without creating server preferences", async () => {
  setup(undefined);
  const thinking = screen.getByRole("switch", {
    name: "chat.modelSelector.deepThinking",
  });
  await waitFor(() => expect(thinking).toBeEnabled());
  fireEvent.click(thinking);
  await waitFor(() => expect(thinking).toHaveAttribute("aria-checked", "true"));
  expect(await openAdvanced()).toHaveValue("0.5");
  await changeSampling(temperatureName, "0.24");
  await waitFor(() =>
    expect(readModelDraft("fresh-thread", 42)).toEqual({
      enable_thinking: true,
      temperature: 0.24,
    })
  );
  fireEvent.keyDown(screen.getByRole("region", { name: advancedName }), {
    key: "Escape",
  });
  expect(await openAdvanced()).toHaveValue("0.24");
  expect(readModelDraft("another-thread", 42)).toEqual({});
  expect(readModelDraft("fresh-thread", 43)).toEqual({});
  expect(api.getConversationModelPreferences).not.toHaveBeenCalled();
  expect(api.patchConversationModelPreferences).not.toHaveBeenCalled();
});
it("UI-SESSION-15 keeps a failed quick save at the persisted state", async () => {
  api.patchConversationModelPreferences.mockRejectedValue(new Error("stale"));
  setup(11);
  const thinking = await screen.findByRole("switch", {
    name: "chat.modelSelector.deepThinking",
  });
  await waitFor(() => expect(thinking).toBeEnabled());
  fireEvent.click(thinking);
  await screen.findByText("modelProfile.preferencesFailed");
  expect(thinking).toHaveAttribute("aria-checked", "false");
  expect(api.patchConversationModelPreferences).toHaveBeenCalledTimes(1);
});

it("UI-SESSION-15 resets an effort by deletion and clears inactive reasoning when switched off", async () => {
  saved.defaults.enable_thinking = true;
  saved.defaults.reasoning_effort = "low";
  saved.parameter_values = { reasoning_effort: "high" };
  saved.field_specs.push({
    key: "reasoning_effort",
    visible: true,
    editable: true,
    required: false,
    ui_group: "thinking",
    allowed_scopes: ["conversation"],
    schema: { type: "string", enum: ["low", "high"] },
  });
  setup(11);
  const reset = await screen.findByRole("button", {
    name: "modelProfile.clearParameter",
  });
  fireEvent.click(reset);
  await waitFor(() =>
    expect(api.patchConversationModelPreferences).toHaveBeenLastCalledWith(
      11,
      42,
      {
        parameter_values: {},
        delete_parameters: ["reasoning_effort"],
      }
    )
  );
  await waitFor(() =>
    expect(
      screen.getByRole("switch", { name: "chat.modelSelector.deepThinking" })
    ).toBeEnabled()
  );
  fireEvent.click(
    screen.getByRole("switch", { name: "chat.modelSelector.deepThinking" })
  );
  await waitFor(() =>
    expect(api.patchConversationModelPreferences).toHaveBeenLastCalledWith(
      11,
      42,
      {
        parameter_values: { enable_thinking: false },
        delete_parameters: ["reasoning_effort"],
      }
    )
  );
});

it("retains profile sampling bounds in the shared upstream control", async () => {
  saved.field_specs[0].schema = { type: "number", minimum: 0.1, maximum: 0.6 };
  setup(11);
  const field = await openAdvanced();
  expect(field).toHaveAttribute("aria-valuemin", "0.1");
  expect(field).toHaveAttribute("aria-valuemax", "0.6");
  fireEvent.change(field, { target: { value: "0.7" } });
  fireEvent.blur(field);
  expect(field).toHaveAttribute("aria-invalid", "true");
  expect(api.patchConversationModelPreferences).not.toHaveBeenCalled();
  fireEvent.change(field, { target: { value: "0.6" } });
  fireEvent.blur(field);
  await waitFor(() => expect(saved.parameter_values.temperature).toBe(0.6));
});
it("keeps a fixed sampling field read-only while other fields remain editable", async () => {
  saved.field_specs[0].editable = false;
  setup(11);
  expect(await openAdvanced()).toBeDisabled();
  expect(screen.getByRole("spinbutton", { name: "Top P" })).toBeEnabled();
  expect(api.patchConversationModelPreferences).not.toHaveBeenCalled();
});

it("SU-AC-03 keeps sampling inputs mounted while saved preferences refresh", async () => {
  setup(11);
  await openAdvanced();
  const topP = screen.getByRole("spinbutton", { name: "Top P" });
  let release: ((view: ConversationModelPreferenceView) => void) | undefined;
  api.getConversationModelPreferences.mockImplementationOnce(
    () =>
      new Promise<ConversationModelPreferenceView>((resolve) => {
        release = resolve;
      })
  );
  await changeSampling(temperatureName, "0.31");
  await waitFor(() => expect(release).toBeDefined());
  expect(screen.getByRole("spinbutton", { name: "Top P" })).toBe(topP);
  expect(topP).toBeEnabled();
  await changeSampling("Top P", "0.72");
  await waitFor(() => expect(saved.parameter_values.top_p).toBe(0.72));
  await act(async () => {
    release!(structuredClone(saved));
  });
  expect(screen.getByRole("spinbutton", { name: "Top P" })).toBe(topP);
  await waitFor(() =>
    expect(saved.parameter_values).toEqual({ temperature: 0.31, top_p: 0.72 })
  );
});

function effortOnlyProfile(values: string[] = ["low", "high", "max"]) {
  saved.defaults = { temperature: 0.7, top_p: 1, reasoning_effort: "low" };
  saved.field_specs = [
    numeric("temperature"),
    numeric("top_p"),
    {
      ...numeric("reasoning_effort"),
      ui_group: "reasoning",
      schema: { type: "string", enum: values },
    },
  ];
}

it("AC-002 restores service-default effort without inventing a creation default", async () => {
  effortOnlyProfile();
  delete saved.defaults.reasoning_effort;
  saved.field_specs[2].default_value = "low";
  saved.parameter_values = { reasoning_effort: "high" };
  setup(11, undefined, { showEffort: true });
  const reset = await screen.findByRole("button", {
    name: "modelProfile.clearParameter",
  });
  await waitFor(() => expect(reset).toBeEnabled());
  fireEvent.click(reset);
  await waitFor(() => expect(saved.parameter_values).toEqual({}));
  await waitFor(() =>
    expect(
      screen.getByRole("combobox", {
        name: "chat.modelSelector.reasoningEffort",
      })
    ).toBeEnabled()
  );
  expect(
    screen.getAllByText("modelProfile.thinkingModeOption.default")
  ).toHaveLength(2);
  expect(
    screen.queryByRole("button", { name: "modelProfile.clearParameter" })
  ).not.toBeInTheDocument();
  expect(api.patchConversationModelPreferences).toHaveBeenCalledTimes(1);
});

it("flags historical Top P zero and deletes the override on clear", async () => {
  saved.defaults = { temperature: null };
  saved.parameter_values = { temperature: 0, top_p: 0 };
  setup(11, undefined, { agentDefaults: {} });
  expect(await openAdvanced()).toHaveValue("0");
  const topP = screen.getByRole("spinbutton", { name: "Top P" });
  expect(topP).toHaveValue("0");
  expect(topP).toHaveAttribute("aria-invalid", "true");
  await changeSampling("Top P", "0.995");
  await waitFor(() => expect(saved.parameter_values.top_p).toBe(0.995));
  await changeSampling("Top P", "");
  await waitFor(() =>
    expect(saved.parameter_values).toEqual({ temperature: 0 })
  );
  fireEvent.click(
    screen.getByRole("button", { name: "modelProfile.clearParameter" })
  );
  await waitFor(() => expect(saved.parameter_values).toEqual({}));
  await waitFor(() =>
    expect(
      screen.getByRole("spinbutton", { name: temperatureName })
    ).toHaveValue("")
  );
  expect(api.patchConversationModelPreferences).toHaveBeenLastCalledWith(
    11,
    42,
    {
      parameter_values: {},
      delete_parameters: ["temperature"],
    }
  );
});

it("TD-01 restores always-on GLM effort with a checked disabled switch and no preference write", async () => {
  effortOnlyProfile();
  setup(11);
  await waitFor(() => expect(screen.getByRole("switch")).toBeChecked());
  await waitFor(() => expect(screen.getByRole("switch")).toBeDisabled());
  expect(screen.getByRole("switch")).toBeChecked();
  expect(screen.getByRole("switch")).toBeDisabled();
  expect(screen.getByText("modelProfile.thinkingLevel.low")).toBeVisible();
  expect(api.patchConversationModelPreferences).not.toHaveBeenCalled();
});

it("TD-02 switches effort none on and off using only the canonical effort parameter", async () => {
  effortOnlyProfile(["none", "low", "high"]);
  saved.defaults.reasoning_effort = "none";
  setup(11);
  const toggle = await screen.findByRole("switch");
  expect(toggle).toHaveAttribute("aria-checked", "false");
  await waitFor(() => expect(toggle).toBeEnabled());
  fireEvent.click(toggle);
  await waitFor(() =>
    expect(saved.parameter_values).toEqual({ reasoning_effort: "low" })
  );
  fireEvent.click(screen.getByRole("switch"));
  await waitFor(() =>
    expect(saved.parameter_values).toEqual({ reasoning_effort: "none" })
  );
  expect(
    screen.getByRole("button", { name: "modelProfile.clearParameter" })
  ).toBeEnabled();
  fireEvent.click(
    screen.getByRole("button", { name: "modelProfile.clearParameter" })
  );
  await waitFor(() => expect(saved.parameter_values).toEqual({}));
  expect(
    api.patchConversationModelPreferences.mock.calls.every(
      ([, , request]) => !("enable_thinking" in request.parameter_values)
    )
  ).toBe(true);
});

it("TD-03 shows declared reasoning without controls as always on", async () => {
  saved.reasoning_status = "supported";
  saved.field_specs = [numeric("temperature"), numeric("top_p")];
  setup(11);
  await waitFor(() => expect(screen.getByRole("switch")).toBeChecked());
  await waitFor(() => expect(screen.getByRole("switch")).toBeDisabled());
  fireEvent.click(screen.getByRole("switch"));
  expect(api.patchConversationModelPreferences).not.toHaveBeenCalled();
});

it("AC-010 keeps a confirmed shutdown restriction in the conversation quick control", async () => {
  saved.reasoning_status = "supported";
  saved.reasoning_can_disable = false;
  saved.defaults.enable_thinking = true;
  setup(11);
  await waitFor(() => expect(screen.getByRole("switch")).toBeChecked());
  expect(screen.getByRole("switch")).toBeDisabled();
  fireEvent.click(screen.getByRole("switch"));
  expect(api.patchConversationModelPreferences).not.toHaveBeenCalled();
});

it.each([false, true, null])(
  "first-turn controls preserve can_disable=%s without a forbidden draft",
  async (canDisable) => {
    saved.defaults.enable_thinking = true;
    api.getModelOutlet.mockResolvedValue({
      config_revision: 7,
      profile: {
        parameter_values: saved.defaults,
        capabilities: {
          reasoning: { status: "supported", can_disable: canDisable },
        },
      },
      field_specs: saved.field_specs,
    });
    const scope = `first-turn-restriction-${canDisable}`;
    setup(undefined, scope);
    const toggle = screen.getByRole("switch");
    await waitFor(() => expect(toggle).toBeChecked());
    if (canDisable === false) {
      expect(toggle).toBeDisabled();
      fireEvent.click(toggle);
      expect(readModelDraft(scope, 42)).toEqual({});
    } else {
      await waitFor(() => expect(toggle).toBeEnabled());
      fireEvent.click(toggle);
      await waitFor(() =>
        expect(readModelDraft(scope, 42)).toEqual({ enable_thinking: false })
      );
    }
    expect(api.patchConversationModelPreferences).not.toHaveBeenCalled();
  }
);

it("AC-005 keeps quick effort usable while advanced settings is open and after a failed save", async () => {
  effortOnlyProfile();
  setup(11);
  await openAdvanced();
  const effort = screen.getByRole("combobox", {
    name: "chat.modelSelector.reasoningEffort",
  });
  await waitFor(() => expect(effort).toBeEnabled());
  fireEvent.keyDown(screen.getByRole("region", { name: advancedName }), {
    key: "Escape",
  });
  await waitFor(() =>
    expect(
      screen.queryByRole("region", { name: advancedName })
    ).not.toBeInTheDocument()
  );
  api.patchConversationModelPreferences.mockRejectedValueOnce(
    new Error("SAVE_FAILED")
  );
  fireEvent.mouseDown(effort);
  fireEvent.click(await screen.findByText("modelProfile.thinkingLevel.high"));
  await waitFor(() =>
    expect(api.patchConversationModelPreferences).toHaveBeenCalledTimes(1)
  );
  await waitFor(() =>
    expect(
      screen.getByRole("combobox", {
        name: "chat.modelSelector.reasoningEffort",
      })
    ).toBeEnabled()
  );
  expect(saved.parameter_values).toEqual({});
  expect(
    screen
      .getByRole("combobox", {
        name: "chat.modelSelector.reasoningEffort",
      })
      .closest(".ant-select")
  ).toHaveTextContent("modelProfile.thinkingLevel.low");
});

it("AC-005 ignores a delayed hover reopen after Escape until a new pointer interaction", async () => {
  setup(11);
  await openAdvanced();
  const advanced = screen.getByRole("button", { name: advancedName });
  fireEvent.mouseEnter(advanced);
  fireEvent.keyDown(document.body, { key: "Escape" });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 300));
  });
  expect(advanced).toHaveAttribute("aria-expanded", "false");
  expect(
    screen.queryByRole("region", { name: advancedName })
  ).not.toBeInTheDocument();
  fireEvent.pointerMove(advanced);
  fireEvent.mouseEnter(advanced);
  await waitFor(() =>
    expect(advanced).toHaveAttribute("aria-expanded", "true")
  );
  await waitFor(() =>
    expect(screen.getByRole("region", { name: advancedName })).toBeVisible()
  );
});

it("AC-004 lets a keyboard edit create the first explicit sampling value from service default", async () => {
  saved.defaults = {};
  setup(11, undefined, { agentDefaults: {} });
  const temperature = await openAdvanced();
  fireEvent.focus(temperature);
  expect(api.patchConversationModelPreferences).not.toHaveBeenCalled();
  fireEvent.keyDown(temperature, { key: "ArrowUp" });
  await waitFor(() =>
    expect(saved.parameter_values).toEqual({ temperature: 0.1 })
  );
  expect(temperature).toHaveValue("0.1");
});
