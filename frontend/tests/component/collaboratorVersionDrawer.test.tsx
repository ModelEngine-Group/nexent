// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { AgentConfigurationDrawer } from "@/app/agents/[agentId]/components/AgentConfigurationDrawer";
import styles from "@/components/resource-picker/ResourcePickerDrawer.module.css";
import { render } from "./resourceDrawerTestUtils";

const fixtures = vi.hoisted(() => {
  const relations = [
    {
      agent_id: 2,
      version_no: 2,
      bound_version_no: 2,
      bound_version_name: "Original release with a long custom version name",
    },
    { agent_id: 3, version_no: 3, bound_version_no: 3 },
  ];
  return {
    internal: [
      {
        id: "2",
        name: "First child",
        current_version_no: 3,
        version_name:
          "Latest release with a different long custom version name",
      },
      { id: "3", name: "Second child", current_version_no: 2 },
      {
        id: "4",
        name: "Unselected child",
        current_version_no: 4,
        version_name: "Unselected release with a long version name",
      },
    ],
    relations,
    saveCollaborators: vi.fn(async () => undefined),
    invalidate: vi.fn(async () => undefined),
    updateExternalSubAgentIds: vi.fn(),
  };
});

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, options?: string | { version?: string }) => {
      if (typeof options === "string") return options;
      return options?.version ? `${key} ${options.version}` : key;
    },
  }),
}));
vi.mock("@/hooks/agent/usePublishedAgentList", () => ({
  usePublishedAgentList: () => ({
    availableAgents: fixtures.internal,
    invalidate: fixtures.invalidate,
  }),
}));
vi.mock("@/hooks/agent/useExternalAgents", () => ({
  useExternalAgents: () => ({
    availableAgents: [],
    invalidate: fixtures.invalidate,
  }),
}));
vi.mock("@/services/tagManagementService", () => ({
  tagManagementApi: {
    listLibraries: vi.fn(async () => []),
    listDefinitions: vi.fn(async () => []),
    getAgentAssignmentsBatch: vi.fn(async () => []),
  },
}));
vi.mock("@/stores/agentStore", () => {
  const agent = {
    sub_agent_id_list: [2, 3],
    sub_agent_relations: fixtures.relations,
  };
  const state = {
    agentId: 1,
    editedAgent: agent,
    savedAgent: agent,
    saveCollaborators: fixtures.saveCollaborators,
    updateExternalSubAgentIds: fixtures.updateExternalSubAgentIds,
  };
  return {
    useAgentStore: Object.assign(
      (select: (value: typeof state) => unknown) => select(state),
      { getState: () => state }
    ),
  };
});

const key = "agent.collaborative.version.";

beforeEach(() => {
  fixtures.internal[0].current_version_no = 3;
  fixtures.internal[1].current_version_no = 2;
});

it("stages a batch, supports undo on a selected card, and saves only the rest", async () => {
  const close = vi.fn();
  render(<AgentConfigurationDrawer open onClose={close} />);
  const first = await screen.findByRole("option", { name: "First child" });
  const second = screen.getByRole("option", { name: "Second child" });
  expect(
    within(second).getByRole("button", { name: `${key}switchTo v2` })
  ).toBeVisible();
  expect(within(second).getByText(`${key}published v2`)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: `${key}updateAll` }));
  fireEvent.click(within(first).getByRole("button", { name: `${key}undo` }));
  expect(first).toHaveAttribute("aria-selected", "true");
  expect(
    within(first).getByRole("button", {
      name: `${key}updateTo v3`,
    })
  ).toBeVisible();
  expect(within(second).getByText(`${key}pending v2`)).toBeVisible();
  expect(fixtures.saveCollaborators).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole("button", { name: "确认" }));
  await waitFor(() => expect(close).toHaveBeenCalledOnce());
  expect(fixtures.saveCollaborators).toHaveBeenCalledOnce();
  expect(fixtures.saveCollaborators.mock.calls[0]).toEqual([
    expect.arrayContaining([
      expect.objectContaining({ agent_id: 2, version_no: 2 }),
      expect.objectContaining({ agent_id: 3, version_no: 3 }),
    ]),
    expect.arrayContaining([
      expect.objectContaining({ agent_id: 2, version_no: 2 }),
      expect.objectContaining({ agent_id: 3, version_no: 2 }),
    ]),
  ]);
});

it("hides the update notice when all selected bindings match", async () => {
  fixtures.internal[0].current_version_no = 2;
  fixtures.internal[1].current_version_no = 3;
  render(<AgentConfigurationDrawer open onClose={vi.fn()} />);
  await screen.findByRole("option", { name: "First child" });
  expect(screen.queryByText(`${key}notice`)).toBeNull();
  expect(screen.queryByRole("button", { name: `${key}updateAll` })).toBeNull();
});

it("highlights selected cards and shows current and latest version numbers", async () => {
  render(<AgentConfigurationDrawer open onClose={vi.fn()} />);
  const card = await screen.findByRole("option", { name: "First child" });
  const candidate = screen.getByRole("option", { name: "Unselected child" });
  const action = `${key}updateTo v3`;
  expect(card).toHaveClass(styles.agentCardCompact);
  expect(card).toHaveAttribute("aria-selected", "true");
  expect(candidate).toHaveAttribute("aria-selected", "false");
  expect(
    within(card).getByText(`${key}bound v2`, { exact: true })
  ).toBeVisible();
  expect(within(card).getByText(`${key}latest v3`)).toBeVisible();
  const button = within(card).getByRole("button", { name: action });
  expect(button).toHaveClass("w-20");
  expect(within(candidate).getByText("agent.version: v4")).toBeVisible();
  expect(card).not.toHaveTextContent(/long custom version name/);
  expect(candidate).not.toHaveTextContent(/long version name/);
});
