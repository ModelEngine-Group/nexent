// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { message } from "antd";
import { beforeEach, describe, expect, it, vi } from "vitest";
import GroupDeleteModal from "@/app/resource-manage/components/resources/group-tree/GroupDeleteModal";
import { GroupDeleteRejectionError, type Group } from "@/services/groupService";
import type { User } from "@/services/userService";

const { deleteGroup, batchDeleteGroups, getGroupMembers } = vi.hoisted(() => ({
  deleteGroup: vi.fn(),
  batchDeleteGroups: vi.fn(),
  getGroupMembers: vi.fn(),
}));

// The viewed group with one child and one grandchild. Direct member counts
// sum to 6 bindings across the subtree (2 + 3 + 1), the batch dialog's metric.
const VIEWED: Group = {
  group_id: 7,
  group_name: "研发部",
  parent_group_id: null,
  group_path: "/7/",
  user_count: 2,
};
const CHILD: Group = {
  group_id: 8,
  group_name: "平台组",
  parent_group_id: 7,
  group_path: "/7/8/",
  user_count: 3,
};
const GRANDCHILD: Group = {
  group_id: 9,
  group_name: "基础设施",
  parent_group_id: 8,
  group_path: "/7/8/9/",
  user_count: 1,
};
const FLAT = [VIEWED, CHILD, GRANDCHILD];

// One member, no child groups: the summary must not grow a "0 child groups"
// line for it.
const MEMBER_ONLY: Group = {
  group_id: 10,
  group_name: "财务部",
  parent_group_id: null,
  group_path: "/10/",
  user_count: 1,
};
// One child group, no members anywhere in the subtree.
const CHILDREN_ONLY: Group = {
  group_id: 11,
  group_name: "行政部",
  parent_group_id: null,
  group_path: "/11/",
  user_count: 0,
};
const EMPTY_CHILD: Group = {
  group_id: 12,
  group_name: "后勤组",
  parent_group_id: 11,
  group_path: "/11/12/",
  user_count: 0,
};
const EMPTY: Group = {
  group_id: 13,
  group_name: "空组",
  parent_group_id: null,
  group_path: "/13/",
  user_count: 0,
};

const member = (id: string, username: string): User => ({
  id,
  username,
  cas_username: null,
  role: "USER",
});
// The viewed group's own members, named by the best-effort members query.
const VIEWED_MEMBERS = [
  member("u1", "Zhang Wei"),
  member("u2", "Li Na"),
  member("u3", "Wang Fang"),
];

const translation = (key: string, options?: Record<string, unknown>) =>
  options ? `${key}${JSON.stringify(options)}` : key;

const groupKey = (name: string) => `tenantResources.groups.${name}`;
/** The mocked `t` output for a group-namespace key. */
const tr = (name: string, options?: Record<string, unknown>) =>
  translation(groupKey(name), options);
const SEPARATOR = tr("nameSeparator");

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: translation }),
}));
vi.mock("@/services/groupService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/groupService")>()),
  deleteGroup,
  batchDeleteGroups,
  getGroupMembers,
}));
// The display-name hook reads the viewer's auth provider; a local viewer
// keeps the raw usernames, so the dialog renders without a real provider.
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    user: { id: "admin", tenantId: "tenant", authProvider: "local" },
  }),
}));

function renderModal(group: Group = VIEWED, groups: Group[] = FLAT) {
  const onClose = vi.fn();
  const onDeleted = vi.fn();
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const view = render(
    <QueryClientProvider client={queryClient}>
      <GroupDeleteModal
        group={group}
        groups={groups}
        onClose={onClose}
        onDeleted={onDeleted}
      />
    </QueryClientProvider>
  );
  const rerenderWith = (nextGroup: Group, nextGroups: Group[]) =>
    view.rerender(
      <QueryClientProvider client={queryClient}>
        <GroupDeleteModal
          group={nextGroup}
          groups={nextGroups}
          onClose={onClose}
          onDeleted={onDeleted}
        />
      </QueryClientProvider>
    );
  return { onClose, onDeleted, rerenderWith };
}

function cascadeButton(): HTMLElement {
  return screen.getByRole("button", {
    name: "tenantResources.groups.cascadeDelete",
  });
}

function clickDelete() {
  fireEvent.click(screen.getByRole("button", { name: "common.delete" }));
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.spyOn(message, "success").mockImplementation(() => undefined as never);
  vi.spyOn(message, "error").mockImplementation(() => undefined as never);
  batchDeleteGroups.mockResolvedValue({
    deleted_group_ids: [7, 8, 9],
    deleted_count: 3,
    unbound_member_count: 6,
    requested_count: 1,
  });
  getGroupMembers.mockImplementation(async (groupId: number) =>
    groupId === VIEWED.group_id ? VIEWED_MEMBERS : []
  );
});

describe("non-empty group opens on the cascade confirm", () => {
  it("states the impact up front without any delete attempt", async () => {
    renderModal();

    // The summary is there on open, computed from the loaded tree with the
    // batch dialog's metric: 2 descendants, 2 + 3 + 1 = 6 member bindings.
    expect(
      screen.getByText(tr("cascadeImpactChildrenCount", { count: 2 }))
    ).toBeInTheDocument();
    expect(
      screen.getByText(tr("cascadeImpactMembersCount", { count: 6 }))
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        [CHILD.group_name, GRANDCHILD.group_name].join(SEPARATOR)
      )
    ).toBeInTheDocument();
    expect(screen.getByText("common.cannotBeUndone")).toBeInTheDocument();

    // No doomed plain-delete button or request: the impact is known locally.
    expect(screen.queryByRole("button", { name: "common.delete" })).toBeNull();
    expect(deleteGroup).not.toHaveBeenCalled();
    expect(getGroupMembers).toHaveBeenCalledWith(VIEWED.group_id);

    // The own-member names arrive asynchronously and complete the member row.
    expect(
      await screen.findByText(
        VIEWED_MEMBERS.map((m) => m.username).join(SEPARATOR) +
          tr("cascadeImpactDirectMembers")
      )
    ).toBeInTheDocument();

    // The doubled error texts of the previous layout are gone.
    expect(screen.queryByText(/deleteRejected|cascadeDeleteImpact/)).toBeNull();

    // The cascade starts locked and unlocks only after the checkbox.
    expect(cascadeButton()).toBeDisabled();
    fireEvent.click(
      screen.getByRole("checkbox", {
        name: tr("cascadeConfirmCheckbox", { descendants: 2, members: 6 }),
      })
    );
    expect(cascadeButton()).toBeEnabled();
  });

  it("cascades through the batch endpoint with this group as the only root", async () => {
    const { onClose, onDeleted } = renderModal();
    fireEvent.click(
      screen.getByRole("checkbox", {
        name: tr("cascadeConfirmCheckbox", { descendants: 2, members: 6 }),
      })
    );

    fireEvent.click(cascadeButton());

    await waitFor(() =>
      expect(batchDeleteGroups).toHaveBeenCalledWith([VIEWED.group_id])
    );
    // Success follows the batch dialog's message path; the owner reselects
    // the parent like a single delete. The single endpoint is never tried.
    expect(message.success).toHaveBeenLastCalledWith(
      tr("batchDeleteDone", { count: 3 })
    );
    expect(onDeleted).toHaveBeenCalledWith(null);
    expect(onClose).toHaveBeenCalled();
    expect(deleteGroup).not.toHaveBeenCalled();
  });

  it("shows only the member row when the group has no child groups", async () => {
    getGroupMembers.mockResolvedValue([member("u1", "Zhang Wei")]);
    renderModal(MEMBER_ONLY, [MEMBER_ONLY]);

    expect(
      screen.getByText(tr("cascadeImpactMembersCount", { count: 1 }))
    ).toBeInTheDocument();
    expect(await screen.findByText("Zhang Wei")).toBeInTheDocument();
    // No child-group row at all, not even one saying zero.
    expect(screen.queryByText(tr("cascadeImpactChildrenLabel"))).toBeNull();
    expect(
      screen.queryByText(tr("cascadeImpactChildrenCount", { count: 0 }))
    ).toBeNull();
    // With nothing below the group, every named member is the whole impact.
    expect(screen.queryByText(tr("cascadeImpactDirectMembers"))).toBeNull();

    // The checkbox only speaks about what is actually affected.
    expect(
      screen.getByRole("checkbox", {
        name: tr("cascadeConfirmCheckboxMembersOnly", { count: 1 }),
      })
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "common.delete" })).toBeNull();
    expect(cascadeButton()).toBeDisabled();
    expect(deleteGroup).not.toHaveBeenCalled();
  });

  it("shows only the child row when nothing in the subtree has members", () => {
    renderModal(CHILDREN_ONLY, [CHILDREN_ONLY, EMPTY_CHILD]);

    expect(
      screen.getByText(tr("cascadeImpactChildrenCount", { count: 1 }))
    ).toBeInTheDocument();
    expect(screen.getByText(EMPTY_CHILD.group_name)).toBeInTheDocument();
    expect(screen.queryByText(tr("cascadeImpactMembersLabel"))).toBeNull();
    expect(
      screen.getByRole("checkbox", {
        name: tr("cascadeConfirmCheckboxChildrenOnly", { count: 1 }),
      })
    ).toBeInTheDocument();
    expect(cascadeButton()).toBeDisabled();
    expect(deleteGroup).not.toHaveBeenCalled();
  });

  it("lists at most five own members and folds the rest into a tail", async () => {
    const big: Group = {
      group_id: 14,
      group_name: "大组",
      parent_group_id: null,
      group_path: "/14/",
      user_count: 8,
    };
    const users = Array.from({ length: 8 }, (_, index) =>
      member(`u${index}`, `User ${index}`)
    );
    getGroupMembers.mockResolvedValue(users);
    renderModal(big, [big]);

    expect(
      screen.getByText(tr("cascadeImpactMembersCount", { count: 8 }))
    ).toBeInTheDocument();
    const listed = users
      .slice(0, 5)
      .map((user) => user.username)
      .join(SEPARATOR);
    expect(
      await screen.findByText(
        listed + tr("cascadeImpactMembersMore", { count: 3 })
      )
    ).toBeInTheDocument();
    expect(
      screen.getByRole("checkbox", {
        name: tr("cascadeConfirmCheckboxMembersOnly", { count: 8 }),
      })
    ).toBeInTheDocument();
  });

  it("degrades to counts alone when the member query fails", async () => {
    getGroupMembers.mockRejectedValue(new Error("network down"));
    renderModal(MEMBER_ONLY, [MEMBER_ONLY]);

    // The counts never wait for the names, and a failed fetch is silent.
    expect(
      screen.getByText(tr("cascadeImpactMembersCount", { count: 1 }))
    ).toBeInTheDocument();
    await waitFor(() => expect(getGroupMembers).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(message.error).not.toHaveBeenCalled());
    expect(screen.queryByText("Zhang Wei")).toBeNull();
    expect(
      screen.getByRole("checkbox", {
        name: tr("cascadeConfirmCheckboxMembersOnly", { count: 1 }),
      })
    ).toBeInTheDocument();
    expect(cascadeButton()).toBeDisabled();
  });
});

describe("empty group keeps the plain confirm", () => {
  it("opens without summary or checkbox", () => {
    deleteGroup.mockResolvedValue(undefined);
    renderModal(EMPTY, [EMPTY]);

    expect(screen.getByRole("button", { name: "common.delete" })).toBeEnabled();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.queryByText(tr("cascadeImpactCaption"))).toBeNull();
    expect(screen.queryByText(tr("cascadeImpactChildrenLabel"))).toBeNull();
    expect(screen.queryByText(tr("cascadeImpactMembersLabel"))).toBeNull();
    expect(
      screen.queryByRole("button", {
        name: "tenantResources.groups.cascadeDelete",
      })
    ).toBeNull();
  });

  it("deletes through the single endpoint without any cascade UI", async () => {
    deleteGroup.mockResolvedValue(undefined);
    const { onClose, onDeleted } = renderModal(EMPTY, [EMPTY]);

    clickDelete();

    await waitFor(() =>
      expect(deleteGroup).toHaveBeenCalledWith(EMPTY.group_id)
    );
    expect(message.success).toHaveBeenLastCalledWith(
      "tenantResources.groups.deleted"
    );
    expect(onDeleted).toHaveBeenCalledWith(null);
    expect(onClose).toHaveBeenCalled();
    expect(batchDeleteGroups).not.toHaveBeenCalled();
    expect(
      screen.queryByRole("button", {
        name: "tenantResources.groups.cascadeDelete",
      })
    ).toBeNull();
  });

  it("switches in place to the cascade confirm when the backend rejects", async () => {
    // Someone filled the group after the dialog opened: the payload refreshes
    // the stale local estimate with both counts and the own-member names.
    deleteGroup.mockRejectedValue(
      new GroupDeleteRejectionError(
        "HAS_CHILDREN",
        "Group still has 2 child groups and 3 members",
        3,
        ["Zhang Wei", "Li Na", "Wang Fang"],
        2
      )
    );
    renderModal(EMPTY, [EMPTY]);

    clickDelete();

    // A state update, not a failure: no error toast, and the summary unfolds
    // with the backend's numbers where the stale tree showed nothing.
    expect(
      await screen.findByText(tr("cascadeImpactChildrenCount", { count: 2 }))
    ).toBeInTheDocument();
    expect(message.error).not.toHaveBeenCalled();
    expect(
      screen.getByText(tr("cascadeImpactMembersCount", { count: 3 }))
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        ["Zhang Wei", "Li Na", "Wang Fang"].join(SEPARATOR) +
          tr("cascadeImpactDirectMembers")
      )
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "common.delete" })).toBeNull();
    expect(cascadeButton()).toBeDisabled();

    fireEvent.click(
      screen.getByRole("checkbox", {
        name: tr("cascadeConfirmCheckbox", { descendants: 2, members: 3 }),
      })
    );
    expect(cascadeButton()).toBeEnabled();

    fireEvent.click(cascadeButton());
    await waitFor(() =>
      expect(batchDeleteGroups).toHaveBeenCalledWith([EMPTY.group_id])
    );
  });

  it("refreshes a members-only rejection without growing a child row", async () => {
    deleteGroup.mockRejectedValue(
      new GroupDeleteRejectionError("HAS_MEMBERS", "rejected", 2, ["A", "B"])
    );
    renderModal(EMPTY, [EMPTY]);

    clickDelete();

    expect(
      await screen.findByText(tr("cascadeImpactMembersCount", { count: 2 }))
    ).toBeInTheDocument();
    expect(message.error).not.toHaveBeenCalled();
    expect(screen.getByText(["A", "B"].join(SEPARATOR))).toBeInTheDocument();
    expect(screen.queryByText(tr("cascadeImpactChildrenLabel"))).toBeNull();
    expect(
      screen.getByRole("checkbox", {
        name: tr("cascadeConfirmCheckboxMembersOnly", { count: 2 }),
      })
    ).toBeInTheDocument();
    expect(cascadeButton()).toBeDisabled();
  });

  it("keeps a plain note when an old backend omits the new fields", async () => {
    deleteGroup.mockRejectedValue(
      new GroupDeleteRejectionError("HAS_CHILDREN", "rejected")
    );
    renderModal(EMPTY, [EMPTY]);

    clickDelete();

    // The loaded tree cannot show the blocker either, so the summary states
    // it in prose and the generic checkbox still gates the cascade.
    expect(
      await screen.findByText(tr("cascadeImpactUnavailable"))
    ).toBeInTheDocument();
    expect(screen.queryByText(tr("cascadeImpactChildrenLabel"))).toBeNull();
    expect(screen.queryByText(tr("cascadeImpactMembersLabel"))).toBeNull();
    expect(cascadeButton()).toBeDisabled();

    fireEvent.click(
      screen.getByRole("checkbox", {
        name: tr("cascadeConfirmCheckboxGeneric"),
      })
    );
    expect(cascadeButton()).toBeEnabled();
  });

  it("resets the rejection and the check when the viewed group changes", async () => {
    deleteGroup.mockRejectedValue(
      new GroupDeleteRejectionError(
        "HAS_MEMBERS",
        "rejected",
        1,
        ["Zhang Wei"],
        0
      )
    );
    const { rerenderWith } = renderModal(EMPTY, [EMPTY]);

    clickDelete();
    await screen.findByText(
      tr("cascadeConfirmCheckboxMembersOnly", { count: 1 })
    );
    fireEvent.click(
      screen.getByRole("checkbox", {
        name: tr("cascadeConfirmCheckboxMembersOnly", { count: 1 }),
      })
    );
    expect(cascadeButton()).toBeEnabled();

    // A new target starts fresh: its own impact, an unchecked box, and no
    // carried-over rejection.
    rerenderWith(VIEWED, FLAT);
    expect(
      screen.getByRole("checkbox", {
        name: tr("cascadeConfirmCheckbox", { descendants: 2, members: 6 }),
      })
    ).not.toBeChecked();
    expect(cascadeButton()).toBeDisabled();

    // Back to an empty target: the plain confirm returns, not the cascade.
    rerenderWith(EMPTY, [EMPTY]);
    expect(screen.getByRole("button", { name: "common.delete" })).toBeEnabled();
    expect(screen.queryByRole("checkbox")).toBeNull();
  });
});
