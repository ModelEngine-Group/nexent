// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App } from "antd";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { ModelOutletEditDialog } from "../../app/[locale]/models/components/model/ModelOutletEditDialog";
import { ConversationModelParameters } from "../../components/model/ConversationModelParameters";

const api = vi.hoisted(() => ({
  getModelOutlet: vi.fn(),
  listModelProfiles: vi.fn(),
  listProviderProfiles: vi.fn(),
  previewModelProfile: vi.fn(),
  previewModelOutletPatch: vi.fn(),
  updateModelOutlet: vi.fn(),
  validateModelOutlet: vi.fn(),
  getConversationModelPreferences: vi.fn(),
  patchConversationModelPreferences: vi.fn(),
}));
vi.mock("../../services/modelProfileService", () => api);
vi.mock("../../components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: { role: "ADMIN" }, hasPermission: () => true }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
// The shared field's actual structured-value behavior is covered by modelOutletAddForm.
vi.mock("../../components/model/ModelParameterField", () => ({
  ThinkingDegreeHint: () => null,
  ModelParameterField: ({
    rule,
    onChange,
    onReset,
  }: {
    rule: { key: string };
    onChange: (key: string, value: unknown) => void;
    onReset: (key: string) => void;
  }) => (
    <>
      <span>{rule.key}</span>
      <button type="button" onClick={() => onChange(rule.key, 0)}>
        {rule.key}=zero
      </button>
      <button type="button" onClick={() => onReset(rule.key)}>
        {rule.key}=default
      </button>
    </>
  ),
}));
const rule = {
  key: "temperature",
  visible: true,
  editable: true,
  allowed_scopes: ["outlet", "conversation"],
  schema: { type: "number" },
};

function setup(child: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <App>{child}</App>
    </QueryClientProvider>
  );
}
async function waitForEditSaveReady() {
  const button = screen.getByRole("button", { name: "common.save" });
  await waitFor(() => expect(button).toBeEnabled(), { timeout: 5000 });
}
async function openSessionSettings() {
  const entry = screen.getByRole("button", {
    name: "workbench.controls.advanced",
  });
  await waitFor(() => expect(entry).toBeEnabled());
  fireEvent.click(entry);
}
beforeEach(() => {
  Object.values(api).forEach((method) => method.mockReset());
  api.getModelOutlet.mockResolvedValue({
    model_id: 42,
    config_revision: 7,
    field_specs: [rule],
    has_credential: true,
    profile: {
      identity: { display_name: "display", request_model_id: "exact-model" },
      connection: {
        base_url: "https://models.invalid/v1",
        ssl_verify: true,
        timeout_seconds: 60,
        concurrency_limit: null,
        credential_ref: { kind: "model_record", model_id: 42 },
      },
      capabilities: {
        context: {
          combined_window: 200000,
          input_limit: null,
          output_limit: 16000,
        },
      },
      context_configuration: {
        output_reserve_tokens: 4096,
        tokenizer_family: null,
      },
      parameter_values: { temperature: 0.7 },
      extra_api_parameters: [],
      parameter_rules: [rule],
    },
  });
  api.listModelProfiles.mockResolvedValue({
    catalog_revision: "catalog",
    items: [],
  });
  api.listProviderProfiles.mockResolvedValue({
    catalog_revision: "catalog",
    items: [],
  });
  api.previewModelOutletPatch.mockImplementation(async (_id, patch) => {
    const saved = await api.getModelOutlet.mock.results[0].value;
    return {
      catalog_revision: "saved",
      selected: { model: null, provider: null },
      candidates: { models: [], providers: [] },
      field_specs: saved.profile.parameter_rules,
      parameter_values: {
        ...saved.profile.parameter_values,
        ...patch.parameter_values,
      },
      capabilities: saved.profile.capabilities,
      conflicts: [],
    };
  });
  api.updateModelOutlet.mockResolvedValue({ config_revision: 8 });
  api.getConversationModelPreferences.mockResolvedValue({
    version: 4,
    config_revision: 7,
    parameter_values: {},
    defaults: { temperature: 0.7 },
    field_specs: [rule],
    issues: [],
  });
  api.patchConversationModelPreferences.mockResolvedValue(undefined);
});

it("shows the saved thinking format only while thinking is enabled", async () => {
  const saved = await api.getModelOutlet();
  saved.profile.parameter_rules.push({
    ...rule,
    key: "enable_thinking",
    ui_group: "reasoning",
    schema: { type: "boolean" },
  });
  saved.profile.parameter_values.enable_thinking = false;
  saved.profile.capabilities.reasoning = { status: "supported" };
  saved.profile.provenance = {
    provider_metadata: { operator_thinking: { preset: "chat_template" } },
  };
  saved.profile.extra_api_parameters = [
    { path: "/chat_template_kwargs/enable_thinking", value: "false" },
  ];
  api.updateModelOutlet.mockImplementation(async (_id, patch) => {
    Object.assign(saved.profile.parameter_values, patch.parameter_values);
    return { config_revision: ++saved.config_revision };
  });

  const open = () => setup(
    <ModelOutletEditDialog modelId={42} onClose={vi.fn()} onSuccess={vi.fn()} />
  );
  const format = "modelProfile.thinkingControl";
  const toggle = () => screen.getByRole("switch", { name: "modelProfile.thinkingToggle" });
  const save = async (enabled: boolean, call: number) => {
    await waitFor(() => expect(api.previewModelOutletPatch.mock.calls.at(-1)?.[1]).toMatchObject({
      parameter_values: { enable_thinking: enabled },
    }));
    await waitForEditSaveReady();
    fireEvent.click(screen.getByRole("button", { name: "common.save" }));
    await waitFor(() => expect(api.updateModelOutlet).toHaveBeenCalledTimes(call));
    expect(api.updateModelOutlet.mock.calls[call - 1][1]).toMatchObject({
      parameter_values: { enable_thinking: enabled },
      thinking_control: "chat_template",
      extra_api_parameters: saved.profile.extra_api_parameters,
    });
  };

  const first = open();
  await screen.findByRole("switch", { name: "modelProfile.thinkingToggle" });
  expect(toggle()).not.toBeChecked();
  expect(screen.queryByText(format, { selector: "summary" })).not.toBeInTheDocument();
  fireEvent.click(toggle());
  expect(screen.getByText(format, { selector: "summary" })).toBeInTheDocument();
  fireEvent.click(toggle());
  expect(screen.queryByText(format, { selector: "summary" })).not.toBeInTheDocument();
  fireEvent.click(toggle());
  await save(true, 1);
  first.unmount();

  const reopened = open();
  expect(await screen.findByRole("switch", { name: "modelProfile.thinkingToggle" })).toBeChecked();
  expect(screen.getByText(format, { selector: "summary" })).toBeInTheDocument();
  fireEvent.click(toggle());
  expect(screen.queryByText(format, { selector: "summary" })).not.toBeInTheDocument();
  await save(false, 2);
  reopened.unmount();

  open();
  expect(await screen.findByRole("switch", { name: "modelProfile.thinkingToggle" })).not.toBeChecked();
  expect(screen.queryByText(format, { selector: "summary" })).not.toBeInTheDocument();
}, 30000);

it("UI-LAYOUT-08 edits visible saved parameters and the displayed revision without echoing credential references or clearing an omitted key", async () => {
  const success = vi.fn();
  setup(
    <ModelOutletEditDialog modelId={42} onClose={vi.fn()} onSuccess={success} />
  );
  await screen.findByRole("heading", { name: "modelProfile.modelParameters" });
  await waitFor(() =>
    expect(
      screen.getByRole("region", { name: "modelProfile.samplingGroup" })
    ).toBeVisible()
  );
  expect(
    screen.getByRole("button", { name: "modelProfile.layout.reset" })
  ).toBeInTheDocument();
  expect(
    screen.getByRole("spinbutton", { name: "modelProfile.maximumOutput" })
  ).toHaveValue("16000");
  fireEvent.click(await screen.findByText("temperature=zero"));
  await waitForEditSaveReady();
  fireEvent.click(screen.getByRole("button", { name: "common.save" }));
  await waitFor(() => expect(success).toHaveBeenCalledOnce());
  const request = api.updateModelOutlet.mock.calls[0][1];
  expect(request.expected_revision).toBe(7);
  expect(request.parameter_values.temperature).toBe(0);
  expect(request.parameter_values).not.toHaveProperty("max_output_tokens");
  expect(request).not.toHaveProperty("api_key");
  expect(screen.queryByText("modelProfile.clearKey")).not.toBeInTheDocument();
  expect(request.connection).not.toHaveProperty("credential_ref");
}, 15000);

it("restores the saved native tool switch and submits an explicit off value", async () => {
  const saved = await api.getModelOutlet.getMockImplementation()?.();
  saved.profile.capabilities.tools = { status: "supported" };
  const success = vi.fn();
  setup(
    <ModelOutletEditDialog modelId={42} onClose={vi.fn()} onSuccess={success} />
  );
  const parameters = await screen.findByRole("region", {
    name: "modelProfile.modelParameters",
  });
  const tools = await within(parameters).findByRole("switch", {
    name: "modelProfile.nativeTools",
  });
  expect(tools).toBeChecked();
  fireEvent.click(tools);
  await waitForEditSaveReady();
  fireEvent.click(screen.getByRole("button", { name: "common.save" }));
  await waitFor(() => expect(success).toHaveBeenCalledOnce());
  expect(api.updateModelOutlet.mock.calls[0][1]).toMatchObject({
    native_tool_call_supported: false,
  });
});

it("keeps a conflicted edit open without retrying another revision", async () => {
  api.updateModelOutlet.mockRejectedValue(new Error("stale"));
  const success = vi.fn();
  setup(
    <ModelOutletEditDialog modelId={42} onClose={vi.fn()} onSuccess={success} />
  );
  await screen.findByRole("heading", { name: "modelProfile.modelParameters" });
  await waitForEditSaveReady();
  fireEvent.click(screen.getByRole("button", { name: "common.save" }));
  await waitFor(() =>
    expect(
      screen.getAllByText("modelProfile.editFailed").length
    ).toBeGreaterThan(0)
  );
  expect(success).not.toHaveBeenCalled();
  expect(api.updateModelOutlet).toHaveBeenCalledOnce();
  expect(api.updateModelOutlet.mock.calls[0][1].expected_revision).toBe(7);
}, 15000);

it.each(["retain", "replace", "clear"])(
  "AC-FIX-05 edits stored HTTP headers safely: %s",
  async (operation) => {
    const saved = await api.getModelOutlet();
    saved.http_header_names = ["x-auth"];
    api.getModelOutlet.mockResolvedValue(saved);
    setup(
      <ModelOutletEditDialog
        modelId={42}
        onClose={vi.fn()}
        onSuccess={vi.fn()}
      />
    );
    await screen.findByRole("heading", {
      name: "modelProfile.modelParameters",
    });
    fireEvent.click(screen.getByText("modelProfile.advanced"));
    const field = await screen.findByLabelText("modelProfile.headerValue");
    expect(field).toHaveValue("");
    expect(field).toHaveAttribute("placeholder", "modelProfile.storedHeader");
    if (operation === "replace")
      fireEvent.change(field, { target: { value: "new-test-header" } });
    if (operation === "clear")
      fireEvent.click(screen.getByRole("button", { name: "common.delete" }));
    await waitForEditSaveReady();
    fireEvent.click(screen.getByRole("button", { name: "common.save" }));
    await waitFor(() => expect(api.updateModelOutlet).toHaveBeenCalledOnce());
    const request = api.updateModelOutlet.mock.calls[0][1];
    if (operation === "retain")
      expect(request).not.toHaveProperty("http_headers");
    else
      expect(request.http_headers).toEqual(
        operation === "clear" ? {} : { "x-auth": "new-test-header" }
      );
  },
  15000
);

it("saves only explicitly adjusted values for the current conversation and outlet", async () => {
  setup(<ConversationModelParameters conversationId={11} modelId={42} />);
  await openSessionSettings();
  const temperature = await screen.findByRole("spinbutton", {
    name: "workbench.controls.temperature",
  });
  fireEvent.change(temperature, { target: { value: "0" } });
  fireEvent.blur(temperature);
  await waitFor(() =>
    expect(
      api.patchConversationModelPreferences
    ).toHaveBeenCalledExactlyOnceWith(11, 42, {
      parameter_values: { temperature: 0 },
      delete_parameters: [],
    })
  );
  expect(api.updateModelOutlet).not.toHaveBeenCalled();
}, 15000);

it("explicitly removes a preference without copying the outlet default", async () => {
  api.getConversationModelPreferences.mockResolvedValue({
    version: 5,
    config_revision: 7,
    parameter_values: { temperature: 0 },
    defaults: { temperature: 0.7 },
    field_specs: [rule],
    issues: [],
  });
  setup(<ConversationModelParameters conversationId={11} modelId={42} />);
  await openSessionSettings();
  fireEvent.click(
    await screen.findByRole("button", { name: "modelProfile.clearParameter" })
  );
  await waitFor(() =>
    expect(
      api.patchConversationModelPreferences
    ).toHaveBeenCalledExactlyOnceWith(11, 42, {
      parameter_values: {},
      delete_parameters: ["temperature"],
    })
  );
  expect(api.updateModelOutlet).not.toHaveBeenCalled();
}, 15000);

it("keeps a failed preference save open without retrying or changing the model", async () => {
  api.patchConversationModelPreferences.mockRejectedValue(new Error("stale"));
  setup(<ConversationModelParameters conversationId={11} modelId={42} />);
  await openSessionSettings();
  const temperature = await screen.findByRole("spinbutton", {
    name: "workbench.controls.temperature",
  });
  fireEvent.change(temperature, { target: { value: "0" } });
  fireEvent.blur(temperature);
  await waitFor(() =>
    expect(
      screen.getAllByText("modelProfile.preferencesFailed").length
    ).toBeGreaterThan(0)
  );
  expect(api.patchConversationModelPreferences).toHaveBeenCalledOnce();
  await waitFor(() =>
    expect(
      screen.getByRole("spinbutton", { name: "workbench.controls.temperature" })
    ).toHaveValue("0")
  );
  expect(api.updateModelOutlet).not.toHaveBeenCalled();
}, 15000);

it("requires a persisted conversation or an unsent thread scope before editing preferences", () => {
  setup(<ConversationModelParameters modelId={42} />);
  expect(
    screen.getByRole("button", { name: "workbench.controls.advanced" })
  ).toBeDisabled();
  expect(api.getConversationModelPreferences).not.toHaveBeenCalled();
});

it("keeps incomplete custom request rows local and disables outlet saving", async () => {
  setup(
    <ModelOutletEditDialog modelId={42} onClose={vi.fn()} onSuccess={vi.fn()} />
  );
  await screen.findByRole("heading", { name: "modelProfile.modelParameters" });
  fireEvent.click(screen.getByText("modelProfile.advanced"));
  fireEvent.click(
    screen.getByRole("button", { name: "modelProfile.addParameter" })
  );
  expect(screen.getByRole("button", { name: "common.save" })).toBeDisabled();
  await waitFor(() =>
    expect(screen.getByText("modelProfile.parameterRowsInvalid")).toBeVisible()
  );
  expect(api.updateModelOutlet).not.toHaveBeenCalled();
}, 15000);

it.each(["unknown", "unsupported"])(
  "UI-SAMPLING-10 shows required Top P even when capability is %s",
  async (status) => {
    const saved = await api.getModelOutlet();
    saved.field_specs = [{ ...rule, key: "top_p", visible: false }];
    saved.profile.capabilities.sampling = { top_p: { status } };
    api.getModelOutlet.mockResolvedValue(saved);
    setup(
      <ModelOutletEditDialog
        modelId={42}
        onClose={vi.fn()}
        onSuccess={vi.fn()}
      />
    );
    await screen.findByRole("heading", {
      name: "modelProfile.modelParameters",
    });
    fireEvent.click(screen.getByText("modelProfile.advanced"));
    await waitFor(() => expect(screen.getByText("top_p")).toBeVisible());
  }
);

it("keeps output capability separate from an existing request default", async () => {
  const saved = await api.getModelOutlet();
  saved.profile.parameter_values.max_output_tokens = 4096;
  api.getModelOutlet.mockResolvedValue(saved);
  setup(
    <ModelOutletEditDialog modelId={42} onClose={vi.fn()} onSuccess={vi.fn()} />
  );
  await screen.findByRole("heading", { name: "modelProfile.modelParameters" });
  fireEvent.click(screen.getByText("modelProfile.advanced"));
  const output = screen.getByRole("spinbutton", {
    name: "modelProfile.maximumOutput",
  });
  expect(output).toHaveValue("16000");
  fireEvent.change(output, { target: { value: "8000" } });
  await waitForEditSaveReady();
  fireEvent.click(screen.getByRole("button", { name: "common.save" }));
  await waitFor(() => expect(api.updateModelOutlet).toHaveBeenCalledOnce());
  const request = api.updateModelOutlet.mock.calls[0][1];
  expect(request.context_limits.output_limit).toBe(8000);
  expect(request.parameter_values.max_output_tokens).toBe(4096);
  expect(request.delete_parameters).not.toContain("max_output_tokens");
});

it("UI-LAYOUT-08 cancels an edited draft without saving", async () => {
  const close = vi.fn();
  setup(
    <ModelOutletEditDialog modelId={42} onClose={close} onSuccess={vi.fn()} />
  );
  await screen.findByRole("heading", { name: "modelProfile.modelParameters" });
  fireEvent.click(screen.getByText("temperature=zero"));
  fireEvent.click(screen.getByRole("button", { name: "common.cancel" }));
  expect(close).toHaveBeenCalledOnce();
  expect(api.updateModelOutlet).not.toHaveBeenCalled();
});

it("UI-LAYOUT-08 retries a failed load before exposing saved parameters", async () => {
  const saved = await api.getModelOutlet();
  api.getModelOutlet
    .mockReset()
    .mockRejectedValueOnce(new Error("offline"))
    .mockResolvedValue(saved);
  setup(
    <ModelOutletEditDialog modelId={42} onClose={vi.fn()} onSuccess={vi.fn()} />
  );
  await screen.findByText("modelProfile.loadFailed");
  expect(screen.queryByText("temperature=zero")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "common.retry" }));
  await screen.findByText("temperature=zero");
  expect(api.updateModelOutlet).not.toHaveBeenCalled();
});

it.each([true, false])(
  "UI-TLS-12 reflects saved TLS verification=%s and saves its inverse after toggling",
  async (verify) => {
    const saved = await api.getModelOutlet();
    saved.profile.connection.ssl_verify = verify;
    api.getModelOutlet.mockResolvedValue(saved);
    const success = vi.fn();
    setup(
      <ModelOutletEditDialog
        modelId={42}
        onClose={vi.fn()}
        onSuccess={success}
      />
    );
    await screen.findByRole("heading", {
      name: "modelProfile.modelParameters",
    });
    fireEvent.click(screen.getByText("modelProfile.advanced"));
    const toggle = screen.getByRole("switch", {
      name: "modelProfile.skipTlsVerify",
    });
    expect(toggle).toHaveAttribute("aria-checked", String(!verify));
    fireEvent.click(toggle);
    await waitForEditSaveReady();
    fireEvent.click(screen.getByRole("button", { name: "common.save" }));
    await waitFor(() => expect(success).toHaveBeenCalledOnce());
    expect(api.updateModelOutlet.mock.calls[0][1].connection.ssl_verify).toBe(
      !verify
    );
  },
  15000
);

it.each([
  [true, undefined, undefined],
  [false, undefined, undefined],
  [true, "", null],
  [true, "***", undefined],
  [true, "replacement-key", "replacement-key"],
  [false, "replacement-key", "replacement-key"],
] as const)(
  "UI-AUTH-13 masks saved=%s and handles input=%s",
  async (hasKey, input, expected) => {
    const saved = await api.getModelOutlet();
    saved.has_credential = hasKey;
    api.getModelOutlet.mockResolvedValue(saved);
    const success = vi.fn();
    setup(
      <ModelOutletEditDialog
        modelId={42}
        onClose={vi.fn()}
        onSuccess={success}
      />
    );
    const field = await screen.findByLabelText("modelProfile.apiKey");
    expect(field).toHaveValue(hasKey ? "********" : "");
    if (input !== undefined)
      fireEvent.change(field, { target: { value: input } });
    await waitForEditSaveReady();
    fireEvent.click(screen.getByRole("button", { name: "common.save" }));
    await waitFor(() => expect(success).toHaveBeenCalledOnce());
    const request = api.updateModelOutlet.mock.calls[0][1];
    if (expected === undefined) expect(request).not.toHaveProperty("api_key");
    else expect(request.api_key).toBe(expected);
    expect(JSON.stringify(request)).not.toContain("********");
  },
  15000
);

it("UI-AUTH-13 blocks mixed placeholder text from becoming a credential", async () => {
  setup(
    <ModelOutletEditDialog modelId={42} onClose={vi.fn()} onSuccess={vi.fn()} />
  );
  const field = await screen.findByLabelText("modelProfile.apiKey");
  fireEvent.change(field, { target: { value: "********new" } });
  expect(screen.getByRole("button", { name: "common.save" })).toBeDisabled();
  expect(api.updateModelOutlet).not.toHaveBeenCalled();
});

it.each([true, false])(
  "UI-AUTH-14 exposes visibility only for newly entered keys (saved=%s)",
  async (hasKey) => {
    const saved = await api.getModelOutlet();
    saved.has_credential = hasKey;
    api.getModelOutlet.mockResolvedValue(saved);
    setup(
      <ModelOutletEditDialog
        modelId={42}
        onClose={vi.fn()}
        onSuccess={vi.fn()}
      />
    );
    const field = await screen.findByLabelText("modelProfile.apiKey");
    expect(field).toHaveAttribute("type", "password");
    expect(
      screen.queryByRole("button", { name: "Show" })
    ).not.toBeInTheDocument();
    fireEvent.change(field, { target: { value: "replacement-key" } });
    fireEvent.click(screen.getByRole("button", { name: "Show" }));
    expect(field).toHaveAttribute("type", "text");
    fireEvent.click(screen.getByRole("button", { name: "Hide" }));
    expect(field).toHaveAttribute("type", "password");
    fireEvent.click(screen.getByRole("button", { name: "Show" }));
    fireEvent.change(field, { target: { value: "" } });
    expect(
      screen.queryByRole("button", { name: /Show|Hide/ })
    ).not.toBeInTheDocument();
    expect(field).toHaveAttribute("type", "password");
    fireEvent.change(field, { target: { value: "another-key" } });
    expect(field).toHaveAttribute("type", "password");
    // jsdom does not complete Modal's CSS entrance animation. Assert the
    // credential control's own visibility, independently of modal opacity.
    expect(
      screen.getByRole("button", { name: "Show" }).parentElement
    ).toHaveStyle({
      display: "inline-flex",
    });
    if (hasKey) {
      fireEvent.change(field, { target: { value: "********" } });
      expect(
        screen.queryByRole("button", { name: /Show|Hide/ })
      ).not.toBeInTheDocument();
      expect(field).toHaveAttribute("type", "password");
    }
    expect(api.updateModelOutlet).not.toHaveBeenCalled();
  },
  30000
);

it("ECS-01 checks the edit draft, preserves masked credentials and carries the result through rename/save", async () => {
  api.validateModelOutlet.mockResolvedValue({
    ok: true,
  });
  setup(
    <ModelOutletEditDialog modelId={42} onClose={vi.fn()} onSuccess={vi.fn()} />
  );
  const check = await screen.findByRole("button", {
    name: "modelConfig.editDialog.checkConnectivity",
  });
  await waitFor(() => expect(check).toBeEnabled(), { timeout: 5000 });
  fireEvent.click(check);
  await screen.findByText("model.status.available");
  expect(api.validateModelOutlet).toHaveBeenCalledWith(
    expect.objectContaining({
      outlet_id: 42,
      patch: expect.objectContaining({ expected_revision: 7 }),
    }),
    expect.any(AbortSignal)
  );
  expect(api.validateModelOutlet.mock.calls[0][0].patch).not.toHaveProperty(
    "api_key"
  );
  fireEvent.change(screen.getByLabelText("modelProfile.displayName"), {
    target: { value: "renamed" },
  });
  await waitForEditSaveReady();
  fireEvent.click(screen.getByRole("button", { name: "common.save" }));
  await waitFor(() =>
    expect(api.updateModelOutlet).toHaveBeenCalledWith(
      42,
      expect.objectContaining({
        connect_status: "available",
        display_name: "renamed",
      })
    )
  );
  expect(api.validateModelOutlet).toHaveBeenCalledTimes(1);
});

it("ECS-03 discards the edit result when request parameters change", async () => {
  api.validateModelOutlet.mockResolvedValue({
    ok: true,
  });
  setup(
    <ModelOutletEditDialog modelId={42} onClose={vi.fn()} onSuccess={vi.fn()} />
  );
  const check = await screen.findByRole("button", {
    name: "modelConfig.editDialog.checkConnectivity",
  });
  await waitFor(() => expect(check).toBeEnabled(), { timeout: 5000 });
  fireEvent.click(check);
  await screen.findByText("model.status.available");
  const save = screen.getByRole("button", { name: "common.save" });
  const preview = api.previewModelOutletPatch.getMockImplementation()!;
  const pendingPreview = Promise.withResolvers<void>();
  api.previewModelOutletPatch.mockImplementationOnce(async (id, patch) => {
    await pendingPreview.promise;
    return preview(id, patch);
  });

  fireEvent.click(screen.getByRole("button", { name: "temperature=zero" }));
  expect(save).toBeDisabled();
  await waitFor(() =>
    expect(api.previewModelOutletPatch.mock.calls.at(-1)?.[1]).toMatchObject({
      parameter_values: { temperature: 0 },
    })
  );
  expect(save).toBeDisabled();
  expect(
    screen.queryByText("modelProfile.previewLoading")
  ).not.toBeInTheDocument();
  expect(screen.queryByText("model.status.available")).not.toBeInTheDocument();
  expect(api.validateModelOutlet).toHaveBeenCalledOnce();

  pendingPreview.resolve();
  await waitForEditSaveReady();
  fireEvent.click(save);
  await waitFor(() => expect(api.updateModelOutlet).toHaveBeenCalled());
  expect(api.updateModelOutlet.mock.calls[0][1].connect_status).toBeUndefined();
});

it("AEU-04 restores parameters through the saved-rule preview without changing catalog references or credentials", async () => {
  setup(
    <ModelOutletEditDialog modelId={42} onClose={vi.fn()} onSuccess={vi.fn()} />
  );
  const reset = await screen.findByRole("button", {
    name: "modelProfile.layout.reset",
  });
  await waitForEditSaveReady();
  fireEvent.click(reset);
  await waitFor(
    () =>
      expect(api.previewModelOutletPatch).toHaveBeenLastCalledWith(
        42,
        expect.objectContaining({
          reset_parameters: true,
          parameter_values: {},
          delete_parameters: [],
        }),
        expect.any(AbortSignal)
      ),
    { timeout: 5000 }
  );
  await waitForEditSaveReady();
  fireEvent.click(screen.getByRole("button", { name: "common.save" }));
  await waitFor(() => expect(api.updateModelOutlet).toHaveBeenCalled());
  const patch = api.updateModelOutlet.mock.calls[0][1];
  expect(patch).toMatchObject({
    expected_revision: 7,
    reset_parameters: true,
    parameter_values: {},
  });
  expect(patch).not.toHaveProperty("profile_selection");
  expect(patch).not.toHaveProperty("api_key");
});

it.each([false, true])(
  "invalidates a saved-header check when removing its placeholder, pending=%s",
  async (pending) => {
    const saved = await api.getModelOutlet();
    saved.http_header_names = ["x-auth"];
    api.getModelOutlet.mockResolvedValue(saved);
    let finish!: (value: { ok: boolean }) => void;
    api.validateModelOutlet.mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        })
    );
    setup(
      <ModelOutletEditDialog
        modelId={42}
        onClose={vi.fn()}
        onSuccess={vi.fn()}
      />
    );
    const check = await screen.findByRole("button", {
      name: "modelConfig.editDialog.checkConnectivity",
    });
    await waitFor(() => expect(check).toBeEnabled(), { timeout: 5000 });
    fireEvent.click(check);
    await waitFor(() => expect(api.validateModelOutlet).toHaveBeenCalledOnce());
    if (!pending) {
      finish({ ok: true });
      await screen.findByText("model.status.available");
    }
    fireEvent.click(screen.getByText("modelProfile.advanced"));
    await screen.findByLabelText("modelProfile.headerValue");
    fireEvent.click(screen.getByRole("button", { name: "common.delete" }));
    if (pending) finish({ ok: true });
    await waitFor(() =>
      expect(
        screen.queryByText("model.status.available")
      ).not.toBeInTheDocument()
    );
    await waitForEditSaveReady();
    fireEvent.click(screen.getByRole("button", { name: "common.save" }));
    await waitFor(() => expect(api.updateModelOutlet).toHaveBeenCalledOnce());
    expect(api.updateModelOutlet.mock.calls[0][1].http_headers).toEqual({});
    expect(
      api.updateModelOutlet.mock.calls[0][1].connect_status
    ).toBeUndefined();
  },
  20000
);

it("AC-RF1 invalidates a successful check when reselecting the same upgraded profile", async () => {
  const saved = await api.getModelOutlet();
  saved.profile.provenance = {
    atomic_refs: { model: { key: "vendor/exact-model", revision: "old" } },
  };
  api.getModelOutlet.mockResolvedValue(saved);
  api.listModelProfiles.mockResolvedValue({
    catalog_revision: "upgraded",
    items: [
      { key: "vendor/exact-model", name: "Exact Model", revision: "new" },
    ],
  });
  api.validateModelOutlet.mockResolvedValue({ ok: true });
  setup(
    <ModelOutletEditDialog modelId={42} onClose={vi.fn()} onSuccess={vi.fn()} />
  );
  const check = await screen.findByRole("button", {
    name: "modelConfig.editDialog.checkConnectivity",
  });
  await waitFor(() => expect(check).toBeEnabled(), { timeout: 5000 });
  fireEvent.click(check);
  await screen.findByText("model.status.available");
  expect(
    api.validateModelOutlet.mock.calls[0][0].patch.profile_selection
  ).toBeUndefined();
  fireEvent.mouseDown(screen.getByLabelText("modelProfile.modelProfile"));
  fireEvent.click(
    await screen.findByText("Exact Model", {
      selector: ".ant-select-item-option-content",
    })
  );
  await waitFor(() =>
    expect(screen.queryByText("model.status.available")).not.toBeInTheDocument()
  );
  await waitForEditSaveReady();
  fireEvent.click(screen.getByRole("button", { name: "common.save" }));
  await waitFor(() => expect(api.updateModelOutlet).toHaveBeenCalledOnce());
  expect(api.updateModelOutlet.mock.calls[0][1]).toMatchObject({
    profile_selection: {
      catalog_revision: "upgraded",
      model_profile: { key: "vendor/exact-model", revision: "new" },
    },
  });
  expect(api.updateModelOutlet.mock.calls[0][1].connect_status).toBeUndefined();
});

it.each([false, true])("switches model profiles from catalog defaults, custom=%s", async (custom) => {
  const original = { key: "zhipuai/glm-5.3", name: "GLM-5.3", revision: "current" };
  const next = { key: "zhipuai/glm-5.2", name: "GLM-5.2", revision: "next" };
  const saved = await api.getModelOutlet();
  saved.profile.provenance = { atomic_refs: { model: original } };
  saved.profile.parameter_values = custom ? { reasoning_effort: "high" } : {};
  saved.profile.context_configuration.output_reserve_tokens = null;
  api.getModelOutlet.mockResolvedValue(saved);
  api.listModelProfiles.mockResolvedValue({ catalog_revision: "catalog", items: [original, next] });
  api.previewModelProfile.mockResolvedValue({
    parameter_values: {},
    capabilities: saved.profile.capabilities,
  });
  setup(<ModelOutletEditDialog modelId={42} onClose={vi.fn()} onSuccess={vi.fn()} />);
  await screen.findByRole("button", { name: "common.save" });
  await waitForEditSaveReady();
  const switchProfile = async () => {
    fireEvent.mouseDown(screen.getByLabelText("modelProfile.modelProfile"));
    fireEvent.click(await screen.findByText(next.name, { selector: ".ant-select-item-option-content" }));
  };
  const nextPatch = () => api.previewModelOutletPatch.mock.calls.find(
    ([, patch]) => patch.profile_selection?.model_profile?.key === next.key
  )?.[1];
  await switchProfile();
  if (custom) {
    const title = await screen.findByText("modelProfile.switchProfileTitle");
    const confirm = title.closest<HTMLElement>(".ant-modal")!;
    fireEvent.click(within(confirm).getByRole("button", { name: "common.cancel" }));
    await waitFor(() => expect(confirm).not.toBeVisible());
    expect(nextPatch()).toBeUndefined();
    await switchProfile();
    fireEvent.click(await screen.findByRole("button", { name: "modelProfile.switchProfileConfirm" }));
  }
  await waitFor(() => expect(nextPatch()).toMatchObject({
    reset_parameters: true,
    parameter_values: {},
    context_limits: {},
    extra_api_parameters: [],
    connection: { base_url: "https://models.invalid/v1" },
  }));
  await waitFor(() => {
    const title = screen.queryByText("modelProfile.switchProfileTitle");
    if (title) expect(title).not.toBeVisible();
  });
});

it.each([100000, 250000])(
  "AC-ME1 edits the window to %s without submitting the hidden input limit",
  async (window) => {
    const saved = await api.getModelOutlet();
    saved.profile.capabilities.context.input_limit = 180000;
    api.getModelOutlet.mockResolvedValue(saved);
    const originalPreview =
      api.previewModelOutletPatch.getMockImplementation()!;
    api.previewModelOutletPatch.mockImplementation(async (id, patch) => {
      if (
        patch.context_limits?.input_limit >
        patch.context_limits?.combined_window
      )
        throw new Error("invalid context limits");
      return originalPreview(id, patch);
    });
    setup(
      <ModelOutletEditDialog
        modelId={42}
        onClose={vi.fn()}
        onSuccess={vi.fn()}
      />
    );
    await screen.findByRole("button", { name: "common.save" });
    await waitForEditSaveReady();
    fireEvent.change(
      screen.getByRole("spinbutton", { name: "modelProfile.combined_window" }),
      { target: { value: String(window) } }
    );
    await waitForEditSaveReady();
    await waitFor(() =>
      expect(api.previewModelOutletPatch).toHaveBeenLastCalledWith(
        42,
        expect.objectContaining({
          context_limits: expect.objectContaining({ combined_window: window }),
        }),
        expect.any(AbortSignal)
      )
    );
    const preview = api.previewModelOutletPatch.mock.calls.at(-1)![1];
    expect(preview.context_limits).not.toHaveProperty("input_limit");
    fireEvent.click(screen.getByRole("button", { name: "common.save" }));
    await waitFor(() => expect(api.updateModelOutlet).toHaveBeenCalledOnce());
    expect(api.updateModelOutlet.mock.calls[0][1].context_limits).toEqual(
      preview.context_limits
    );
    expect(saved.profile.capabilities.context.input_limit).toBe(180000);
  }
);
