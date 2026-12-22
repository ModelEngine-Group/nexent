// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import GuardrailConfigContent from "../../app/[locale]/agents/[agentId]/components/advanced/GuardrailConfigContent";

const store = vi.hoisted(() => ({
  editedAgent: { verification_config: null },
  updateAgentConfig: vi.fn(),
}));
vi.mock("@/stores/agentStore", () => ({
  useAgentStore: Object.assign(
    (selector: (state: typeof store) => unknown) => selector(store),
    { getState: () => store }
  ),
}));
vi.mock("@/components/providers/deploymentProvider", () => ({
  useDeployment: () => ({ agentCore: "jiuwen" }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

it("does not write disabled guardrails while opening a legacy draft", () => {
  render(<GuardrailConfigContent />);
  expect(store.updateAgentConfig).not.toHaveBeenCalled();
});

it("emits local edits only, ignoring the initial snapshot", () => {
  const onDraftChange = vi.fn();
  render(
    <GuardrailConfigContent
      config={{ enabled: true, rules: [], default_action: "pass" }}
      onDraftChange={onDraftChange}
    />
  );
  expect(onDraftChange).not.toHaveBeenCalled();
  fireEvent.click(screen.getAllByText("agent.guardrail.addRule")[0]);
  expect(onDraftChange).toHaveBeenCalledTimes(1);
});
