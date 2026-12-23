// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import {
  BindingVersions,
  ResourceDifference,
  ResourceVersions,
} from "@/components/evolution/ResourceVersions";
import { ResourceComparison } from "../../app/[locale]/agents/versions/ResourceComparison";
import type { ToolInstance } from "@/services/agentVersionService";
import { resourceRequest } from "@/services/resourceVersionService";

vi.mock("@/services/resourceVersionService", () => ({
  resourceRequest: vi.fn(),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

it("compares changed fields without repeating unchanged content", () => {
  render(
    <ResourceDifference
      preview={{
        before: {
          body: "fixed shipping",
          description: "same summary",
          presets: { top_k: 5 },
        },
        after: {
          body: "free shipping",
          description: "same summary",
          presets: { top_k: 3 },
        },
        overrides: { top_k: 5 },
        token: "preview",
        issue: null,
      }}
    />
  );
  expect(screen.getByText("fixed shipping")).toBeTruthy();
  expect(screen.getByText("free shipping")).toBeTruthy();
  expect(screen.queryByText(/top_k/)).toBeNull();
  expect(screen.queryByText("same summary")).toBeNull();
});

it("loads only on request, separates draft from live and filters by resource kind", async () => {
  vi.mocked(resourceRequest)
    .mockResolvedValueOnce({
      items: [
        { kind: "tool", name: "archived-search", binding_id: 1, versions: [] },
        {
          kind: "skill",
          name: "shipping",
          resource_id: 1,
          binding_id: 2,
          draft_id: 4,
          live_id: 6,
          versions: [
            { id: 4, number: 2, created: "2026-01-01" },
            { id: 6, number: 3, created: "2026-03-01" },
          ],
        },
      ],
    })
    .mockResolvedValueOnce({ before: {}, after: {}, token: "draft" });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ResourceVersions
        agent={45}
        resourceId={1}
        name="shipping"
        kind="skill"
      />
    </QueryClientProvider>
  );
  expect(resourceRequest).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "skill · shipping" }));
  expect(await screen.findByText("live v3")).toBeTruthy();
  expect(screen.queryByText("archived-search")).toBeNull();

  expect(screen.getByText("draft v2")).toBeTruthy();
  expect(resourceRequest).toHaveBeenCalledWith(45);
  expect(resourceRequest).toHaveBeenCalledTimes(2);
});

it("keeps model instructions collapsed in tool settings without hiding them from inspection", async () => {
  vi.mocked(resourceRequest)
    .mockResolvedValueOnce({
      items: [
        {
          kind: "tool",
          name: "archive",
          resource_id: 6,
          binding_id: 3,
          draft_id: 7,
          live_id: 7,
          versions: [
            {
              id: 7,
              number: 9,
              own: true,
              managed: true,
              created: "2026-12-22",
            },
          ],
        },
      ],
    })
    .mockResolvedValueOnce({
      before: {
        description: "bound description",
        parameters: { query: "raw query description" },
        presets: { top_k: 3 },
      },
      after: {},
      overrides: {},
      token: "same",
    });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <BindingVersions
        inToolSettings
        agent={49}
        resourceId={6}
        name="archive"
        kind="tool"
      />
    </QueryClientProvider>
  );

  expect(await screen.findByText("current v9")).toBeTruthy();
  expect(screen.queryByText(/^(draft|live) v9$/)).toBeNull();
  const instructions = await screen.findByText("modelInstructions");
  expect(screen.getByText("bound description")).not.toBeVisible();
  expect(screen.getByText(/raw query description/)).not.toBeVisible();
  fireEvent.click(instructions);
  expect(screen.getByText("bound description")).toBeVisible();
  expect(screen.getByText(/raw query description/)).toBeVisible();
  expect(screen.queryByRole("combobox")).toBeNull();
  expect(
    screen.queryByText(/^(apply|manage|share|disable|private|presets)$/)
  ).toBeNull();
  expect(screen.queryByText(/top_k/)).toBeNull();
});

it.each(["skill", "tool"] as const)(
  "opens only the bound %s even for duplicate names, previews the draft then compares a chosen version",
  async (kind) => {
    const binding = {
      kind,
      name: "shared-name",
      binding_id: 17,
      resource_id: 20,
      draft_id: 7,
      live_id: 7,
      revision: "current",
      versions: [
        { id: 7, number: 3, created: "2026-12-22" },
        { id: 9, number: 2, parent: 1, created: "2026-12-21" },
      ],
    };
    vi.mocked(resourceRequest)
      .mockReset()
      .mockResolvedValueOnce({
        items: [
          binding,
          { ...binding, resource_id: 21, binding_id: 18 },
          {
            ...binding,
            kind: kind === "skill" ? "tool" : "skill",
            binding_id: 19,
          },
        ],
      })
      .mockResolvedValueOnce({
        before: { description: "draft rule" },
        after: { description: "draft rule" },
        overrides: {},
        token: "same",
      })
      .mockResolvedValueOnce({
        before: { description: "draft rule" },
        after: { description: "earlier rule" },
        overrides: {},
        token: "swap",
      });
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ResourceVersions
          agent={49}
          kind={kind}
          resourceId={20}
          name="shared-name"
        />
      </QueryClientProvider>
    );
    expect(resourceRequest).not.toHaveBeenCalled();
    fireEvent.click(
      screen.getByRole("button", { name: kind + " · shared-name" })
    );
    expect(await screen.findByText("draft rule")).toBeVisible();
    expect(screen.getAllByRole("combobox")).toHaveLength(1);
    expect(screen.getByText("v3")).toBeVisible();
    expect(screen.queryByText("apply")).toBeNull();
    fireEvent.mouseDown(screen.getByRole("combobox"));
    fireEvent.click(await screen.findByText("v2"));
    expect(await screen.findByText("earlier rule")).toBeVisible();
    expect(screen.getByText("draft rule")).toBeVisible();
    expect(resourceRequest).toHaveBeenLastCalledWith(49, {
      action: "preview",
      binding,
      version: binding.versions[1],
    });
    expect(screen.getByRole("button", { name: "apply" })).toBeEnabled();
    expect(resourceRequest).toHaveBeenCalledTimes(3);
    vi.mocked(resourceRequest)
      .mockResolvedValueOnce({ saved: true })
      .mockResolvedValueOnce({
        items: [{ ...binding, draft_id: 9, revision: "updated" }],
      })
      .mockResolvedValueOnce({
        before: { description: "earlier rule" },
        token: "updated",
      });
    fireEvent.click(screen.getByRole("button", { name: "apply" }));
    fireEvent.click(await screen.findByRole("button", { name: "OK" }));
    expect(await screen.findByText("draft v2")).toBeVisible();
    expect(screen.getByText("live v3")).toBeVisible();
    expect(resourceRequest).toHaveBeenCalledWith(49, {
      action: "apply",
      binding,
      version: binding.versions[1],
      token: "swap",
    });
  }
);

it("compares pinned versions even when resource counts and presets are unchanged", () => {
  const tool: ToolInstance = {
    agent_id: 46,
    tenant_id: "tenant",
    user_id: "user",
    enabled: true,
    version_no: 1,
    delete_flag: "N",
    tool_instance_id: 7,
    tool_id: 6,
    name: "archive",
    resource_version_no: 9,
    description_override: "live search",
    visible_params: { top_k: 3 },
    params: { secret: "never-display" },
  };
  const { container } = render(
    <ResourceComparison
      leftLabel="A"
      rightLabel="B"
      rollback
      left={{
        skills: [{ skill_id: 1, resource_version_no: 3, content: "free" }],
        tools: [tool],
      }}
      right={{
        skills: [{ skill_id: 1, resource_version_no: 1, content: "fixed" }],
        tools: [
          {
            ...tool,
            resource_version_no: 6,
            description_override: "legacy search",
          },
        ],
      }}
    />
  );
  expect(container.querySelectorAll("summary")).toHaveLength(2);
  for (const version of ["v3", "v1", "v9", "v6"])
    expect(screen.getByText(version)).toBeTruthy();
  for (const summary of container.querySelectorAll("summary"))
    fireEvent.click(summary);
  expect(screen.getByText("legacy search")).toBeVisible();
  expect(screen.getByText("free")).toBeVisible();
  expect(screen.getAllByText("top_k = 3")).toHaveLength(2);
  expect(container.textContent).not.toContain("never-display");
});
