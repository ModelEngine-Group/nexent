// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { MemoryRouter } from "react-router";
import { App, ConfigProvider } from "antd";
import zhCN from "antd/locale/zh_CN";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ObservabilityCenter } from "@/app/observability/components/ObservabilityCenter";
import { trajectoryService } from "@/services/trajectoryService";
import type { User } from "@/types/auth";
import { recordsPage } from "./trajectoryFixtures";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    isAuthzReady: true,
    user: { role: "SU" },
    canAccessRoute: (path: string) => path === "/observability",
  }),
}));
vi.mock("@/services/trajectoryService", () => ({
  trajectoryService: { records: vi.fn(), facets: vi.fn() },
}));

const api = vi.mocked(trajectoryService);
beforeEach(() => {
  vi.clearAllMocks();
  api.records.mockResolvedValue(recordsPage());
  api.facets.mockResolvedValue({ items: [], next_cursor: null });
});

function center() {
  const user = { id: "owner", tenantId: "tenant", role: "SU" } as User;
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <ConfigProvider locale={zhCN}>
        <App>
          <ObservabilityCenter user={user} />
        </App>
      </ConfigProvider>
    </QueryClientProvider>,
    { wrapper: MemoryRouter }
  );
}

describe("trajectory time filter", () => {
  it("toggles the default last execution order on every header click", async () => {
    const view = center();
    const header = () =>
      screen.getByRole("columnheader", { name: /trajectory.lastExecution/ });
    await waitFor(() => expect(api.records).toHaveBeenCalled());
    expect(header()).toHaveAttribute("aria-sort", "descending");
    for (const order of ["asc", "desc", "asc"]) {
      await waitFor(() =>
        expect(
          view.container.querySelector(".ant-spin-spinning")
        ).not.toBeInTheDocument()
      );
      await userEvent.click(header());
      await waitFor(() =>
        expect(api.records.mock.lastCall?.[0]).toMatchObject({
          sort_by: "started_at",
          sort_order: order,
          page: 1,
        })
      );
      expect(header()).toHaveAttribute(
        "aria-sort",
        order === "asc" ? "ascending" : "descending"
      );
    }
  });

  it("confirms a calendar range without changing table sorting", async () => {
    const view = center();
    await waitFor(() =>
      expect(
        view.container.querySelector(".ant-spin-spinning")
      ).not.toBeInTheDocument()
    );
    await userEvent.click(
      screen.getByRole("button", { name: "trajectory.filterTime" })
    );
    await userEvent.click(screen.getByPlaceholderText("开始日期"));
    expect(
      await screen.findByRole("button", { name: /确\s*定/ })
    ).toBeDisabled();
    const date = document.querySelector<HTMLElement>(
      ".ant-picker-cell-in-view[title]"
    )!;
    fireEvent.click(date.querySelector(".ant-picker-cell-inner")!);
    const confirm = screen.getByRole("button", { name: /确\s*定/ });
    await waitFor(() => expect(confirm).toBeEnabled());
    await userEvent.click(confirm);
    await userEvent.click(screen.getByPlaceholderText("结束日期"));
    const dates = document.querySelectorAll<HTMLElement>(
      ".ant-picker-cell-in-view[title]"
    );
    const startDate = date.getAttribute("title");
    const endDate = dates[3].getAttribute("title");
    await userEvent.click(dates[3]);
    await userEvent.click(screen.getByRole("button", { name: /确\s*定/ }));
    await waitFor(() =>
      expect(api.records).toHaveBeenLastCalledWith(
        expect.objectContaining({
          started_from: new Date(`${startDate}T00:00:00+08:00`).toISOString(),
          started_to: new Date(`${endDate}T00:00:00+08:00`).toISOString(),
          sort_order: "desc",
        }),
        expect.any(AbortSignal)
      )
    );
    expect(
      view.container.querySelector('th[aria-sort="descending"]')
    ).toHaveTextContent("trajectory.lastExecution");
    expect(
      api.records.mock.calls.every(([params]) => params.sort_order === "desc")
    ).toBe(true);
    await userEvent.click(
      within(document.querySelector<HTMLElement>(".ant-popover")!).getByRole(
        "button",
        {
          name: "trajectory.clear",
        }
      )
    );
    await waitFor(() =>
      expect(api.records.mock.lastCall?.[0].started_from).toBeUndefined()
    );
    expect(api.records.mock.lastCall?.[0].started_to).toBeUndefined();
    await userEvent.click(
      within(view.container).getByRole("columnheader", {
        name: "trajectory.cumulativeDuration",
      })
    );
    await userEvent.click(
      within(view.container).getByRole("columnheader", {
        name: /trajectory.lastExecution/,
      })
    );
    await waitFor(() =>
      expect(api.records.mock.lastCall?.[0]).toMatchObject({
        sort_by: "started_at",
        sort_order: "asc",
      })
    );
  });

  it.each(["开始日期", "结束日期"])(
    "confirms an open range using %s and isolates keyboard events",
    async (placeholder) => {
      const view = center();
      await waitFor(() =>
        expect(
          view.container.querySelector(".ant-spin-spinning")
        ).not.toBeInTheDocument()
      );
      await userEvent.click(
        screen.getByRole("button", { name: "trajectory.filterTime" })
      );
      const input = screen.getByPlaceholderText(placeholder);
      await userEvent.click(input);
      const date = document.querySelector<HTMLElement>(
        ".ant-picker-cell-in-view[title]"
      )!;
      await userEvent.click(date.querySelector(".ant-picker-cell-inner")!);
      await userEvent.click(screen.getByRole("button", { name: /确\s*定/ }));
      fireEvent.keyDown(input, { key: "Enter", keyCode: 13 });
      await userEvent.click(
        screen.getByRole("heading", { name: "trajectory.title" })
      );
      const field = placeholder === "开始日期" ? "started_from" : "started_to";
      const empty = placeholder === "开始日期" ? "started_to" : "started_from";
      await waitFor(() =>
        expect(api.records.mock.lastCall?.[0][field]).toEqual(
          expect.any(String)
        )
      );
      expect(api.records.mock.lastCall?.[0][empty]).toBeUndefined();
      expect(
        api.records.mock.calls.every(([params]) => params.sort_order === "desc")
      ).toBe(true);
    }
  );
});

describe("reply filters", () => {
  const startLabel = "evolution.replyFrom";
  const endLabel = "evolution.replyTo";
  const enter = async (field: HTMLElement, text: string) => {
    await userEvent.click(field);
    fireEvent.change(field, { target: { value: text } });
    fireEvent.keyDown(field, { key: "Enter", keyCode: 13 });
  };
  const openFilters = () =>
    userEvent.click(
      screen.getByRole("button", { name: "trajectory.moreFilters" })
    );
  const clear = async (field: HTMLElement) => {
    const label =
      field === screen.getByLabelText(startLabel) ? startLabel : endLabel;
    const chip = screen.getByText((text) => text.startsWith(label + ": "));
    await userEvent.click(
      chip.querySelector<HTMLElement>(".ant-tag-close-icon")!
    );
  };
  const latest = () => api.records.mock.lastCall?.[0];

  it("applies a single reply date from the calendar confirmation button", async () => {
    center();
    await openFilters();
    await userEvent.click(screen.getByLabelText(startLabel));
    const date = document.querySelector<HTMLElement>(
      ".ant-picker-cell-in-view[title]"
    )!;
    await userEvent.click(date.querySelector(".ant-picker-cell-inner")!);
    await userEvent.click(screen.getByRole("button", { name: /确\s*定/ }));
    await waitFor(() =>
      expect(latest()?.reply_started_from).toBe(
        new Date(date.title + "T00:00:00").toISOString()
      )
    );
    expect(latest()?.reply_started_to).toBeUndefined();
  });

  it.each(["from", "to"] as const)(
    "uses an independent %s bound and clears either without losing the other",
    async (side) => {
      const { container } = center();
      await openFilters();
      const panel = within(
        container.querySelector<HTMLElement>(".trajectory-filters")!
      );
      for (const label of ["executionVersion", "opinion", "comment"]) {
        expect(
          panel.getByRole("combobox", { name: "evolution." + label })
        ).toBeVisible();
      }
      const start = panel.getByLabelText(startLabel);
      const end = panel.getByLabelText(endLabel);
      expect(start.closest(".ant-picker")).toBe(end.closest(".ant-picker"));
      const first = side === "from" ? start : end;
      const second = side === "from" ? end : start;
      const firstKey =
        side === "from" ? "reply_started_from" : "reply_started_to";
      const secondKey =
        side === "from" ? "reply_started_to" : "reply_started_from";
      const from = "2026-11-10 08:22:00";
      const to = "2026-11-10 09:54:00";
      const iso = (date: string) =>
        new Date(date.replace(" ", "T")).toISOString();
      await enter(first, side === "from" ? from : to);
      await waitFor(() =>
        expect(latest()?.[firstKey]).toBe(iso(side === "from" ? from : to))
      );
      expect(latest()?.[secondKey]).toBeUndefined();
      expect(second).toHaveValue("");
      await enter(second, side === "from" ? to : from);
      await waitFor(() =>
        expect(latest()).toMatchObject({
          reply_started_from: iso(from),
          reply_started_to: iso(to),
          page: 1,
        })
      );
      await clear(first);
      await waitFor(() => expect(latest()?.[firstKey]).toBeUndefined());
      expect(latest()?.[secondKey]).toBe(iso(side === "from" ? to : from));
      expect(latest()?.started_from).toBeUndefined();
      expect(latest()?.started_to).toBeUndefined();
      await userEvent.click(
        panel.getByRole("button", { name: "trajectory.clear" })
      );
      await waitFor(() => expect(latest()?.[secondKey]).toBeUndefined());
      expect(first).toHaveValue("");
      expect(second).toHaveValue("");
    }
  );

  it("keeps the previous query when either same-day time crosses the other and allows equality", async () => {
    center();
    await openFilters();
    const start = screen.getByLabelText(startLabel);
    const end = screen.getByLabelText(endLabel);
    const time = "2026-11-10 09:10:00";
    const iso = new Date("2026-11-10T09:10:00").toISOString();
    await enter(start, time);
    await enter(end, time);
    await waitFor(() =>
      expect(latest()).toMatchObject({
        reply_started_from: iso,
        reply_started_to: iso,
      })
    );
    const sent = api.records.mock.calls.length;
    await enter(start, "2026-11-10 09:10:01");
    expect(
      await screen.findByText("evolution.invalidReplyRange")
    ).toBeVisible();
    await enter(screen.getByLabelText(endLabel), "2026-11-10 09:09:59");
    await waitFor(() => {
      expect(screen.getByLabelText(startLabel)).toHaveValue(time);
      expect(screen.getByLabelText(endLabel)).toHaveValue(time);
    });
    expect(api.records).toHaveBeenCalledTimes(sent);
  });
});
