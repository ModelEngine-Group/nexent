// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { message } from "antd";
import { beforeEach, describe, expect, it, vi } from "vitest";
import GroupDeleteModal from "@/app/resource-manage/components/resources/group-tree/GroupDeleteModal";
import { GroupDeleteRejectionError, type Group } from "@/services/groupService";

const { deleteGroup, batchDeleteGroups } = vi.hoisted(() => ({
  deleteGroup: vi.fn(),
  batchDeleteGroups: vi.fn(),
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
}));

function renderModal(group: Group = VIEWED, groups: Group[] = FLAT) {
  const onClose = vi.fn();
  const onDeleted = vi.fn();
  render(
    <GroupDeleteModal
      group={group}
      groups={groups}
      onClose={onClose}
      onDeleted={onDeleted}
    />
  );
  return { onClose, onDeleted };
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
});

describe("single delete with a composite rejection", () => {
  it("reports children and members in one impact summary and gates the cascade behind a checkbox", async () => {
    deleteGroup.mockRejectedValue(
      new GroupDeleteRejectionError(
        "HAS_CHILDREN",
        "Group still has 2 child groups and 3 members",
        3,
        ["Zhang Wei", "Li Na", "Wang Fang"],
        2
      )
    );
    renderModal();

    clickDelete();

    // One summary states both impacts once, with the batch dialog's metric:
    // 2 descendants, and 2 + 3 + 1 = 6 member bindings across the subtree.
    expect(
      await screen.findByText(tr("cascadeImpactChildrenCount", { count: 2 }))
    ).toBeInTheDocument();
    expect(
      screen.getByText(tr("cascadeImpactMembersCount", { count: 6 }))
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        [CHILD.group_name, GRANDCHILD.group_name].join(SEPARATOR)
      )
    ).toBeInTheDocument();
    // The backend names this group's own members only, and the summary says so.
    expect(
      screen.getByText(
        ["Zhang Wei", "Li Na", "Wang Fang"].join(SEPARATOR) +
          tr("cascadeImpactDirectMembers")
      )
    ).toBeInTheDocument();
    expect(screen.getByText("common.cannotBeUndone")).toBeInTheDocument();

    // The doubled error texts of the previous layout are gone.
    expect(screen.queryByText(/deleteRejected|cascadeDeleteImpact/)).toBeNull();

    // No dead plain-delete button is left behind; the cascade starts locked.
    expect(screen.queryByRole("button", { name: "common.delete" })).toBeNull();
    expect(cascadeButton()).toBeDisabled();

    fireEvent.click(
      screen.getByRole("checkbox", {
        name: tr("cascadeConfirmCheckbox", { descendants: 2, members: 6 }),
      })
    );
    expect(cascadeButton()).toBeEnabled();
  });

  it("cascades through the batch endpoint with this group as the only root", async () => {
    deleteGroup.mockRejectedValue(
      new GroupDeleteRejectionError("HAS_CHILDREN", "rejected", 3, [], 2)
    );
    const { onClose, onDeleted } = renderModal();
    clickDelete();
    await screen.findByText(
      tr("cascadeConfirmCheckbox", { descendants: 2, members: 6 })
    );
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
    // the parent like a single delete.
    expect(message.success).toHaveBeenLastCalledWith(
      tr("batchDeleteDone", { count: 3 })
    );
    expect(onDeleted).toHaveBeenCalledWith(null);
    expect(onClose).toHaveBeenCalled();
    expect(deleteGroup).toHaveBeenCalledTimes(1);
  });

  it("falls back to the loaded tree when an old backend omits the new fields", async () => {
    deleteGroup.mockRejectedValue(
      new GroupDeleteRejectionError(
        "HAS_CHILDREN",
        "Delete or move child groups first"
      )
    );
    renderModal();

    clickDelete();

    // The cascade exit still works: its impact is computed from the flat tree,
    // and a backend that named no member leaves the row at the count alone.
    expect(
      await screen.findByText(tr("cascadeImpactChildrenCount", { count: 2 }))
    ).toBeInTheDocument();
    expect(
      screen.getByText(tr("cascadeImpactMembersCount", { count: 6 }))
    ).toBeInTheDocument();
    expect(screen.queryByText(/deleteRejected/)).toBeNull();
    expect(cascadeButton()).toBeDisabled();
  });
});

describe("single delete with one blocker", () => {
  it("shows only the member row when the group has no child groups", async () => {
    deleteGroup.mockRejectedValue(
      new GroupDeleteRejectionError(
        "HAS_MEMBERS",
        "rejected",
        1,
        ["Zhang Wei"],
        0
      )
    );
    renderModal(MEMBER_ONLY, [MEMBER_ONLY]);

    clickDelete();

    expect(
      await screen.findByText(tr("cascadeImpactMembersCount", { count: 1 }))
    ).toBeInTheDocument();
    expect(screen.getByText("Zhang Wei")).toBeInTheDocument();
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
  });

  it("shows only the child row when nothing in the subtree has members", async () => {
    deleteGroup.mockRejectedValue(
      new GroupDeleteRejectionError("HAS_CHILDREN", "rejected", 0, [], 1)
    );
    renderModal(CHILDREN_ONLY, [CHILDREN_ONLY, EMPTY_CHILD]);

    clickDelete();

    expect(
      await screen.findByText(tr("cascadeImpactChildrenCount", { count: 1 }))
    ).toBeInTheDocument();
    expect(screen.getByText(EMPTY_CHILD.group_name)).toBeInTheDocument();
    expect(screen.queryByText(tr("cascadeImpactMembersLabel"))).toBeNull();
    expect(
      screen.getByRole("checkbox", {
        name: tr("cascadeConfirmCheckboxChildrenOnly", { count: 1 }),
      })
    ).toBeInTheDocument();
    expect(cascadeButton()).toBeDisabled();
  });

  it("keeps a plain note when the list shows nothing the backend rejects for", async () => {
    deleteGroup.mockRejectedValue(
      new GroupDeleteRejectionError("HAS_CHILDREN", "rejected")
    );
    renderModal(EMPTY, [EMPTY]);

    clickDelete();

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
});

describe("single delete of an empty group", () => {
  it("starts as the plain confirm, without summary or checkbox", () => {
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

  it("keeps the plain confirm path without any cascade UI", async () => {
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
});
