// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { ConfigProvider, Drawer, Modal } from "antd";
import { useState } from "react";
import { expect, test, vi } from "vitest";
import ResourceRepositoryPage from "@/app/resource-space/page";

const navigation = vi.hoisted(() => ({ search: "tab=agent", push: vi.fn() }));

vi.mock("next/navigation", () => ({
  useParams: () => ({ locale: "en" }),
  usePathname: () => "/en/resource-space",
  useRouter: () => ({ push: navigation.push }),
  useSearchParams: () => new URLSearchParams(navigation.search),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "en" } }),
}));
vi.mock("@tanstack/react-query", () => {
  const client = { removeQueries: vi.fn() };
  return { useQueryClient: () => client };
});
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    isAuthzReady: true,
    canAccessRoute: () => true,
  }),
}));
vi.mock("@/app/resource-space/skill-space", () => ({
  SkillSpace: () => null,
}));
vi.mock("@/app/resource-space/my-skill", () => ({ MySkill: () => null }));
vi.mock("@/app/resource-space/mcp-space", () => ({
  McpSpace: () => null,
  useMcpSpaceController: () => ({ mineProps: {}, repositoryProps: {} }),
}));
vi.mock("@/app/resource-space/my-mcp", () => ({ MyMcp: () => null }));
vi.mock("@/app/resource-space/components/ResourceReviewCenter", () => ({
  default: () => null,
}));
vi.mock("@/app/resource-space/agent-space", () => ({
  AgentSpace: function OverlayFixture() {
    const [drawerOpen, setDrawerOpen] = useState(true);
    const [modalOpen, setModalOpen] = useState(false);
    return (
      <>
        <button onClick={() => setModalOpen(true)}>Open dialog</button>
        <Drawer
          title="Repository drawer"
          open={drawerOpen}
          onClose={() => setDrawerOpen(false)}
        >
          <button>Inside drawer</button>
        </Drawer>
        <Modal
          title="Repository dialog"
          open={modalOpen}
          onCancel={() => setModalOpen(false)}
        >
          <button>Inside dialog</button>
        </Modal>
      </>
    );
  },
}));

test("repository overlays close from the backdrop under the app defaults", async () => {
  render(
    <ConfigProvider
      drawer={{ mask: { closable: false } }}
      modal={{ mask: { closable: false } }}
    >
      <ResourceRepositoryPage />
    </ConfigProvider>
  );
  const insideDrawer = await screen.findByRole("button", {
    name: "Inside drawer",
  });
  fireEvent.click(insideDrawer);
  expect(insideDrawer).toBeVisible();
  fireEvent.click(document.querySelector(".ant-drawer-mask")!);
  expect(
    screen.queryByRole("dialog", { name: "Repository drawer" })
  ).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "Open dialog" }));
  const insideDialog = await screen.findByRole("button", {
    name: "Inside dialog",
  });
  await waitFor(() => expect(insideDialog).toBeVisible());
  fireEvent.click(insideDialog);
  expect(insideDialog).toBeVisible();
  const backdrop = document.querySelector(".ant-modal-wrap")!;
  fireEvent.mouseDown(backdrop);
  fireEvent.click(backdrop);
  expect(
    screen.queryByRole("dialog", { name: "Repository dialog" })
  ).toBeNull();
});

test.each(["mcp", "skill"])(
  "places %s view tabs below the main resource tabs",
  async (tab) => {
    navigation.search = `tab=${tab}&view=repository`;
    navigation.push.mockClear();
    try {
      render(<ResourceRepositoryPage />);
      const [resources, views] = await screen.findAllByRole("tablist");
      expect(
        within(resources).getByRole("tab", {
          name: `resourceCenter.tab.${tab}`,
        })
      ).toHaveAttribute("aria-selected", "true");
      expect(
        within(views).getByRole("tab", { name: "resourceCenter.all" })
      ).toHaveAttribute("aria-selected", "true");
      fireEvent.click(
        within(views).getByRole("tab", { name: "resourceCenter.mine" })
      );
      expect(navigation.push).toHaveBeenCalledWith(
        expect.stringContaining(`tab=${tab}&view=mine`)
      );
    } finally {
      navigation.search = "tab=agent";
    }
  }
);

test.each([
  ["agent", "ownership", "created", "repository.mine.filter.created"],
  ["mcp", "deployment", "container", "mcpTools.deploymentType.container"],
  ["skill", "ownership", "others", "repository.mine.filter.others"],
])(
  "sets the %s quick filter and resets the page without dropping the deployment prefix",
  async (tab, key, value, label) => {
    navigation.search = `tab=${tab}&page=3&search=test`;
    const initialUrl = window.location.href;
    window.history.replaceState(
      null,
      "",
      `/team/web/en/resource-space?${navigation.search}#results`
    );
    try {
      render(<ResourceRepositoryPage />);
      const filter = await screen.findByRole("tab", { name: label });
      expect(
        screen.getByRole("tab", {
          name: "repository.mine.filter.all",
        })
      ).toHaveAttribute("aria-selected", "true");
      fireEvent.click(filter);
      await waitFor(() => {
        const url = new URL(window.location.href);
        expect(url.pathname).toBe("/team/web/en/resource-space");
        expect(url.hash).toBe("#results");
        const params = url.searchParams;
        expect(params.get(key)).toBe(value);
        expect(params.get("page")).toBeNull();
        expect(params.get("search")).toBe("test");
      });
    } finally {
      navigation.search = "tab=agent";
      window.history.replaceState(null, "", initialUrl);
    }
  }
);
