// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { message } from "antd";
import { beforeEach, describe, expect, it, vi } from "vitest";
import GroupDeleteModal from "@/app/resource-manage/components/resources/group-tree/GroupDeleteModal";
import {
  GroupDeleteRejectionError,
  GroupDeleteScopeChangedError,
  type Group,
  type GroupDeleteImpact,
} from "@/services/groupService";

const { deleteGroup, batchDeleteGroups, previewGroupsDeletion } = vi.hoisted(
  () => ({
    deleteGroup: vi.fn(),
    batchDeleteGroups: vi.fn(),
    previewGroupsDeletion: vi.fn(),
  })
);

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

// The server's member-name sample for the viewed group's subtree.
const VIEWED_MEMBER_NAMES = ["Zhang Wei", "Li Na", "Wang Fang"];

/** The authoritative preview the server would return for one root. */
function previewFor(
  rootId: number,
  flat: Group[],
  memberNames: string[] = []
): GroupDeleteImpact {
  const byId = new Map(flat.map((group) => [group.group_id, group]));
  const descendants: Group[] = [];
  const walk = (id: number) => {
    for (const group of flat) {
      if (group.parent_group_id === id) {
        descendants.push(group);
        walk(group.group_id);
      }
    }
  };
  walk(rootId);
  const covered = [byId.get(rootId)!, ...descendants];
  return {
    selected_count: 1,
    descendant_count: descendants.length,
    member_binding_count: covered.reduce(
      (sum, group) => sum + (group.user_count ?? 0),
      0
    ),
    group_ids: [rootId, ...descendants.map((group) => group.group_id)],
    group_names: [byId.get(rootId)!.group_name],
    descendant_names: descendants.map((group) => group.group_name),
    member_names: memberNames,
  };
}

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
  previewGroupsDeletion,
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

/** The preview settles → the checkbox unlocks; the sync point of every flow. */
async function awaitPreviewSettled() {
  await waitFor(() => expect(screen.getByRole("checkbox")).toBeEnabled());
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
    previewFor(ids[0], FLAT, VIEWED_MEMBER_NAMES)
  );
});

describe("non-empty group opens on the cascade confirm", () => {
  it("states the impact up front without any delete attempt", async () => {
    renderModal();

    // The summary is there on open: the local placeholder already shows the
    // tree's numbers, and the authoritative preview confirms them.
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
    expect(previewGroupsDeletion).toHaveBeenCalledWith([VIEWED.group_id]);

    // The server's member-name sample completes the member row; the tail
    // counts the remaining bindings (6 total - 3 named).
    expect(
      await screen.findByText(
        VIEWED_MEMBER_NAMES.join(SEPARATOR) +
          tr("cascadeImpactBindingsMore", { count: 3 })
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

  it("cascades through the batch endpoint after a matching pre-execution recheck", async () => {
    const { onClose, onDeleted } = renderModal();
    await awaitPreviewSettled();
    fireEvent.click(
      screen.getByRole("checkbox", {
        name: tr("cascadeConfirmCheckbox", { descendants: 2, members: 6 }),
      })
    );

    fireEvent.click(cascadeButton());

    await waitFor(() =>
      expect(batchDeleteGroups).toHaveBeenCalledWith(
        [VIEWED.group_id],
        expect.objectContaining({
          expectedMemberBindingCount: expect.any(Number),
        })
      )
    );
    // The preview was read twice: on open and immediately before executing.
    expect(previewGroupsDeletion).toHaveBeenCalledTimes(2);
    expect(message.info).not.toHaveBeenCalled();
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
    previewGroupsDeletion.mockImplementation(async () =>
      previewFor(MEMBER_ONLY.group_id, [MEMBER_ONLY], ["Zhang Wei"])
    );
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

    // The checkbox only speaks about what is actually affected.
    expect(
      screen.getByRole("checkbox", {
        name: tr("cascadeConfirmCheckboxMembersOnly", { count: 1 }),
      })
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "common.delete" })).toBeNull();
    await awaitPreviewSettled();
    expect(cascadeButton()).toBeDisabled();
    expect(deleteGroup).not.toHaveBeenCalled();
  });

  it("shows only the child row when nothing in the subtree has members", async () => {
    previewGroupsDeletion.mockImplementation(async () =>
      previewFor(CHILDREN_ONLY.group_id, [CHILDREN_ONLY, EMPTY_CHILD])
    );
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
    await awaitPreviewSettled();
    expect(cascadeButton()).toBeDisabled();
    expect(deleteGroup).not.toHaveBeenCalled();
  });

  it("lists at most five sampled members and folds the rest into a binding tail", async () => {
    const big: Group = {
      group_id: 14,
      group_name: "大组",
      parent_group_id: null,
      group_path: "/14/",
      user_count: 8,
    };
    const names = Array.from({ length: 5 }, (_, index) => `User ${index}`);
    previewGroupsDeletion.mockImplementation(async () =>
      previewFor(big.group_id, [big], names)
    );
    renderModal(big, [big]);

    expect(
      screen.getByText(tr("cascadeImpactMembersCount", { count: 8 }))
    ).toBeInTheDocument();
    expect(
      await screen.findByText(
        names.join(SEPARATOR) + tr("cascadeImpactBindingsMore", { count: 3 })
      )
    ).toBeInTheDocument();
    expect(
      screen.getByRole("checkbox", {
        name: tr("cascadeConfirmCheckboxMembersOnly", { count: 8 }),
      })
    ).toBeInTheDocument();
  });

  it("falls back to the local estimate with a note when the preview fails", async () => {
    previewGroupsDeletion.mockRejectedValue(new Error("network down"));
    renderModal(MEMBER_ONLY, [MEMBER_ONLY]);

    // The local count stands in, the failure is silent but stated, and the
    // checkbox still gates the cascade on the fallback numbers.
    expect(
      screen.getByText(tr("cascadeImpactMembersCount", { count: 1 }))
    ).toBeInTheDocument();
    expect(
      await screen.findByText(tr("deleteImpactPreviewFailed"))
    ).toBeInTheDocument();
    expect(message.error).not.toHaveBeenCalled();
    expect(screen.queryByText("Zhang Wei")).toBeNull();
    await waitFor(() =>
      expect(
        screen.getByRole("checkbox", {
          name: tr("cascadeConfirmCheckboxMembersOnly", { count: 1 }),
        })
      ).toBeEnabled()
    );
    expect(cascadeButton()).toBeDisabled();
  });

  it("lets the authoritative preview override a stale local estimate", async () => {
    // The loaded tree knows only the root: locally 0 descendants and 2
    // bindings. The server sees the whole subtree (2 descendants, 6 bindings).
    renderModal(VIEWED, [VIEWED]);

    await screen.findByText(
      tr("cascadeConfirmCheckbox", { descendants: 2, members: 6 })
    );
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

  it("keeps both the checkbox and the cascade locked until the preview settles", async () => {
    let resolvePreview: (value: GroupDeleteImpact) => void = () => {};
    previewGroupsDeletion.mockImplementation(
      () =>
        new Promise<GroupDeleteImpact>((resolve) => {
          resolvePreview = resolve;
        })
    );
    renderModal();

    // Placeholder numbers are on screen, but nothing can be confirmed on them.
    expect(screen.getByRole("checkbox")).toBeDisabled();
    expect(cascadeButton()).toBeDisabled();

    resolvePreview(previewFor(VIEWED.group_id, FLAT, VIEWED_MEMBER_NAMES));
    await awaitPreviewSettled();
    expect(cascadeButton()).toBeDisabled(); // still gated by the checkbox
    fireEvent.click(screen.getByRole("checkbox"));
    expect(cascadeButton()).toBeEnabled();
  });
});

describe("pre-execution recheck closes the confirm-to-delete window", () => {
  it("updates the summary, resets the check and does not delete when the impact changed", async () => {
    renderModal();
    await awaitPreviewSettled();
    fireEvent.click(screen.getByRole("checkbox"));
    expect(cascadeButton()).toBeEnabled();

    // Someone added a child group and a binding after the confirmation.
    previewGroupsDeletion.mockImplementation(async () => ({
      ...previewFor(VIEWED.group_id, FLAT, VIEWED_MEMBER_NAMES),
      descendant_count: 3,
      member_binding_count: 7,
      descendant_names: [CHILD.group_name, GRANDCHILD.group_name, "新组"],
    }));
    fireEvent.click(cascadeButton());

    await screen.findByText(tr("cascadeImpactChildrenCount", { count: 3 }));
    expect(batchDeleteGroups).not.toHaveBeenCalled();
    expect(message.info).toHaveBeenCalledWith(tr("deleteImpactChanged"));
    expect(
      screen.getByText(tr("cascadeImpactMembersCount", { count: 7 }))
    ).toBeInTheDocument();
    // The checkbox reset: the new scope needs a fresh confirmation.
    expect(screen.getByRole("checkbox")).not.toBeChecked();
    expect(cascadeButton()).toBeDisabled();

    // Confirming the new scope deletes after a matching recheck.
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(cascadeButton());
    await waitFor(() =>
      expect(batchDeleteGroups).toHaveBeenCalledWith(
        [VIEWED.group_id],
        expect.objectContaining({
          expectedMemberBindingCount: expect.any(Number),
        })
      )
    );
  });

  it("does not delete when the recheck itself fails", async () => {
    renderModal();
    await awaitPreviewSettled();
    fireEvent.click(screen.getByRole("checkbox"));

    // The open preview succeeded; the pre-execution recheck fails.
    previewGroupsDeletion.mockRejectedValueOnce(new Error("network down"));
    fireEvent.click(cascadeButton());

    await waitFor(() =>
      expect(message.error).toHaveBeenCalledWith(
        tr("deleteImpactRecheckFailed")
      )
    );
    expect(batchDeleteGroups).not.toHaveBeenCalled();
    expect(deleteGroup).not.toHaveBeenCalled();
    // The dialog stays open on the last known numbers.
    expect(cascadeButton()).toBeEnabled();
  });
});

describe("equal-count scope changes and server-side scope conflicts", () => {
  it("does not delete when the counts match but the group ID set changed", async () => {
    renderModal();
    await awaitPreviewSettled();
    fireEvent.click(screen.getByRole("checkbox"));
    expect(cascadeButton()).toBeEnabled();

    // An empty child was moved out and another moved in: the descendant and
    // binding counts are identical, but the actual deletion set differs.
    previewGroupsDeletion.mockImplementation(async () => ({
      ...previewFor(VIEWED.group_id, FLAT, VIEWED_MEMBER_NAMES),
      group_ids: [VIEWED.group_id, CHILD.group_id, 999],
    }));
    fireEvent.click(cascadeButton());

    await waitFor(() =>
      expect(message.info).toHaveBeenCalledWith(tr("deleteImpactChanged"))
    );
    expect(batchDeleteGroups).not.toHaveBeenCalled();
    expect(screen.getByRole("checkbox")).not.toBeChecked();
    expect(cascadeButton()).toBeDisabled();
  });

  it("passes the confirmed group IDs and binding count to the cascade delete", async () => {
    renderModal();
    await awaitPreviewSettled();
    fireEvent.click(screen.getByRole("checkbox"));

    fireEvent.click(cascadeButton());

    await waitFor(() =>
      expect(batchDeleteGroups).toHaveBeenCalledWith([VIEWED.group_id], {
        expectedGroupIds: [
          VIEWED.group_id,
          CHILD.group_id,
          GRANDCHILD.group_id,
        ],
        expectedMemberBindingCount: 6,
      })
    );
  });

  it("refreshes and re-confirms in place when the server reports SCOPE_CHANGED", async () => {
    const { onClose } = renderModal();
    await awaitPreviewSettled();
    fireEvent.click(screen.getByRole("checkbox"));

    // The recheck matches, but the scope changed in the millisecond before the
    // locked delete: the server refuses with a structured conflict.
    batchDeleteGroups.mockRejectedValueOnce(
      new GroupDeleteScopeChangedError("scope changed", [VIEWED.group_id], 6)
    );
    fireEvent.click(cascadeButton());

    await waitFor(() =>
      expect(message.info).toHaveBeenCalledWith(tr("deleteImpactChanged"))
    );
    // A state update, not a failure: no error toast, the check is reset and the
    // preview is refetched so the administrator confirms the new scope.
    expect(message.error).not.toHaveBeenCalled();
    expect(screen.getByRole("checkbox")).not.toBeChecked();
    expect(onClose).not.toHaveBeenCalled();
    // Open + pre-execution recheck + the post-conflict refetch.
    await waitFor(() => expect(previewGroupsDeletion).toHaveBeenCalledTimes(3));
  });
});

describe("empty group keeps the plain confirm", () => {
  beforeEach(() => {
    previewGroupsDeletion.mockImplementation(async (ids: number[]) =>
      ids[0] === EMPTY.group_id
        ? previewFor(EMPTY.group_id, [EMPTY])
        : previewFor(ids[0], FLAT, VIEWED_MEMBER_NAMES)
    );
  });

  it("opens without summary or checkbox", async () => {
    deleteGroup.mockResolvedValue(undefined);
    renderModal(EMPTY, [EMPTY]);

    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.queryByText(tr("cascadeImpactCaption"))).toBeNull();
    expect(screen.queryByText(tr("cascadeImpactChildrenLabel"))).toBeNull();
    expect(screen.queryByText(tr("cascadeImpactMembersLabel"))).toBeNull();
    expect(
      screen.queryByRole("button", {
        name: "tenantResources.groups.cascadeDelete",
      })
    ).toBeNull();
    // The plain delete unlocks only once the server confirmed emptiness.
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "common.delete" })
      ).toBeEnabled()
    );
  });

  it("deletes through the single endpoint without a pre-execution recheck", async () => {
    deleteGroup.mockResolvedValue(undefined);
    const { onClose, onDeleted } = renderModal(EMPTY, [EMPTY]);
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "common.delete" })
      ).toBeEnabled()
    );

    clickDelete();

    await waitFor(() =>
      expect(deleteGroup).toHaveBeenCalledWith(EMPTY.group_id)
    );
    // The plain path trusts the server's locked emptiness check: the preview is
    // read once on open and never re-read before the single delete.
    expect(previewGroupsDeletion).toHaveBeenCalledTimes(1);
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

  it("deletes an empty group through the single endpoint even when the preview is unavailable", async () => {
    // The preview endpoint is down, but the local tree judges the group empty.
    // The plain delete must still reach the server, which checks emptiness
    // under the tenant lock — an unavailable preview must not block it forever.
    previewGroupsDeletion.mockRejectedValue(new Error("network down"));
    deleteGroup.mockResolvedValue(undefined);
    const { onClose, onDeleted } = renderModal(EMPTY, [EMPTY]);
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "common.delete" })
      ).toBeEnabled()
    );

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
  });

  it("switches in place to the cascade confirm when the backend rejects", async () => {
    // Someone filled the group after the dialog opened. The rejection's own
    // counts are DIRECT counts (1 child, 2 members); the authoritative
    // subtree preview the refetch returns is larger (2 descendants, 5
    // bindings) and is what the dialog must show.
    let filled = false;
    previewGroupsDeletion.mockImplementation(async (ids: number[]) => {
      if (ids[0] !== EMPTY.group_id) {
        return previewFor(ids[0], FLAT, VIEWED_MEMBER_NAMES);
      }
      return filled
        ? {
            ...previewFor(EMPTY.group_id, [EMPTY]),
            descendant_count: 2,
            member_binding_count: 5,
            descendant_names: ["子组一", "子组二"],
            member_names: ["Zhang Wei", "Li Na", "Wang Fang"],
          }
        : previewFor(EMPTY.group_id, [EMPTY]);
    });
    deleteGroup.mockImplementation(async () => {
      // The state change that causes the refusal happens after the matching
      // pre-execution recheck: the single delete is refused, and the dialog
      // must refetch the authoritative impact instead of using the payload.
      filled = true;
      throw new GroupDeleteRejectionError(
        "HAS_CHILDREN",
        "Group still has 1 child groups and 2 members",
        2,
        ["Zhang Wei", "Li Na", "Wang Fang"],
        1
      );
    });
    renderModal(EMPTY, [EMPTY]);
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "common.delete" })
      ).toBeEnabled()
    );

    clickDelete();

    // A state update, not a failure: no error toast, and the summary unfolds
    // with the server's subtree numbers — not the rejection's direct counts.
    expect(
      await screen.findByText(tr("cascadeImpactChildrenCount", { count: 2 }))
    ).toBeInTheDocument();
    expect(message.error).not.toHaveBeenCalled();
    expect(
      screen.getByText(tr("cascadeImpactMembersCount", { count: 5 }))
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        VIEWED_MEMBER_NAMES.join(SEPARATOR) +
          tr("cascadeImpactBindingsMore", { count: 2 })
      )
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "common.delete" })).toBeNull();
    await awaitPreviewSettled();
    expect(cascadeButton()).toBeDisabled();

    fireEvent.click(
      screen.getByRole("checkbox", {
        name: tr("cascadeConfirmCheckbox", { descendants: 2, members: 5 }),
      })
    );
    expect(cascadeButton()).toBeEnabled();

    fireEvent.click(cascadeButton());
    await waitFor(() =>
      expect(batchDeleteGroups).toHaveBeenCalledWith(
        [EMPTY.group_id],
        expect.objectContaining({
          expectedMemberBindingCount: expect.any(Number),
        })
      )
    );
  });

  it("refreshes a members-only rejection without growing a child row", async () => {
    let filled = false;
    previewGroupsDeletion.mockImplementation(async () =>
      filled
        ? {
            ...previewFor(EMPTY.group_id, [EMPTY]),
            member_binding_count: 2,
            member_names: ["A", "B"],
          }
        : previewFor(EMPTY.group_id, [EMPTY])
    );
    deleteGroup.mockImplementation(async () => {
      filled = true;
      throw new GroupDeleteRejectionError("HAS_MEMBERS", "rejected", 2, [
        "A",
        "B",
      ]);
    });
    renderModal(EMPTY, [EMPTY]);
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "common.delete" })
      ).toBeEnabled()
    );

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
    await awaitPreviewSettled();
    expect(cascadeButton()).toBeDisabled();
  });

  it("keeps a plain note when an old backend omits the new fields", async () => {
    deleteGroup.mockImplementation(async () => {
      // An old backend has no preview endpoint either: the post-rejection
      // refetch fails, so the loaded tree must state the blocker in prose.
      previewGroupsDeletion.mockRejectedValue(new Error("404"));
      throw new GroupDeleteRejectionError("HAS_CHILDREN", "rejected");
    });
    renderModal(EMPTY, [EMPTY]);
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "common.delete" })
      ).toBeEnabled()
    );

    clickDelete();

    expect(
      await screen.findByText(tr("cascadeImpactUnavailable"))
    ).toBeInTheDocument();
    expect(screen.queryByText(tr("cascadeImpactChildrenLabel"))).toBeNull();
    expect(screen.queryByText(tr("cascadeImpactMembersLabel"))).toBeNull();
    await waitFor(() => expect(screen.getByRole("checkbox")).toBeEnabled());
    expect(cascadeButton()).toBeDisabled();

    fireEvent.click(
      screen.getByRole("checkbox", {
        name: tr("cascadeConfirmCheckboxGeneric"),
      })
    );
    expect(cascadeButton()).toBeEnabled();
  });

  it("resets the rejection and the check when the viewed group changes", async () => {
    let filled = false;
    previewGroupsDeletion.mockImplementation(async (ids: number[]) => {
      if (ids[0] !== EMPTY.group_id) {
        return previewFor(ids[0], FLAT, VIEWED_MEMBER_NAMES);
      }
      return filled
        ? {
            ...previewFor(EMPTY.group_id, [EMPTY]),
            member_binding_count: 1,
            member_names: ["Zhang Wei"],
          }
        : previewFor(EMPTY.group_id, [EMPTY]);
    });
    deleteGroup.mockImplementation(async () => {
      filled = true;
      throw new GroupDeleteRejectionError(
        "HAS_MEMBERS",
        "rejected",
        1,
        ["Zhang Wei"],
        0
      );
    });
    const { rerenderWith } = renderModal(EMPTY, [EMPTY]);
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "common.delete" })
      ).toBeEnabled()
    );

    clickDelete();
    await screen.findByText(
      tr("cascadeConfirmCheckboxMembersOnly", { count: 1 })
    );
    await awaitPreviewSettled();
    fireEvent.click(
      screen.getByRole("checkbox", {
        name: tr("cascadeConfirmCheckboxMembersOnly", { count: 1 }),
      })
    );
    expect(cascadeButton()).toBeEnabled();

    // A new target starts fresh: its own impact, an unchecked box, and no
    // carried-over rejection.
    rerenderWith(VIEWED, FLAT);
    await screen.findByText(
      tr("cascadeConfirmCheckbox", { descendants: 2, members: 6 })
    );
    expect(
      screen.getByRole("checkbox", {
        name: tr("cascadeConfirmCheckbox", { descendants: 2, members: 6 }),
      })
    ).not.toBeChecked();
    expect(cascadeButton()).toBeDisabled();

    // Back to an empty target: the plain confirm returns, not the cascade.
    filled = false;
    rerenderWith(EMPTY, [EMPTY]);
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "common.delete" })
      ).toBeEnabled()
    );
    expect(screen.queryByRole("checkbox")).toBeNull();
  });
});
