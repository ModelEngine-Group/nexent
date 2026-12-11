// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { RuleObject } from "antd/es/form";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import GroupCreateDrawer from "@/app/resource-manage/components/resources/group-tree/GroupCreateDrawer";
import GroupEditModal from "@/app/resource-manage/components/resources/group-tree/GroupEditModal";
import {
  GROUP_NAME_MAX_LENGTH,
  groupNameRules,
  trimGroupName,
} from "@/hooks/group/groupNameRules";

const { createGroup, updateGroup } = vi.hoisted(() => ({
  createGroup: vi.fn(),
  updateGroup: vi.fn(),
}));

// The key plus its interpolation values, so a message can be checked for the
// limit it names.
const translation = (key: string, options?: Record<string, unknown>) =>
  options ? `${key}${JSON.stringify(options)}` : key;

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: translation }),
}));
vi.mock("@/hooks/user/useUserList", () => ({
  useUserList: () => ({ data: { users: [], total: 0 }, isLoading: false }),
}));
// The parent-group picker of the drawer reads the signed-in user for the tree.
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({
    user: { id: "admin-a", tenantId: "tenant", roles: ["ADMIN"] },
  }),
}));
vi.mock("@/services/groupService", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/groupService")>()),
  createGroup,
  updateGroup,
}));

/** Run the form rule against one value and return the message it rejects with, if any. */
async function rejection(value: unknown): Promise<string | null> {
  const rule = groupNameRules(translation as never)[0] as RuleObject;
  try {
    await rule.validator?.({} as never, value, () => undefined);
  } catch (error) {
    return (error as Error).message;
  }
  return null;
}

describe("group name rule", () => {
  it.each([
    ["", "tenantResources.groups.enterName"],
    ["   ", "tenantResources.groups.enterName"],
    [undefined, "tenantResources.groups.enterName"],
    [
      "x".repeat(GROUP_NAME_MAX_LENGTH + 1),
      'tenantResources.groups.nameTooLong{"max":100}',
    ],
    ["R&D/EMEA", "tenantResources.groups.nameHasSeparator"],
    ["/Sales", "tenantResources.groups.nameHasSeparator"],
  ])(
    "rejects %j with the message of the rule it breaks",
    async (value, message) => {
      expect(await rejection(value)).toBe(message);
    }
  );

  it.each([
    ["Sales"],
    ["  Sales  "],
    ["R&D EMEA"],
    ["研发部"],
    ["x".repeat(GROUP_NAME_MAX_LENGTH)],
    [`  ${"x".repeat(GROUP_NAME_MAX_LENGTH)}  `],
  ])(
    "accepts %j, which the backend stores as the trimmed name",
    async (value) => {
      expect(await rejection(value)).toBeNull();
      expect(trimGroupName(value).length).toBeLessThanOrEqual(
        GROUP_NAME_MAX_LENGTH
      );
    }
  );

  it("measures the name after trimming, as the backend does", async () => {
    // One character too long before trimming, exactly at the limit after it.
    expect(await rejection(` ${"x".repeat(GROUP_NAME_MAX_LENGTH + 1)} `)).toBe(
      'tenantResources.groups.nameTooLong{"max":100}'
    );
  });
});

const NAME_FIELD = "tenantResources.groups.enterName";
const NEXT = "tenantResources.groups.nextStep";

/**
 * Render a form that is drawn in a portal (a drawer or a modal). Its fields
 * are therefore looked up in the document, not in the render container.
 */
function renderPortal(ui: React.ReactElement) {
  return render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      {ui}
    </QueryClientProvider>
  );
}

function formError(): Promise<HTMLElement | null> {
  return waitFor(() => {
    const error = document.querySelector<HTMLElement>(
      ".ant-form-item-explain-error"
    );
    if (!error) throw new Error("The form shows no error");
    return error;
  });
}

async function submitName(name: string) {
  fireEvent.change(screen.getByPlaceholderText(NAME_FIELD), {
    target: { value: name },
  });
  fireEvent.click(screen.getByRole("button", { name: NEXT }));
}

beforeEach(() => {
  vi.clearAllMocks();
  createGroup.mockResolvedValue({ group_id: 12, group_name: "Sales" });
  updateGroup.mockResolvedValue(undefined);
});

describe("creating a group", () => {
  it.each([
    ["   ", "tenantResources.groups.enterName"],
    [
      "x".repeat(GROUP_NAME_MAX_LENGTH + 1),
      'tenantResources.groups.nameTooLong{"max":100}',
    ],
    ["R&D/EMEA", "tenantResources.groups.nameHasSeparator"],
  ])(
    "keeps the name %j from being sent and names the rule it breaks",
    async (name, message) => {
      renderPortal(
        <GroupCreateDrawer
          open
          tenantId="tenant"
          parentGroupId={null}
          groups={[]}
          onClose={vi.fn()}
          onCreated={vi.fn()}
        />
      );

      await submitName(name);

      expect(await formError()).toHaveTextContent(message);
      // The drawer never reaches the second step, so nothing can be created.
      expect(
        screen.queryByRole("button", {
          name: "tenantResources.groups.createGroup",
        })
      ).toBeNull();
      expect(createGroup).not.toHaveBeenCalled();
    }
  );

  it("sends the name without surrounding whitespace", async () => {
    renderPortal(
      <GroupCreateDrawer
        open
        tenantId="tenant"
        parentGroupId={null}
        groups={[]}
        onClose={vi.fn()}
        onCreated={vi.fn()}
      />
    );

    await submitName("  Sales  ");
    fireEvent.click(
      await screen.findByRole("button", {
        name: "tenantResources.groups.createGroup",
      })
    );

    await waitFor(() =>
      expect(createGroup).toHaveBeenCalledWith(
        "tenant",
        expect.objectContaining({ group_name: "Sales", parent_group_id: null })
      )
    );
  });
});

describe("renaming a group", () => {
  const GROUP = {
    group_id: 7,
    group_name: "Before",
    group_description: "",
    parent_group_id: null,
    group_path: "/7/",
  };

  it.each([
    ["   ", "tenantResources.groups.enterName"],
    [
      "x".repeat(GROUP_NAME_MAX_LENGTH + 1),
      'tenantResources.groups.nameTooLong{"max":100}',
    ],
    ["R&D/EMEA", "tenantResources.groups.nameHasSeparator"],
  ])(
    "keeps the name %j from being sent and names the rule it breaks",
    async (name, message) => {
      renderPortal(
        <GroupEditModal group={GROUP} onClose={vi.fn()} onUpdated={vi.fn()} />
      );

      fireEvent.change(await screen.findByDisplayValue("Before"), {
        target: { value: name },
      });
      fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));

      expect(await formError()).toHaveTextContent(message);
      expect(updateGroup).not.toHaveBeenCalled();
    }
  );

  it("sends the name without surrounding whitespace", async () => {
    renderPortal(
      <GroupEditModal group={GROUP} onClose={vi.fn()} onUpdated={vi.fn()} />
    );

    fireEvent.change(await screen.findByDisplayValue("Before"), {
      target: { value: "  After  " },
    });
    fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));

    await waitFor(() =>
      expect(updateGroup).toHaveBeenCalledWith(
        7,
        expect.objectContaining({ group_name: "After" })
      )
    );
  });
});
