// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import GuardrailConfigContent, {
  GuardrailConfigActions,
} from "@/app/agents/[agentId]/components/advanced/GuardrailConfigContent";
import en from "@/public/locales/en/common.json";
import zh from "@/public/locales/zh/common.json";

const state = vi.hoisted(() => ({
  core: "jiuwen",
  enabled: false,
  readOnly: false,
  locale: "zh",
  update: vi.fn(),
}));
vi.mock("@/components/providers/deploymentProvider", () => ({
  useDeployment: () => ({ agentCore: state.core }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => {
      const messages: Record<string, unknown> = state.locale === "zh" ? zh : en;
      return messages[key] ?? key;
    },
  }),
}));
vi.mock("@/stores/agentStore", () => {
  const store = () => ({
    isReadOnly: state.readOnly,
    editedAgent: {
      verification_config: {
        enabled: false,
        guardrail_config: { enabled: state.enabled, rules: [] },
      },
    },
    updateAgentConfig: state.update,
  });
  return {
    useAgentStore: Object.assign(
      (selector: (value: ReturnType<typeof store>) => unknown) =>
        selector(store()),
      { getState: store }
    ),
  };
});

beforeEach(() => {
  state.core = "jiuwen";
  state.enabled = false;
  state.readOnly = false;
  state.locale = "zh";
  state.update.mockClear();
});

it.each(["zh", "en"])(
  "shows the Jiuwen reason in the panel and tooltip (%s)",
  async (locale) => {
    state.locale = locale;
    const messages = locale === "zh" ? zh : en;
    render(
      <>
        <GuardrailConfigActions />
        <GuardrailConfigContent />
      </>
    );
    const reason = messages["agent.guardrail.coreUnsupported"];
    expect(screen.getByText(reason)).toBeVisible();
    expect(
      screen.queryByText(messages["agent.guardrail.disabledHint"])
    ).not.toBeInTheDocument();
    const toggle = screen.getByRole("switch");
    expect(toggle).toBeDisabled();
    fireEvent.click(toggle);
    expect(state.update).not.toHaveBeenCalled();
    fireEvent.mouseEnter(toggle.parentElement!);
    expect(await screen.findByRole("tooltip")).toHaveTextContent(reason);
  }
);

it("explains the disabled switch when its wrapper receives keyboard focus", async () => {
  render(<GuardrailConfigActions />);
  const wrapper = screen.getByRole("switch").parentElement!;
  expect(wrapper).toHaveAttribute("tabindex", "0");
  fireEvent.focus(wrapper);
  expect(await screen.findByRole("tooltip")).toHaveTextContent(
    zh["agent.guardrail.coreUnsupported"]
  );
});

it("keeps smolagents guardrails editable and shows the normal hint", () => {
  state.core = "smolagents";
  render(
    <>
      <GuardrailConfigActions />
      <GuardrailConfigContent />
    </>
  );
  expect(screen.getByText(zh["agent.guardrail.disabledHint"])).toBeVisible();
  expect(
    screen.queryByText(zh["agent.guardrail.coreUnsupported"])
  ).not.toBeInTheDocument();
  expect(screen.getByRole("switch")).toBeEnabled();
  fireEvent.click(screen.getByRole("switch"));
  expect(state.update).toHaveBeenCalledWith(
    expect.objectContaining({
      verification_config: expect.objectContaining({
        guardrail_config: { enabled: true, rules: [] },
      }),
    })
  );
});

it("still allows disabling an existing Jiuwen guardrail configuration", () => {
  state.enabled = true;
  render(<GuardrailConfigActions />);
  expect(screen.getByRole("switch")).toBeEnabled();
  fireEvent.click(screen.getByRole("switch"));
  expect(state.update).toHaveBeenCalledWith(
    expect.objectContaining({
      verification_config: expect.objectContaining({
        guardrail_config: { enabled: false, rules: [] },
      }),
    })
  );
});

it.each(["jiuwen", "smolagents"])(
  "keeps read-only access locked (%s)",
  (core) => {
    state.core = core;
    state.readOnly = true;
    state.enabled = true;
    render(<GuardrailConfigActions />);
    expect(screen.getByRole("switch")).toBeDisabled();
    fireEvent.click(screen.getByRole("switch"));
    expect(state.update).not.toHaveBeenCalled();
  }
);
