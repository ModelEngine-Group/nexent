// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import SkillHistory from "@/components/skill/SkillHistory";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/services/resourceVersionService", () => ({
  skillHistory: async (_id: number, version?: number) =>
    version
      ? {
          content: version === 2 ? "new body" : "old body",
          description: "test",
          files: [],
        }
      : [
          { id: 2, number: 2, origin: "evolved", files: {} },
          { id: 1, number: 1, origin: "manual", files: {} },
        ],
}));

it("compares manual and evolved releases without modifying the editor on preview", async () => {
  const edit = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SkillHistory id={1} onEdit={edit} />
    </QueryClientProvider>
  );
  fireEvent.click(await screen.findByText("history"));
  expect(await screen.findByText("new body")).toBeTruthy();
  expect(screen.getByText("old body")).toBeTruthy();
  expect(screen.getByText("v2 · evolved")).toBeTruthy();
  expect(screen.queryByText(/catalog/)).toBeNull();
  expect(edit).not.toHaveBeenCalled();
});
