// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { InstalledResourceBindingCard } from "@/app/newchat/ui/installed-resource-binding-card";

import { initializeItems, reducer } from "@/app/newchat/ui/nl2agent-binding-state";
import { validateNl2AgentResourceConfig } from "@/app/newchat/ui/nl2agent-resource-config";
import type { Skill, SkillParam } from "@/types/agentConfig";

const mocks = vi.hoisted(() => ({
  waitForIdle: vi.fn(async () => false),
  searchToolConfig: vi.fn(),
  updateToolConfig: vi.fn(),
}));
vi.mock("@assistant-ui/react", () => ({
  useAui: () => ({}),
  useAuiState: () => false,
}));
vi.mock("@tanstack/react-query", () => ({ useQueryClient: () => ({}) }));
vi.mock("@/app/newchat/ui/use-nl2agent-knowledge-recommendations", () => ({
  useNl2AgentKnowledgeRecommendations: () => ({ data: undefined, isFetching: false, isError: false, refetch: vi.fn() }),
}));
vi.mock("@/contexts/nl2AgentFlow", () => ({
  useNl2AgentFlow: () => ({
    registerCard: vi.fn(),
    isCardInteractive: () => true,
  }),
}));
vi.mock("@/stores/agentStore", () => ({
  useAgentStore: (selector: (state: object) => unknown) =>
    selector({ waitForIdle: mocks.waitForIdle }),
}));
vi.mock("@/hooks/agent/useToolList", () => ({
  useToolList: () => ({
    availableTools: [{ id: "1", name: "Custom tool", initParams: [] }],
  }),
}));
vi.mock("@/services/agentConfigService", () => ({
  searchToolConfig: mocks.searchToolConfig,
  updateToolConfig: mocks.updateToolConfig,
}));
vi.mock("@/app/newchat/ui/nl2agent-binding-item", () => ({
  Nl2AgentBindingItem: () => null,
}));
vi.mock("@/app/agents/components/capability/tool/ToolConfigModal", () => ({
  default: () => <div role="dialog" />,
}));
vi.mock("@/app/agents/components/capability/skill/SkillConfigModal", () => ({
  default: () => <div role="dialog" />,
}));

it("stops bind-triggered configuration when pending Agent changes cannot be saved", async () => {
  render(
    <InstalledResourceBindingCard
      payload={{
        subtype: "installed_resource_binding",
        agent_id: 42,
        protocol_version: 2,
        card_id: "binding",
        state_version: 1,
        resources: [
          {
            candidate: {
              candidate_ref: "tool:1",
              resource_type: "tool",
              source: "LOCAL_TOOL",
              name: "Custom tool",
              description: "",
              requirement_ids: [],
              score: 1,
            },
            recommendation: "recommended",
            is_bound: false,
            config: [],
            has_config: true,
            form_kind: "TOOL_CONFIG",
          },
        ],
      }}
    />
  );
  fireEvent.click(screen.getByRole("button", { name: /Bind selected/ }));
  await screen.findByText(
    "Save the pending Agent changes before binding resources."
  );
  expect(mocks.waitForIdle).toHaveBeenCalledOnce();
  expect(mocks.searchToolConfig).not.toHaveBeenCalled();
  expect(mocks.updateToolConfig).not.toHaveBeenCalled();
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Bind selected/ })).toBeEnabled();
});

it.each([["send_email"], ["get_email", "send_email"]] as const)(
  "keeps a receive-only binding editable when delivery is requested (%s)",
  (...operations) => {
    const initial = initializeItems([{
      candidate: {
        candidate_ref: "skill:2", resource_type: "skill", source: "INSTALLED_SKILL",
        name: "email-utils", description: "", requirement_ids: ["mail"], score: 1,
        email_operations: [...operations],
      },
      recommendation: "recommended", is_bound: false, readiness: "not_ready",
      has_config: true, config: [], form_kind: "SKILL_CONFIG",
    }]);
    const params: SkillParam[] = [
      { name: "email_receive_enabled", type: "boolean", required: false, value: true },
      { name: "email_receive__password", type: "string", required: true, configured: true, depends_on: "email_receive_enabled" },
      { name: "email_send_enabled", type: "boolean", required: false, value: false },
      { name: "email_send__password", type: "string", required: true, depends_on: "email_send_enabled" },
    ];
    const skill: Skill = {
      skill_id: 2, source: "official", name: "email-utils", description: "",
      config_schemas: params, config_source: "tool",
    };
    const pending = reducer(initial, { type: "sync_bound_skills", skills: [skill] });
    expect(pending[0]).toMatchObject({
      bindingStatus: "idle", selected: true, resource: { is_bound: false, readiness: "not_ready" },
    });
    expect(validateNl2AgentResourceConfig(pending[0].draftParams, operations)[0].field).toBe("email_send_enabled");
    const enabled = { ...skill, config_values: { email_send_enabled: true } };
    const incomplete = reducer(pending, { type: "sync_bound_skills", skills: [enabled] });
    expect(incomplete[0].fieldErrors[0].field).toBe("email_send__password");
    const complete = { ...enabled, config_schemas: params.map((p) => (
      p.name === "email_send__password" ? { ...p, configured: true } : p
    )) };
    expect(reducer(incomplete, { type: "sync_bound_skills", skills: [complete] })[0]).toMatchObject({
      bindingStatus: "bound", resource: { is_bound: true, readiness: "ready" },
    });
  }
);
