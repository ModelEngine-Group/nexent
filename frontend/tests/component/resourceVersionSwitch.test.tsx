// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import {
  ResourceDifference,
  ResourceVersions,
} from "@/components/evolution/ResourceVersions";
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
  expect(screen.getByText("top_k · 5")).toBeTruthy();
  expect(screen.queryByText("same summary")).toBeNull();
});

it("loads only on request, separates draft from live and filters by resource kind", async () => {
  vi.mocked(resourceRequest).mockResolvedValue({
    items: [
      { kind: "tool", name: "archived-search", binding_id: 1, versions: [] },
      {
        kind: "skill",
        name: "shipping",
        binding_id: 2,
        draft_id: 4,
        live_id: 6,
        versions: [
          { id: 4, number: 2, created: "2026-01-01" },
          { id: 6, number: 3, created: "2026-03-01" },
        ],
      },
    ],
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ResourceVersions agent={45} kind="skill" />
    </QueryClientProvider>
  );
  expect(resourceRequest).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "skill" }));
  expect(await screen.findByText("shipping")).toBeTruthy();
  expect(screen.queryByText("archived-search")).toBeNull();
  expect(screen.getByText("live v3")).toBeTruthy();
  expect(screen.getByText("draft v2")).toBeTruthy();
  expect(resourceRequest).toHaveBeenCalledWith(45);
  expect(resourceRequest).toHaveBeenCalledTimes(1);
});

it("shows one current version and keeps management actions collapsed", async () => {
  vi.mocked(resourceRequest)
    .mockResolvedValueOnce({
      items: [
        {
          kind: "tool",
          name: "archive",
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
      before: {},
      after: {},
      overrides: {},
      token: "same",
    });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ResourceVersions agent={49} kind="tool" />
    </QueryClientProvider>
  );
  fireEvent.click(screen.getByRole("button", { name: "tool" }));
  expect(await screen.findByText("current v9")).toBeTruthy();
  expect(screen.queryByText(/^(draft|live) v9$/)).toBeNull();
  fireEvent.mouseDown(screen.getByRole("combobox"));
  fireEvent.click(await screen.findByText(/v9 · own/));
  const manage = await screen.findByText("manage");
  expect(manage.closest("details")?.open).toBe(false);
  expect(screen.queryByText("apply")).toBeNull();
  fireEvent.click(manage);
  expect(screen.getByRole("button", { name: "share" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "disable" })).toBeTruthy();
});
