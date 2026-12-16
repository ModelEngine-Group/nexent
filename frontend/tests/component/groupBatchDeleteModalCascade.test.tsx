// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { message } from "antd";
import { beforeEach, describe, expect, it, vi } from "vitest";
import GroupBatchDeleteModal from "@/app/resource-manage/components/resources/group-tree/GroupBatchDeleteModal";
import { GroupDeleteScopeChangedError } from "@/services/groupService";
import type { Group, GroupDeleteImpact } from "@/services/groupService";

const { batchDeleteGroups, previewGroupsDeletion } = vi.hoisted(() => ({
  batchDeleteGroups: vi.fn(),
  previewGroupsDeletion: vi.fn(),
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

/** The authoritative preview the server would return for a selection. */
function previewFor(ids: number[], flat: Group[] = FLAT): GroupDeleteImpact {
  const byId = new Map(flat.map((group) => [group.group_id, group]));
  const selectedIds = new Set(ids);
  const cascade = new Set<number>();
  const walk = (id: number) => {
    for (const group of flat) {
      if (group.parent_group_id === id) {
        if (!selectedIds.has(group.group_id)) cascade.add(group.group_id);
        walk(group.group_id);
      }
    }
  };
  for (const id of ids) walk(id);
  const covered = new Set<number>([...ids, ...cascade]);
  const roots = ids
    .map((id) => byId.get(id))
    .filter((group): group is Group => Boolean(group));
  return {
    selected_count: roots.length,
    descendant_count: cascade.size,
    member_binding_count: flat
      .filter((group) => covered.has(group.group_id))
      .reduce((sum, group) => sum + (group.user_count ?? 0), 0),
    group_ids: [...ids, ...cascade],
    group_names: roots.map((group) => group.group_name),
    descendant_names: [...cascade].map((id) => byId.get(id)!.group_name),
    member_names: [],
  };
}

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
  previewGroupsDeletion,
}));

function renderModal(groupIds: number[], groups: Group[] = FLAT) {
  const onClose = vi.fn();
  const onDeleted = vi.fn();
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const view = render(
    <QueryClientProvider client={queryClient}>
      <GroupBatchDeleteModal
        open
        groupIds={groupIds}
        groups={groups}
        onClose={onClose}
        onDeleted={onDeleted}
      />
    </QueryClientProvider>
  );
  const rerenderWith = (nextIds: number[]) =>
    view.rerender(
      <QueryClientProvider client={queryClient}>
        <GroupBatchDeleteModal
          open
          groupIds={nextIds}
          groups={groups}
          onClose={onClose}
          onDeleted={onDeleted}
        />
      </QueryClientProvider>
    );
  return { onClose, onDeleted, rerenderWith };
}

function deleteButton(): HTMLElement {
  return screen.getByRole("button", { name: "common.delete" });
}

/** The preview settles → the delete button leaves its loading gate. */
async function awaitPreviewSettled() {
  await waitFor(() => expect(deleteButton()).not.toBeDisabled());
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.spyOn(message, "success").mockImplementation(() => undefined as never);
  vi.spyOn(message, "error").mockImplementation(() => undefined as never);
  vi.spyOn(message, "info").mockImplementation(() => undefined as never);
  batchDeleteGroups.mockResolvedValue({
    deleted_group_ids: [7, 8, 9],
    deleted_count: 3,
    unbound_member_count: 6,
    requested_count: 1,
  });
  previewGroupsDeletion.mockImplementation(async (ids: number[]) =>
    previewFor(ids)
  );
});

describe("batch delete of a selection with a subtree", () => {
  it("states selected groups, child groups and member bindings, and gates delete behind a checkbox", async () => {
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
    expect(previewGroupsDeletion).toHaveBeenCalledWith([ROOT.group_id]);

    // The old two-paragraph error alert is gone.
    expect(
      screen.queryByText(/batchDeleteCascadeWarning|batchDeleteFootnote/)
    ).toBeNull();

    // The same gate as the single-group cascade: locked until the preview
    // settles and the box is ticked.
    expect(deleteButton()).toBeDisabled();
    expect(screen.getByRole("checkbox")).toBeDisabled();
    await waitFor(() => expect(screen.getByRole("checkbox")).toBeEnabled());
    fireEvent.click(
      screen.getByRole("checkbox", { name: confirmLabel(1, 2, 6) })
    );
    expect(deleteButton()).toBeEnabled();
  });

  it("counts the union of the subtrees without counting a nested selection twice", async () => {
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
    await waitFor(() =>
      expect(
        screen.getByRole("checkbox", { name: confirmLabel(2, 1, 6) })
      ).toBeEnabled()
    );
  });

  it("deletes through the batch endpoint after a matching pre-execution recheck", async () => {
    const { onClose, onDeleted } = renderModal([ROOT.group_id, LEAF.group_id]);
    await waitFor(() =>
      expect(
        screen.getByRole("checkbox", { name: confirmLabel(2, 2, 7) })
      ).toBeEnabled()
    );
    fireEvent.click(
      screen.getByRole("checkbox", { name: confirmLabel(2, 2, 7) })
    );

    fireEvent.click(deleteButton());

    await waitFor(() =>
      expect(batchDeleteGroups).toHaveBeenCalledWith(
        [ROOT.group_id, LEAF.group_id],
        expect.objectContaining({
          expectedMemberBindingCount: expect.any(Number),
        })
      )
    );
    // The preview was read twice: on open and immediately before executing.
    expect(previewGroupsDeletion).toHaveBeenCalledTimes(2);
    expect(message.info).not.toHaveBeenCalled();
    expect(message.success).toHaveBeenLastCalledWith(
      tr("batchDeleteDone", { count: 3 })
    );
    expect(onDeleted).toHaveBeenCalled();
    expect(onClose).toHaveBeenCalled();
  });

  it("lets the authoritative preview override a stale local estimate", async () => {
    // The loaded tree knows only the root: locally 0 descendants, 2 bindings.
    // The server sees the whole subtree (2 descendants, 6 bindings).
    renderModal([ROOT.group_id], [ROOT]);

    await screen.findByText(confirmLabel(1, 2, 6));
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
  });
});

describe("pre-execution recheck closes the confirm-to-delete window", () => {
  it("updates the summary, resets the check and does not delete when the impact changed", async () => {
    renderModal([ROOT.group_id]);
    await waitFor(() =>
      expect(
        screen.getByRole("checkbox", { name: confirmLabel(1, 2, 6) })
      ).toBeEnabled()
    );
    fireEvent.click(
      screen.getByRole("checkbox", { name: confirmLabel(1, 2, 6) })
    );
    expect(deleteButton()).toBeEnabled();

    // Someone added a child group and a binding after the confirmation.
    previewGroupsDeletion.mockImplementation(async (ids: number[]) => ({
      ...previewFor(ids),
      descendant_count: 3,
      member_binding_count: 7,
    }));
    fireEvent.click(deleteButton());

    await screen.findByText(tr("cascadeImpactChildrenCount", { count: 3 }));
    expect(batchDeleteGroups).not.toHaveBeenCalled();
    expect(message.info).toHaveBeenCalledWith(tr("deleteImpactChanged"));
    expect(
      screen.getByText(tr("cascadeImpactMembersCount", { count: 7 }))
    ).toBeInTheDocument();
    expect(screen.getByRole("checkbox")).not.toBeChecked();
    expect(deleteButton()).toBeDisabled();

    // Confirming the new scope deletes after a matching recheck.
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(deleteButton());
    await waitFor(() =>
      expect(batchDeleteGroups).toHaveBeenCalledWith(
        [ROOT.group_id],
        expect.objectContaining({
          expectedMemberBindingCount: expect.any(Number),
        })
      )
    );
  });

  it("does not delete when the recheck itself fails", async () => {
    renderModal([ROOT.group_id]);
    await waitFor(() =>
      expect(
        screen.getByRole("checkbox", { name: confirmLabel(1, 2, 6) })
      ).toBeEnabled()
    );
    fireEvent.click(
      screen.getByRole("checkbox", { name: confirmLabel(1, 2, 6) })
    );

    // The open preview succeeded; the pre-execution recheck fails.
    previewGroupsDeletion.mockRejectedValueOnce(new Error("network down"));
    fireEvent.click(deleteButton());

    await waitFor(() =>
      expect(message.error).toHaveBeenCalledWith(
        tr("deleteImpactRecheckFailed")
      )
    );
    expect(batchDeleteGroups).not.toHaveBeenCalled();
    expect(deleteButton()).toBeEnabled();
  });
});

describe("equal-count scope changes and server-side scope conflicts", () => {
  it("does not delete when the counts match but the group ID set changed", async () => {
    renderModal([ROOT.group_id]);
    await waitFor(() =>
      expect(
        screen.getByRole("checkbox", { name: confirmLabel(1, 2, 6) })
      ).toBeEnabled()
    );
    fireEvent.click(
      screen.getByRole("checkbox", { name: confirmLabel(1, 2, 6) })
    );
    expect(deleteButton()).toBeEnabled();

    // An empty child swapped for another: identical counts, different set.
    previewGroupsDeletion.mockImplementation(async (ids: number[]) => ({
      ...previewFor(ids),
      group_ids: [ROOT.group_id, CHILD.group_id, 999],
    }));
    fireEvent.click(deleteButton());

    await waitFor(() =>
      expect(message.info).toHaveBeenCalledWith(tr("deleteImpactChanged"))
    );
    expect(batchDeleteGroups).not.toHaveBeenCalled();
    expect(screen.getByRole("checkbox")).not.toBeChecked();
    expect(deleteButton()).toBeDisabled();
  });

  it("passes the confirmed group IDs and binding count to the batch delete", async () => {
    renderModal([ROOT.group_id]);
    await waitFor(() =>
      expect(
        screen.getByRole("checkbox", { name: confirmLabel(1, 2, 6) })
      ).toBeEnabled()
    );
    fireEvent.click(
      screen.getByRole("checkbox", { name: confirmLabel(1, 2, 6) })
    );

    fireEvent.click(deleteButton());

    await waitFor(() =>
      expect(batchDeleteGroups).toHaveBeenCalledWith([ROOT.group_id], {
        expectedGroupIds: [ROOT.group_id, CHILD.group_id, GRANDCHILD.group_id],
        expectedMemberBindingCount: 6,
      })
    );
  });

  it("refreshes and re-confirms in place when the server reports SCOPE_CHANGED", async () => {
    const { onClose } = renderModal([ROOT.group_id]);
    await waitFor(() =>
      expect(
        screen.getByRole("checkbox", { name: confirmLabel(1, 2, 6) })
      ).toBeEnabled()
    );
    fireEvent.click(
      screen.getByRole("checkbox", { name: confirmLabel(1, 2, 6) })
    );

    batchDeleteGroups.mockRejectedValueOnce(
      new GroupDeleteScopeChangedError("scope changed", [ROOT.group_id], 6)
    );
    fireEvent.click(deleteButton());

    await waitFor(() =>
      expect(message.info).toHaveBeenCalledWith(tr("deleteImpactChanged"))
    );
    expect(message.error).not.toHaveBeenCalled();
    expect(screen.getByRole("checkbox")).not.toBeChecked();
    expect(onClose).not.toHaveBeenCalled();
    // Open + pre-execution recheck + the post-conflict refetch.
    await waitFor(() => expect(previewGroupsDeletion).toHaveBeenCalledTimes(3));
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
    // Even the empty selection waits for the server's confirmation.
    expect(deleteButton()).toBeDisabled();
    await awaitPreviewSettled();

    fireEvent.click(deleteButton());

    await waitFor(() =>
      expect(batchDeleteGroups).toHaveBeenCalledWith(
        [EMPTY.group_id],
        expect.objectContaining({
          expectedMemberBindingCount: expect.any(Number),
        })
      )
    );
    expect(previewGroupsDeletion).toHaveBeenCalledTimes(2);
    expect(onDeleted).toHaveBeenCalled();
    expect(onClose).toHaveBeenCalled();
  });

  it("keeps delete disabled for an empty selection", () => {
    renderModal([]);

    expect(deleteButton()).toBeDisabled();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(previewGroupsDeletion).not.toHaveBeenCalled();
    fireEvent.click(deleteButton());
    expect(batchDeleteGroups).not.toHaveBeenCalled();
  });
});

describe("batch delete of a selection without child groups", () => {
  it("shows only the member row and a checkbox that names just the bindings", async () => {
    renderModal([LEAF.group_id]);

    expect(screen.queryByText(tr("cascadeImpactChildrenLabel"))).toBeNull();
    expect(
      screen.getByText(tr("cascadeImpactMembersCount", { count: 1 }))
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(
        screen.getByRole("checkbox", { name: confirmLabel(1, 0, 1) })
      ).toBeEnabled()
    );
    expect(deleteButton()).toBeDisabled();
  });
});

describe("batch delete of a long selection", () => {
  it("lists eight names and counts the rest", async () => {
    const many: Group[] = Array.from({ length: 10 }, (_, index) => ({
      group_id: 100 + index,
      group_name: `组${index + 1}`,
      parent_group_id: null,
      group_path: `/${100 + index}/`,
      user_count: 0,
    }));
    previewGroupsDeletion.mockImplementation(async (ids: number[]) =>
      previewFor(ids, many)
    );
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
    await awaitPreviewSettled();
  });
});

describe("preview failure and selection changes", () => {
  it("falls back to the local estimate with a note when the preview fails", async () => {
    previewGroupsDeletion.mockRejectedValue(new Error("network down"));
    renderModal([ROOT.group_id]);

    // The local union stands in and the failure is stated, not toasted.
    expect(
      screen.getByText(tr("cascadeImpactMembersCount", { count: 6 }))
    ).toBeInTheDocument();
    expect(
      await screen.findByText(tr("deleteImpactPreviewFailed"))
    ).toBeInTheDocument();
    expect(message.error).not.toHaveBeenCalled();
    await waitFor(() =>
      expect(
        screen.getByRole("checkbox", { name: confirmLabel(1, 2, 6) })
      ).toBeEnabled()
    );
    fireEvent.click(
      screen.getByRole("checkbox", { name: confirmLabel(1, 2, 6) })
    );
    expect(deleteButton()).toBeEnabled();
  });

  it("resets the check when the selection changes", async () => {
    const { rerenderWith } = renderModal([ROOT.group_id]);
    await waitFor(() =>
      expect(
        screen.getByRole("checkbox", { name: confirmLabel(1, 2, 6) })
      ).toBeEnabled()
    );
    fireEvent.click(
      screen.getByRole("checkbox", { name: confirmLabel(1, 2, 6) })
    );
    expect(deleteButton()).toBeEnabled();

    // A new selection is a new scope: the old confirmation does not carry
    // over, and the new preview is fetched for the sorted new IDs.
    rerenderWith([ROOT.group_id, LEAF.group_id]);
    await screen.findByText(confirmLabel(2, 2, 7));
    expect(screen.getByRole("checkbox")).not.toBeChecked();
    expect(deleteButton()).toBeDisabled();
    expect(previewGroupsDeletion).toHaveBeenCalledWith([
      ROOT.group_id,
      LEAF.group_id,
    ]);
  });
});
