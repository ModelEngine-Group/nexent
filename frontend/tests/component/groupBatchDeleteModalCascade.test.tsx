// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { message } from "antd";
import { beforeEach, describe, expect, it, vi } from "vitest";
import GroupBatchDeleteModal from "@/app/resource-manage/components/resources/group-tree/GroupBatchDeleteModal";
import type { Group } from "@/services/groupService";

const { batchDeleteGroups } = vi.hoisted(() => ({
  batchDeleteGroups: vi.fn(),
}));

// A subtree of three groups whose direct member counts sum to 6 bindings
// (2 + 3 + 1), the batch dialog's metric, plus one leaf with a single member
// and one empty group.
const ROOT: Group = {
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
const LEAF: Group = {
  group_id: 10,
  group_name: "财务部",
  parent_group_id: null,
  group_path: "/10/",
  user_count: 1,
};
const EMPTY: Group = {
  group_id: 13,
  group_name: "空组",
  parent_group_id: null,
  group_path: "/13/",
  user_count: 0,
};
const FLAT = [ROOT, CHILD, GRANDCHILD, LEAF, EMPTY];

const translation = (key: string, options?: Record<string, unknown>) =>
  options ? `${key}${JSON.stringify(options)}` : key;

const groupKey = (name: string) => `tenantResources.groups.${name}`;
/** The mocked `t` output for a group-namespace key. */
const tr = (name: string, options?: Record<string, unknown>) =>
  translation(groupKey(name), options);
const SEPARATOR = tr("nameSeparator");

/** The checkbox label the dialog composes from its three count fragments. */
function confirmLabel(selected: number, descendants: number, members: number) {
  const parts = {
    selected: tr("batchDeleteConfirmSelected", { count: selected }),
    descendants: tr("batchDeleteConfirmChildren", { count: descendants }),
    members: tr("batchDeleteConfirmMembers", { count: members }),
  };
  if (descendants > 0 && members > 0) {
    return tr("batchDeleteConfirmCheckbox", parts);
  }
  return descendants > 0
    ? tr("batchDeleteConfirmCheckboxChildrenOnly", {
        selected: parts.selected,
        descendants: parts.descendants,
      })
    : tr("batchDeleteConfirmCheckboxMembersOnly", {
        selected: parts.selected,
        members: parts.members,
      });
}

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: translation }),
}));
vi.mock("@/services/groupService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/groupService")>()),
  batchDeleteGroups,
}));

function renderModal(groupIds: number[], groups: Group[] = FLAT) {
  const onClose = vi.fn();
  const onDeleted = vi.fn();
  render(
    <GroupBatchDeleteModal
      open
      groupIds={groupIds}
      groups={groups}
      onClose={onClose}
      onDeleted={onDeleted}
    />
  );
  return { onClose, onDeleted };
}

function deleteButton(): HTMLElement {
  return screen.getByRole("button", { name: "common.delete" });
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

describe("batch delete of a selection with a subtree", () => {
  it("states selected groups, child groups and member bindings, and gates delete behind a checkbox", () => {
    renderModal([ROOT.group_id]);

    // One summary: 1 selected root, its 2 descendants, and 2 + 3 + 1 = 6
    // member bindings across the subtree.
    expect(
      screen.getByText(tr("batchDeleteSelectedCount", { count: 1 }))
    ).toBeInTheDocument();
    expect(
      screen.getByText(tr("cascadeImpactChildrenCount", { count: 2 }))
    ).toBeInTheDocument();
    expect(
      screen.getByText(tr("cascadeImpactMembersCount", { count: 6 }))
    ).toBeInTheDocument();
    expect(screen.getByText(ROOT.group_name)).toBeInTheDocument();
    expect(
      screen.getByText(
        [CHILD.group_name, GRANDCHILD.group_name].join(SEPARATOR)
      )
    ).toBeInTheDocument();
    expect(screen.getByText("common.cannotBeUndone")).toBeInTheDocument();

    // The old two-paragraph error alert is gone.
    expect(
      screen.queryByText(/batchDeleteCascadeWarning|batchDeleteFootnote/)
    ).toBeNull();

    // The same gate as the single-group cascade: locked until ticked.
    expect(deleteButton()).toBeDisabled();
    fireEvent.click(
      screen.getByRole("checkbox", { name: confirmLabel(1, 2, 6) })
    );
    expect(deleteButton()).toBeEnabled();
  });

  it("counts the union of the subtrees without counting a nested selection twice", () => {
    renderModal([ROOT.group_id, CHILD.group_id]);

    // The child is selected itself, so only the grandchild is taken along.
    expect(
      screen.getByText(tr("batchDeleteSelectedCount", { count: 2 }))
    ).toBeInTheDocument();
    expect(
      screen.getByText(tr("cascadeImpactChildrenCount", { count: 1 }))
    ).toBeInTheDocument();
    expect(
      screen.getByText(tr("cascadeImpactMembersCount", { count: 6 }))
    ).toBeInTheDocument();
    expect(
      screen.getByRole("checkbox", { name: confirmLabel(2, 1, 6) })
    ).toBeInTheDocument();
  });

  it("deletes through the batch endpoint with the selected roots", async () => {
    const { onClose, onDeleted } = renderModal([ROOT.group_id, LEAF.group_id]);
    fireEvent.click(
      screen.getByRole("checkbox", { name: confirmLabel(2, 2, 7) })
    );

    fireEvent.click(deleteButton());

    await waitFor(() =>
      expect(batchDeleteGroups).toHaveBeenCalledWith([
        ROOT.group_id,
        LEAF.group_id,
      ])
    );
    expect(message.success).toHaveBeenLastCalledWith(
      tr("batchDeleteDone", { count: 3 })
    );
    expect(onDeleted).toHaveBeenCalled();
    expect(onClose).toHaveBeenCalled();
  });
});

describe("batch delete of a selection that takes nothing along", () => {
  it("needs no checkbox when no child group and no member binding is affected", async () => {
    const { onClose, onDeleted } = renderModal([EMPTY.group_id]);

    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.queryByText(tr("cascadeImpactChildrenLabel"))).toBeNull();
    expect(screen.queryByText(tr("cascadeImpactMembersLabel"))).toBeNull();
    expect(
      screen.getByText(tr("batchDeleteSelectedCount", { count: 1 }))
    ).toBeInTheDocument();
    expect(deleteButton()).toBeEnabled();

    fireEvent.click(deleteButton());

    await waitFor(() =>
      expect(batchDeleteGroups).toHaveBeenCalledWith([EMPTY.group_id])
    );
    expect(onDeleted).toHaveBeenCalled();
    expect(onClose).toHaveBeenCalled();
  });

  it("keeps delete disabled for an empty selection", () => {
    renderModal([]);

    expect(deleteButton()).toBeDisabled();
    expect(screen.queryByRole("checkbox")).toBeNull();
    fireEvent.click(deleteButton());
    expect(batchDeleteGroups).not.toHaveBeenCalled();
  });
});

describe("batch delete of a selection without child groups", () => {
  it("shows only the member row and a checkbox that names just the bindings", () => {
    renderModal([LEAF.group_id]);

    expect(screen.queryByText(tr("cascadeImpactChildrenLabel"))).toBeNull();
    expect(
      screen.getByText(tr("cascadeImpactMembersCount", { count: 1 }))
    ).toBeInTheDocument();
    expect(
      screen.getByRole("checkbox", { name: confirmLabel(1, 0, 1) })
    ).toBeInTheDocument();
    expect(deleteButton()).toBeDisabled();
  });
});

describe("batch delete of a long selection", () => {
  it("lists eight names and counts the rest", () => {
    const many: Group[] = Array.from({ length: 10 }, (_, index) => ({
      group_id: 100 + index,
      group_name: `组${index + 1}`,
      parent_group_id: null,
      group_path: `/${100 + index}/`,
      user_count: 0,
    }));
    renderModal(
      many.map((group) => group.group_id),
      many
    );

    expect(
      screen.getByText(
        many
          .slice(0, 8)
          .map((group) => group.group_name)
          .join(SEPARATOR) + tr("cascadeImpactChildrenMore", { count: 2 })
      )
    ).toBeInTheDocument();
    expect(
      screen.getByText(tr("batchDeleteSelectedCount", { count: 10 }))
    ).toBeInTheDocument();
    // Empty groups only: nothing is taken along, so nothing to confirm.
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(deleteButton()).toBeEnabled();
  });
});
