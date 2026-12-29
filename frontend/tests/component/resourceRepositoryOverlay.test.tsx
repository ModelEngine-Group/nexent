// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { App, ConfigProvider, Drawer, Modal } from "antd";
import { useState } from "react";
import { createBrowserRouter, RouterProvider } from "react-router";
import { expect, test, vi } from "vitest";
import ResourceRepositoryPage from "@/app/resource-space/page";
import { useRepositoryPresentation } from "@/hooks/useRepositoryPresentation";

const { useResourceReviews } = vi.hoisted(() => ({
  useResourceReviews: vi.fn(() => ({
    list: {},
    detail: {},
    decision: {},
    withdrawal: {},
    takeDown: {},
  })),
}));

vi.mock("@/base-path.mjs", () => ({ BASE_PATH: "/team/web" }));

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
    hasPermission: () => true,
  }),
}));
vi.mock("@/app/resource-space/skill-space", () => ({
  SkillSpace: () => null,
}));
vi.mock("@/app/resource-space/my-skill", () => ({ MySkill: () => null }));
vi.mock("@/app/resource-space/mcp-space", () => ({
  McpSpace: () => {
    const presentation = useRepositoryPresentation();
    return (
      <>
        <div>
          MCP repository: {presentation?.query?.get("deployment") ?? "all"}
        </div>
        <button
          onClick={() =>
            presentation?.updateQuery?.({ search: "example" }, true)
          }
        >
          Search MCP
        </button>
      </>
    );
  },
  useMcpSpaceController: () => ({ mineProps: {}, repositoryProps: {} }),
}));
vi.mock("@/app/resource-space/my-mcp", () => ({
  MyMcp: () => <div>My MCP view</div>,
}));
vi.mock("@/hooks/resourceReview/useResourceReviews", () => ({
  useResourceReviews,
}));
vi.mock("@/hooks/auth/useUserDisplayName", () => ({
  useUserDisplayName: () => () => "",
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

function renderRepository(search: string) {
  const initialUrl = window.location.href;
  const initialState = window.history.state;
  window.history.replaceState(
    null,
    "",
    `/team/web/en/resource-space?${search}#results`
  );
  const router = createBrowserRouter(
    [
      {
        path: "/:locale/resource-space",
        element: (
          <ConfigProvider
            drawer={{ mask: { closable: false } }}
            modal={{ mask: { closable: false } }}
          >
            <App>
              <ResourceRepositoryPage />
            </App>
          </ConfigProvider>
        ),
      },
    ],
    { basename: "/team/web" }
  );
  const { unmount } = render(<RouterProvider router={router} />);
  return {
    router,
    cleanup: () => {
      unmount();
      router.dispose();
      window.history.replaceState(initialState, "", initialUrl);
    },
  };
}

test("repository overlays close from the backdrop under the app defaults", async () => {
  const { cleanup } = renderRepository("tab=agent");
  try {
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
  } finally {
    cleanup();
  }
});

test.each(["mcp", "skill"])(
  "places %s view tabs below the main resource tabs",
  async (tab) => {
    const { cleanup } = renderRepository(`tab=${tab}&view=repository`);
    try {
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
      await waitFor(() =>
        expect(
          within(views).getByRole("tab", { name: "resourceCenter.mine" })
        ).toHaveAttribute("aria-selected", "true")
      );
      expect(window.location.search).toContain(`tab=${tab}&view=mine`);
    } finally {
      cleanup();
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
    const { cleanup } = renderRepository(`tab=${tab}&page=3&search=test`);
    try {
      const filter = await screen.findByRole("tab", { name: label });
      // Reserve the small view tabs' height even when only filters are shown.
      expect(filter.closest('[role="group"]')?.parentElement).toHaveClass(
        "min-h-[38px]",
        "items-center",
        "flex-wrap"
      );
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
        expect(filter).toHaveAttribute("aria-selected", "true");
      });
      if (tab === "mcp") {
        expect(screen.getByText("MCP repository: container")).toBeVisible();
      }
    } finally {
      cleanup();
    }
  }
);

test("switches MCP views and filters after a routed search update", async () => {
  const { router, cleanup } = renderRepository("tab=mcp&view=repository");
  try {
    const remoteLink = await screen.findByRole("tab", {
      name: "mcpTools.deploymentType.remoteLink",
    });
    fireEvent.click(remoteLink);
    expect(
      await screen.findByText("MCP repository: remote_link")
    ).toBeVisible();

    const api = await screen.findByRole("tab", {
      name: "mcpTools.deploymentType.api",
    });
    fireEvent.click(api);
    expect(await screen.findByText("MCP repository: api")).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "Search MCP" }));
    await waitFor(() =>
      expect(router.state.location.search).toContain("search=example")
    );
    expect(router.state.historyAction).toBe("REPLACE");
    expect(router.state.location.search).toContain("deployment=api");

    fireEvent.click(
      screen.getByRole("tab", { name: "repository.mine.filter.all" })
    );
    expect(await screen.findByText("MCP repository: all")).toBeVisible();
    await router.navigate(-1);
    expect(await screen.findByText("MCP repository: api")).toBeVisible();

    fireEvent.click(screen.getByRole("tab", { name: "resourceCenter.mine" }));
    expect(await screen.findByText("My MCP view")).toBeVisible();
    fireEvent.click(screen.getByRole("tab", { name: "resourceCenter.all" }));
    expect(await screen.findByText("MCP repository: all")).toBeVisible();
  } finally {
    cleanup();
  }
});

test("withdraws only a permitted pending request after confirmation", async () => {
  const mutateAsync = vi.fn().mockResolvedValue({ withdrawn: true });
  const pending = {
    resource_type: "skill",
    name: "My skill",
    review_id: "9007199254740993",
    submitter: {},
    status: "pending_review",
    allowed_actions: ["withdraw"],
  };
  useResourceReviews.mockReturnValue({
    list: {
      data: {
        items: [
          pending,
          {
            ...pending,
            name: "Other",
            review_id: "42",
            allowed_actions: ["approve", "reject"],
          },
          { ...pending, name: "Done", review_id: "43", status: "approved" },
        ],
        pagination: { total: 3, total_pages: 1 },
      },
    },
    detail: {},
    decision: {},
    withdrawal: { mutateAsync },
    takeDown: {},
  });
  const { cleanup, router } = renderRepository("tab=review");
  try {
    const button = await screen.findByText("resourceCenter.review.withdraw");
    expect(screen.getByText("resourceCenter.review.approve")).toBeVisible();
    expect(screen.getByText("resourceCenter.viewDetail")).toBeVisible();
    fireEvent.click(button);
    fireEvent.click(await screen.findByText("common.cancel"));
    await waitFor(() => expect(screen.queryByText("common.cancel")).toBeNull());
    expect(mutateAsync).not.toHaveBeenCalled();
    fireEvent.click(button);
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByText("resourceCenter.review.withdraw"));
    expect(
      await screen.findByText("resourceCenter.review.withdrawSuccess")
    ).toBeVisible();
    expect(mutateAsync).toHaveBeenCalledExactlyOnceWith(pending.review_id);
    expect(router.state.location.search).toBe("?tab=review");
  } finally {
    cleanup();
    useResourceReviews.mockReturnValue({
      list: {},
      detail: {},
      decision: {},
      withdrawal: {},
      takeDown: {},
    });
  }
});

test("takes down an eligible approval without losing the review details", async () => {
  const mutateAsync = vi.fn().mockResolvedValue({ taken_down: true });
  const approved = {
    resource_type: "skill",
    name: "My listing",
    review_id: "9007199254740993",
    status: "approved",
    can_take_down: true,
    submitter: {},
    allowed_actions: [],
  };
  const mockReviews = {
    list: {
      data: {
        items: [
          approved,
          { ...approved, review_id: "42", can_take_down: false },
          { ...approved, review_id: "43", status: "rejected" },
        ],
        pagination: { total: 3, total_pages: 1 },
      },
    },
    detail: {},
    decision: {},
    withdrawal: {},
    takeDown: { mutateAsync },
  };
  useResourceReviews.mockReturnValue(mockReviews);
  const { cleanup, router } = renderRepository("tab=review&status=approved");
  try {
    const button = await screen.findByText("repository.listingStatus.takeDown");
    expect(screen.getAllByText("resourceCenter.viewDetail")).toHaveLength(3);
    fireEvent.click(button);
    fireEvent.click(await screen.findByText("common.cancel"));
    await waitFor(() => expect(screen.queryByText("common.cancel")).toBeNull());
    expect(mutateAsync).not.toHaveBeenCalled();
    fireEvent.click(button);
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(
      within(dialog).getByText("repository.listingStatus.takeDown")
    );
    expect(
      await screen.findByText("repository.mine.takeDownSuccess")
    ).toBeVisible();
    expect(mutateAsync).toHaveBeenCalledExactlyOnceWith(approved.review_id);
    expect(router.state.location.search).toBe("?tab=review&status=approved");
  } finally {
    cleanup();
    useResourceReviews.mockReturnValue({
      list: {},
      detail: {},
      decision: {},
      withdrawal: {},
      takeDown: {},
    });
  }
});

test("automatically searches review names after Chinese input and clears the search", async () => {
  const { router, cleanup } = renderRepository(
    "tab=review&status=approved&page=3"
  );
  try {
    const input = await screen.findByPlaceholderText("resourceCenter.search");
    input.focus();
    fireEvent.compositionStart(input);
    fireEvent.change(input, { target: { value: "yi" } });
    expect(router.state.location.search).not.toContain("search=");
    fireEvent.change(input, { target: { value: "医疗" } });
    fireEvent.compositionEnd(input, { data: "医疗" });

    await waitFor(() => {
      expect(useResourceReviews).toHaveBeenLastCalledWith(
        expect.objectContaining({
          search: "医疗",
          status: "approved",
          page: 1,
        }),
        undefined,
        undefined,
        false,
        undefined
      );
    });
    expect(input).toHaveFocus();
    expect(router.state.historyAction).toBe("REPLACE");

    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    await waitFor(() => {
      expect(useResourceReviews).toHaveBeenLastCalledWith(
        expect.objectContaining({ search: "", status: "approved", page: 1 }),
        undefined,
        undefined,
        false,
        undefined
      );
    });
    expect(
      new URLSearchParams(router.state.location.search).has("search")
    ).toBe(false);
  } finally {
    cleanup();
  }
});
