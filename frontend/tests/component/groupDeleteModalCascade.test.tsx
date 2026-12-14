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

const translation = (key: string, options?: Record<string, unknown>) =>
  options ? `${key}${JSON.stringify(options)}` : key;

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: translation }),
}));
vi.mock("@/services/groupService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/groupService")>()),
  deleteGroup,
  batchDeleteGroups,
}));

function renderModal() {
  const onClose = vi.fn();
  const onDeleted = vi.fn();
  render(
    <GroupDeleteModal
      group={VIEWED}
      groups={FLAT}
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
  it("reports children and members at once and gates the cascade behind a checkbox", async () => {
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

    fireEvent.click(screen.getByRole("button", { name: "common.delete" }));

    // One message names both blockers, with the member list.
    const names = ["Zhang Wei", "Li Na", "Wang Fang"].join(
      "tenantResources.groups.nameSeparator"
    );
    expect(
      await screen.findByText(
        translation(
          "tenantResources.groups.deleteRejectedHasChildrenAndMembers",
          { children: 2, members: 3, names, etc: "" }
        )
      )
    ).toBeInTheDocument();

    // The impact list uses the batch dialog's metric: 2 descendants, and
    // 2 + 3 + 1 = 6 member bindings across the subtree.
    expect(
      screen.getByText(
        translation("tenantResources.groups.cascadeDeleteImpact", {
          name: "研发部",
          descendants: 2,
          members: 6,
        })
      )
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        translation("tenantResources.groups.cascadeConfirmCheckbox", {
          descendants: 2,
          members: 6,
        })
      )
    ).toBeInTheDocument();

    // The plain delete stays disabled; the cascade starts disabled too.
    expect(
      screen.getByRole("button", { name: "common.delete" })
    ).toBeDisabled();
    expect(cascadeButton()).toBeDisabled();

    fireEvent.click(
      screen.getByRole("checkbox", {
        name: translation("tenantResources.groups.cascadeConfirmCheckbox", {
          descendants: 2,
          members: 6,
        }),
      })
    );
    expect(cascadeButton()).toBeEnabled();
  });

  it("cascades through the batch endpoint with this group as the only root", async () => {
    deleteGroup.mockRejectedValue(
      new GroupDeleteRejectionError("HAS_CHILDREN", "rejected", 3, [], 2)
    );
    const { onClose, onDeleted } = renderModal();
    fireEvent.click(screen.getByRole("button", { name: "common.delete" }));
    await screen.findByText(
      translation("tenantResources.groups.cascadeConfirmCheckbox", {
        descendants: 2,
        members: 6,
      })
    );
    fireEvent.click(
      screen.getByRole("checkbox", {
        name: translation("tenantResources.groups.cascadeConfirmCheckbox", {
          descendants: 2,
          members: 6,
        }),
      })
    );

    fireEvent.click(cascadeButton());

    await waitFor(() =>
      expect(batchDeleteGroups).toHaveBeenCalledWith([VIEWED.group_id])
    );
    // Success follows the batch dialog's message path; the owner reselects
    // the parent like a single delete.
    expect(message.success).toHaveBeenLastCalledWith(
      translation("tenantResources.groups.batchDeleteDone", { count: 3 })
    );
    expect(onDeleted).toHaveBeenCalledWith(null);
    expect(onClose).toHaveBeenCalled();
    expect(deleteGroup).toHaveBeenCalledTimes(1);
  });

  it("falls back to the legacy text when an old backend omits the new fields", async () => {
    deleteGroup.mockRejectedValue(
      new GroupDeleteRejectionError(
        "HAS_CHILDREN",
        "Delete or move child groups first"
      )
    );
    renderModal();

    fireEvent.click(screen.getByRole("button", { name: "common.delete" }));

    expect(
      await screen.findByText(
        "tenantResources.groups.deleteRejectedHasChildren"
      )
    ).toBeInTheDocument();
    // The cascade exit still works: its impact is computed from the flat tree.
    expect(cascadeButton()).toBeDisabled();
  });
});

describe("single delete of an empty group", () => {
  it("keeps the plain confirm path without any cascade UI", async () => {
    deleteGroup.mockResolvedValue(undefined);
    const { onClose, onDeleted } = renderModal();

    fireEvent.click(screen.getByRole("button", { name: "common.delete" }));

    await waitFor(() =>
      expect(deleteGroup).toHaveBeenCalledWith(VIEWED.group_id)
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
