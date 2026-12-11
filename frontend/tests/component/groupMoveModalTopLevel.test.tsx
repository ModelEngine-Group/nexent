// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import GroupMoveModal from "@/app/resource-manage/components/resources/group-tree/GroupMoveModal";
import { ApiError } from "@/services/api";
import type { Group } from "@/services/groupService";

const { moveGroup } = vi.hoisted(() => ({ moveGroup: vi.fn() }));

const GROUPS: Group[] = [
  {
    group_id: 2,
    group_name: "研发部",
    parent_group_id: null,
    group_path: "/2/",
  },
  {
    group_id: 5,
    group_name: "平台组",
    parent_group_id: 2,
    group_path: "/2/5/",
  },
  {
    group_id: 9,
    group_name: "测试组",
    parent_group_id: null,
    group_path: "/9/",
  },
];
const MOVED: Group = GROUPS[1];

const TOP_LEVEL = "tenantResources.groups.batchMoveToTopLevel";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/services/groupService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/groupService")>()),
  moveGroup,
}));
// The parent picker is replaced by a button that chooses a parent, so a test
// does not have to drive a tree select.
vi.mock("@/components/group/GroupTreeSelect", () => ({
  default: ({
    onChange,
    disabled,
  }: {
    onChange?: (value: unknown) => void;
    disabled?: boolean;
  }) => (
    <button type="button" disabled={disabled} onClick={() => onChange?.(9)}>
      pick-parent
    </button>
  ),
}));

function renderModal() {
  const onMoved = vi.fn();
  const onClose = vi.fn();
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <GroupMoveModal
        group={MOVED}
        groups={GROUPS}
        onClose={onClose}
        onMoved={onMoved}
      />
    </QueryClientProvider>
  );
  return { onMoved, onClose };
}

const okButton = () => screen.getByRole("button", { name: "common.confirm" });
const topLevelBox = () => screen.getByRole("checkbox", { name: TOP_LEVEL });

beforeEach(() => {
  vi.clearAllMocks();
  moveGroup.mockResolvedValue({
    group_id: 5,
    parent_group_id: null,
    group_path: "/5/",
    updated_count: 1,
  });
});

describe("moving one group to the top level", () => {
  it("keeps the dialog unusable until a destination is chosen", () => {
    renderModal();

    expect(okButton()).toBeDisabled();
    // "No parent selected" and "no parent wanted" are different states.
    expect(topLevelBox()).not.toBeChecked();
  });

  it("moves the group to the top level when the box is ticked", async () => {
    const { onMoved, onClose } = renderModal();

    fireEvent.click(topLevelBox());
    expect(okButton()).toBeEnabled();
    fireEvent.click(okButton());

    await waitFor(() =>
      expect(moveGroup).toHaveBeenCalledWith(MOVED.group_id, null)
    );
    expect(onMoved).toHaveBeenCalledWith(MOVED.group_id);
    expect(onClose).toHaveBeenCalled();
  });

  it("lets the box be cleared again, which returns to an unusable dialog", () => {
    renderModal();

    fireEvent.click(topLevelBox());
    fireEvent.click(topLevelBox());

    expect(okButton()).toBeDisabled();
    fireEvent.click(okButton());
    expect(moveGroup).not.toHaveBeenCalled();
  });

  it("prefers the top level over a parent that was picked before", async () => {
    renderModal();

    fireEvent.click(screen.getByRole("button", { name: "pick-parent" }));
    fireEvent.click(topLevelBox());
    // The picker is switched off while the top level is the destination.
    expect(screen.getByRole("button", { name: "pick-parent" })).toBeDisabled();
    fireEvent.click(okButton());

    await waitFor(() =>
      expect(moveGroup).toHaveBeenCalledWith(MOVED.group_id, null)
    );
  });

  it("keeps a move under a picked parent as it was", async () => {
    renderModal();

    fireEvent.click(screen.getByRole("button", { name: "pick-parent" }));
    expect(okButton()).toBeEnabled();
    fireEvent.click(okButton());

    await waitFor(() =>
      expect(moveGroup).toHaveBeenCalledWith(MOVED.group_id, 9)
    );
  });

  it("shows a rejection of the move inside the dialog and keeps it open", async () => {
    moveGroup.mockRejectedValue(
      new ApiError(400, "Move would exceed the 5-level limit")
    );
    const { onClose } = renderModal();
    fireEvent.click(topLevelBox());
    fireEvent.click(okButton());

    expect(
      await screen.findByText("Move would exceed the 5-level limit")
    ).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
  });
});
