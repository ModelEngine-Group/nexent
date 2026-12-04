// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App } from "antd";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { render } from "./resourceDrawerTestUtils";
import ResourceTagAssignmentModal from "@/components/tag/ResourceTagAssignmentModal";
import { tagManagementApi } from "@/services/tagManagementService";
import type { TagAssignment, TagDefinition } from "@/types/tagManagement";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, fallback?: string) => fallback ?? key,
  }),
}));
vi.mock("@/services/tagManagementService", () => ({
  tagManagementApi: { getAssignments: vi.fn(), replaceAssignments: vi.fn() },
}));

it("confirms a draft tag selection locally before a resource exists", async () => {
  vi.clearAllMocks();
  const user = userEvent.setup();
  const onConfirmSelection = vi.fn();
  const onClose = vi.fn();
  const definition = {
    definition_id: 8,
    definition_key: "chart",
    definition_name: "Chart",
    selection_mode: "no_value",
    status: "active",
    values: [{ value_id: 9, display_value: "Chart", status: "active" }],
  } as TagDefinition;

  render(
    <App>
      <ResourceTagAssignmentModal
        open
        resourceType="mcp_service"
        resourceId=""
        definitions={[definition]}
        canEdit
        onClose={onClose}
        onConfirmSelection={onConfirmSelection}
      />
    </App>
  );
  await user.click(screen.getByRole("button", { name: /Chart/ }));
  await user.click(screen.getByRole("button", { name: "common.confirm" }));
  expect(onConfirmSelection).toHaveBeenCalledWith({ 8: [9] });
  expect(onClose).toHaveBeenCalledOnce();
  expect(tagManagementApi.getAssignments).not.toHaveBeenCalled();
  expect(tagManagementApi.replaceAssignments).not.toHaveBeenCalled();
});

it("saves assignments through the reachable editor and disables readonly tag inputs", async () => {
  const user = userEvent.setup();
  const onSaved = vi.fn();
  const onClose = vi.fn();
  const definition = {
    definition_id: 8,
    definition_key: "department",
    definition_name: "Department",
    selection_mode: "multi_select",
    status: "active",
    values: [{ value_id: 9, display_value: "Finance", status: "active" }],
  } as TagDefinition;
  let assignments: TagAssignment["assignments"] = [];
  vi.mocked(tagManagementApi.getAssignments).mockImplementation(
    async (_, id) => ({
      resource_type: "knowledge_base",
      resource_id: id,
      assignment_count: assignments.length,
      assignment_capacity: 100,
      assignments: id === "kb-index" ? assignments : [],
    })
  );
  vi.mocked(tagManagementApi.replaceAssignments).mockImplementation(
    async () => {
      assignments = [
        {
          definition_id: 8,
          definition_key: "department",
          definition_name: "Department",
          selection_mode: "multi_select",
          value_id: 9,
          display_value: "Finance",
          value_status: "active",
        },
      ];
      return {
        resource_type: "knowledge_base",
        resource_id: "kb-index",
        assignment_count: 1,
        assignment_capacity: 100,
        assignments,
      };
    }
  );
  const view = render(
    <App>
      <ResourceTagAssignmentModal
        open
        resourceType="knowledge_base"
        resourceId="kb-index"
        definitions={[definition]}
        canEdit
        onClose={onClose}
        onSaved={onSaved}
      />
    </App>
  );
  await waitFor(() =>
    expect(
      screen
        .getAllByRole("combobox")
        .some((input) => !input.hasAttribute("disabled"))
    ).toBe(true)
  );
  const input = screen
    .getAllByRole("combobox")
    .filter((element) => !element.hasAttribute("disabled"))
    .at(-1)!;
  await user.click(input);
  await user.click(
    screen.getByText("Finance", { selector: ".ant-select-item-option-content" })
  );
  expect(tagManagementApi.replaceAssignments).not.toHaveBeenCalled();
  await user.click(
    screen.getByRole("button", { name: "tagManagement.action.save" })
  );
  await waitFor(() =>
    expect(tagManagementApi.replaceAssignments).toHaveBeenCalledWith(
      "knowledge_base",
      "kb-index",
      { value_ids: [9] },
      expect.any(Object)
    )
  );
  await waitFor(() => expect(onSaved).toHaveBeenCalledOnce());
  expect(onSaved).toHaveBeenCalledWith(
    expect.objectContaining({
      resource_id: "kb-index",
      assignments: [
        expect.objectContaining({ value_id: 9, display_value: "Finance" }),
      ],
    })
  );
  expect(onClose).toHaveBeenCalledOnce();

  view.rerender(
    <App>
      <ResourceTagAssignmentModal
        open
        resourceType="knowledge_base"
        resourceId="readonly"
        definitions={[definition]}
        canEdit={false}
        onClose={onClose}
        onSaved={onSaved}
      />
    </App>
  );
  await waitFor(() =>
    expect(tagManagementApi.getAssignments).toHaveBeenLastCalledWith(
      "knowledge_base",
      "readonly",
      expect.any(Object)
    )
  );
  expect(screen.getByRole("combobox")).toBeDisabled();
  expect(tagManagementApi.replaceAssignments).toHaveBeenCalledOnce();
});

it("shows a document tag load failure and enables saving after retry", async () => {
  const user = userEvent.setup();
  vi.mocked(tagManagementApi.getAssignments)
    .mockRejectedValueOnce(new Error("Request failed"))
    .mockResolvedValueOnce({
      resource_type: "knowledge_document",
      resource_id: "document-id",
      assignment_count: 0,
      assignment_capacity: 100,
      assignments: [],
    });

  render(
    <App>
      <ResourceTagAssignmentModal
        open
        resourceType="knowledge_document"
        resourceId="uploads/file.txt"
        provider="local"
        knowledgeBaseId="kb-retry"
        definitions={[]}
        canEdit
        onClose={vi.fn()}
      />
    </App>
  );

  const save = screen.getByRole("button", {
    name: "tagManagement.action.save",
  });
  const retry = await screen.findByRole("button", {
    name: "repository.common.retry",
  });
  expect(
    screen.getByText("tagManagement.message.assignmentsLoadFailed")
  ).toBeInTheDocument();
  expect(save).toBeDisabled();
  await user.click(retry);
  await waitFor(() => expect(save).toBeEnabled());
  expect(retry).not.toBeInTheDocument();
});
