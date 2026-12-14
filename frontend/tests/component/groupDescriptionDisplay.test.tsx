// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DndContext } from "@dnd-kit/core";

import GroupList from "@/app/resource-manage/components/resources/GroupList";
import GroupTreeNodeTitle from "@/app/resource-manage/components/resources/group-tree/GroupTreeNodeTitle";
import type { Group } from "@/services/groupService";

const { members, auth, data } = vi.hoisted(() => ({
  members: vi.fn(),
  // Mutable so each test can pick the management/viewer side of the matrix.
  auth: { roles: ["ADMIN"] as string[] },
  data: { groups: [] as Group[] },
}));

const DESCRIPTION =
  "负责全院信息化平台的研发与运维，覆盖网关、知识库与智能体运行时，并对接第三方系统的集成需求。";

const BASE: Group = {
  group_id: 7,
  group_name: "研发部",
  parent_group_id: null,
  group_path: "/7/",
  user_count: 0,
};

// The key plus its interpolation values, mirroring groupListMemberCounts.
const translation = (key: string, options?: Record<string, unknown>) =>
  options ? `${key}${JSON.stringify(options)}` : key;

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: translation }),
}));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    user: {
      id: "viewer",
      tenantId: "tenant",
      authProvider: "local",
      roles: auth.roles,
    },
  }),
}));
vi.mock("@/hooks/group/useGroupTree", () => ({
  useGroupTree: () => {
    const groups = data.groups;
    const byId = new Map(groups.map((group) => [group.group_id, group]));
    // Single-level assembly is enough: every scenario uses one root group.
    const tree = groups
      .filter((group) => group.parent_group_id == null)
      .map((group) => ({ ...group, children: [] }));
    return {
      flat: groups,
      tree,
      byId,
      data: groups,
      isLoading: false,
      refetch: vi.fn(),
    };
  },
}));
vi.mock("@/hooks/auth/useCasEnabled", () => ({ useCasEnabled: () => false }));
vi.mock("@/services/groupService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/groupService")>()),
  getGroupMembers: members,
}));

function renderGroups(props: { readOnly?: boolean } = {}) {
  return render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <GroupList tenantId="tenant" readOnly={props.readOnly} />
    </QueryClientProvider>
  );
}

function renderNodeTitle(group: Group, keyword = "") {
  return render(
    <DndContext>
      <GroupTreeNodeTitle
        group={group}
        selected={false}
        canManage
        hasChildren={false}
        editMode={false}
        keyword={keyword}
        dragActiveId={null}
        onCreateChild={vi.fn()}
        onEdit={vi.fn()}
        onMove={vi.fn()}
        onDelete={vi.fn()}
      />
    </DndContext>
  );
}

/**
 * jsdom reports every box as 0x0, so antd's native clamp measurement would
 * never see an overflow. Give the typography box a two-line rect and the
 * hidden measure probe a taller one, which is exactly the "text exceeds the
 * clamp" condition antd checks on hover.
 */
function mockClampedRects() {
  const original = Element.prototype.getBoundingClientRect;
  const rect = (width: number, height: number): DOMRect =>
    ({
      x: 0,
      y: 0,
      top: 0,
      left: 0,
      right: width,
      bottom: height,
      width,
      height,
      toJSON: () => ({}),
    }) as DOMRect;
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(
    function (this: Element) {
      if (
        this.classList.contains("ant-typography-css-ellipsis-content-measure")
      ) {
        return rect(480, 72);
      }
      if (this.classList.contains("ant-typography")) {
        return rect(240, 36);
      }
      return original.call(this);
    }
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  members.mockResolvedValue([]);
  auth.roles = ["ADMIN"];
  data.groups = [{ ...BASE }];
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("group description in the detail header", () => {
  it("renders the note between the name and the location meta, clamped to two lines", () => {
    data.groups = [{ ...BASE, group_description: DESCRIPTION }];
    renderGroups();

    const note = screen.getByText(DESCRIPTION);
    expect(note).toHaveClass("ant-typography-ellipsis-multiple-line");
    expect(note.style.webkitLineClamp).toBe("2");

    const heading = screen.getByRole("heading", { name: "研发部" });
    const location = screen.getByText(/tenantResources\.groups\.locationLabel/);
    expect(
      heading.compareDocumentPosition(note) & Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();
    expect(
      note.compareDocumentPosition(location) & Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();
  });

  it("shows the full note in a tooltip when the clamped text is hovered", async () => {
    data.groups = [{ ...BASE, group_description: DESCRIPTION }];
    renderGroups();
    mockClampedRects();

    fireEvent.mouseEnter(screen.getByText(DESCRIPTION));
    expect(await screen.findByRole("tooltip")).toHaveTextContent(DESCRIPTION);
  });

  it("opens the existing edit modal from the add entry when no note exists", async () => {
    renderGroups();

    fireEvent.click(screen.getByText("tenantResources.groups.addDescription"));
    expect(
      await screen.findByText("tenantResources.groups.editGroup")
    ).toBeInTheDocument();
    // The modal is the existing name/description editor, prefilled.
    expect(screen.getByDisplayValue("研发部")).toBeInTheDocument();
  });

  it("opens the edit modal from the pencil when a note exists", async () => {
    data.groups = [{ ...BASE, group_description: DESCRIPTION }];
    renderGroups();

    fireEvent.click(
      screen.getByLabelText("tenantResources.groups.editDescription")
    );
    expect(
      await screen.findByText("tenantResources.groups.editGroup")
    ).toBeInTheDocument();
  });

  it("shows viewers no placeholder and no add entry when no note exists", () => {
    auth.roles = ["USER"];
    const { container } = renderGroups();

    expect(
      screen.queryByText("tenantResources.groups.addDescription")
    ).toBeNull();
    expect(
      screen.queryByLabelText("tenantResources.groups.editDescription")
    ).toBeNull();
    expect(container.querySelector(".ant-typography-ellipsis")).toBeNull();
  });

  it("shows the note to viewers but never the edit pencil", () => {
    auth.roles = ["USER"];
    data.groups = [{ ...BASE, group_description: DESCRIPTION }];
    renderGroups();

    expect(screen.getByText(DESCRIPTION)).toBeInTheDocument();
    expect(
      screen.queryByLabelText("tenantResources.groups.editDescription")
    ).toBeNull();
  });

  it("keeps the add entry away from read-only hosts even for ADMIN", () => {
    renderGroups({ readOnly: true });

    expect(
      screen.queryByText("tenantResources.groups.addDescription")
    ).toBeNull();
  });

  it("treats a whitespace-only note as absent", () => {
    data.groups = [{ ...BASE, group_description: "   " }];
    renderGroups();

    expect(
      screen.getByText("tenantResources.groups.addDescription")
    ).toBeInTheDocument();
    expect(screen.queryByText("   ")).toBeNull();
  });
});

describe("group description in the tree node tooltip", () => {
  it("surfaces the note on name hover", async () => {
    renderNodeTitle({ ...BASE, group_description: DESCRIPTION });

    fireEvent.mouseEnter(screen.getByText("研发部"));
    expect(await screen.findByRole("tooltip")).toHaveTextContent(DESCRIPTION);
  });

  it("keeps the name bare when no note exists", async () => {
    renderNodeTitle({ ...BASE });

    fireEvent.mouseEnter(screen.getByText("研发部"));
    // Longer than the tooltip's 0.1s enter delay: nothing may appear.
    await new Promise((resolve) => setTimeout(resolve, 250));
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("keeps search highlighting and management actions intact", async () => {
    renderNodeTitle({ ...BASE, group_description: DESCRIPTION }, "研发");

    // The keyword still splits the name into highlighted/plain parts.
    expect(screen.getByText("研发")).toBeInTheDocument();
    expect(screen.getByText("部")).toBeInTheDocument();
    expect(
      screen.getByLabelText("tenantResources.groups.createChild")
    ).toBeInTheDocument();
    expect(screen.getByLabelText("common.edit")).toBeInTheDocument();

    fireEvent.mouseEnter(screen.getByText("研发"));
    expect(await screen.findByRole("tooltip")).toHaveTextContent(DESCRIPTION);
  });
});
