// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App } from "antd";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { render } from "./resourceDrawerTestUtils";
import TagPicker from "@/components/tag/TagPicker";
import ResourceTagPicker from "@/components/tag/ResourceTagPicker";
import { TagManagementContext } from "@/hooks/tagManagementContext";
import { tagManagementApi } from "@/services/tagManagementService";
import type { TagAssignment, TagDefinition } from "@/types/tagManagement";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, fallback?: string) =>
      typeof fallback === "string" ? fallback : key,
  }),
}));

it("edits grouped tags in the anchored panel and keeps selections hidden by search", async () => {
  vi.clearAllMocks();
  const user = userEvent.setup();
  const docId = "uploads/file.txt";
  const definitions = [
    {
      definition_id: 8,
      definition_key: "document_type",
      definition_name: "Document type",
      selection_mode: "single_select",
      status: "active",
      values: [
        { value_id: 9, display_value: "Guide", status: "active" },
        { value_id: 10, display_value: "Reference", status: "active" },
      ],
    },
    {
      definition_id: 11,
      definition_key: "topic",
      definition_name: "Topic",
      selection_mode: "multi_select",
      status: "active",
      values: [
        { value_id: 12, display_value: "Finance", status: "active" },
        { value_id: 13, display_value: "Operations", status: "active" },
      ],
    },
    {
      definition_id: 14,
      definition_key: "featured",
      definition_name: "Featured",
      selection_mode: "no_value",
      status: "active",
      values: [{ value_id: 15, display_value: "Featured", status: "active" }],
    },
  ] as TagDefinition[];
  const snapshot = (ids: number[]): TagAssignment => ({
    resource_type: "knowledge_document",
    resource_id: docId,
    assignment_count: ids.length,
    assignment_capacity: 100,
    assignments: definitions.flatMap((definition) =>
      (definition.values ?? [])
        .filter(({ value_id }) => ids.includes(value_id))
        .map((value) => ({
          definition_id: definition.definition_id,
          definition_key: definition.definition_key,
          definition_name: definition.definition_name,
          selection_mode: definition.selection_mode,
          value_id: value.value_id,
          display_value: value.display_value,
          value_status: value.status,
        }))
    ),
  });
  vi.mocked(tagManagementApi.getAssignments).mockResolvedValueOnce(
    snapshot([9])
  );
  const replace = vi.mocked(tagManagementApi.replaceAssignments);
  replace.mockImplementation(async (_, __, { value_ids }) =>
    snapshot(value_ids)
  );
  const onSaved = vi.fn();
  const onClose = vi.fn();
  render(
    <App>
      <ResourceTagPicker
        open
        onClose={onClose}
        resourceType="knowledge_document"
        resourceId={docId}
        provider="local"
        knowledgeBaseId="kb-index"
        definitions={definitions}
        canEdit
        onSaved={onSaved}
        panelHeading={{
          title: "Document tags",
          description: "Tags for this document",
        }}
      />
    </App>
  );

  expect(screen.getByRole("dialog", { name: "Document tags" })).toBeVisible();
  const guide = await screen.findByRole("radio", { name: "Guide" });
  await waitFor(() => expect(guide).toBeChecked());
  await user.click(screen.getByRole("radio", { name: "Reference" }));
  await waitFor(() => expect(onSaved).toHaveBeenCalledWith(snapshot([10])));
  await user.click(screen.getByRole("checkbox", { name: "Featured" }));
  await waitFor(() => expect(onSaved).toHaveBeenCalledWith(snapshot([10, 15])));
  await user.click(screen.getByRole("button", { name: "Topic" }));
  await user.click(screen.getByRole("checkbox", { name: "Finance" }));
  await waitFor(() =>
    expect(onSaved).toHaveBeenCalledWith(snapshot([10, 12, 15]))
  );
  const search = screen.getByRole("textbox", {
    name: "tagManagement.groupedFilter.search",
  });
  await user.type(search, "Operations{Enter}");
  expect(screen.getByRole("checkbox", { name: "Operations" })).toBeChecked();
  expect(
    screen.queryByRole("checkbox", { name: "Finance" })
  ).not.toBeInTheDocument();
  await waitFor(() =>
    expect(replace).toHaveBeenLastCalledWith(
      "knowledge_document",
      docId,
      { value_ids: [10, 12, 13, 15] },
      { provider: "local", knowledgeBaseId: "kb-index" }
    )
  );
  expect(onSaved).toHaveBeenCalledWith(snapshot([10, 12, 13, 15]));
  expect(onClose).not.toHaveBeenCalled();
  expect(
    screen.queryByRole("button", { name: "tagManagement.action.save" })
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", {
      name: "tagManagement.action.manageDefinitions",
    })
  ).not.toBeInTheDocument();
  replace.mockRejectedValueOnce(new Error("Could not update tags"));
  const operations = screen.getByRole("checkbox", { name: "Operations" });
  await user.click(operations);
  await screen.findByText("Could not update tags");
  expect(operations).toBeChecked();
  const clear = screen.getByRole("button", {
    name: "tagManagement.assignmentPanel.clear",
  });
  await user.click(clear);
  await waitFor(() => expect(onSaved).toHaveBeenCalledWith(snapshot([])));
  expect(operations).not.toBeChecked();
});
vi.mock("@/services/tagManagementService", () => ({
  tagManagementApi: { getAssignments: vi.fn(), replaceAssignments: vi.fn() },
}));

// The backend generates "custom_" + uuid4().hex for UI-created definitions; this
// real-shaped key contains both "2" and "e".
const autoKeyedDefinition = {
  definition_id: 21,
  definition_key: "custom_06fc09d297c848b09c328ce8e3043733",
  definition_name: "XTag",
  selection_mode: "multi_select",
  status: "active",
  values: [
    { value_id: 31, display_value: "Alpha", status: "active" },
    { value_id: 32, display_value: "Beta", status: "active" },
  ],
} as TagDefinition;

function renderPanelWith(definitions: TagDefinition[]) {
  vi.mocked(tagManagementApi.getAssignments).mockResolvedValueOnce({
    resource_type: "knowledge_document",
    resource_id: "uploads/file.txt",
    assignment_count: 0,
    assignment_capacity: 100,
    assignments: [],
  });
  return render(
    <App>
      <ResourceTagPicker
        open
        onClose={vi.fn()}
        resourceType="knowledge_document"
        resourceId="uploads/file.txt"
        provider="local"
        knowledgeBaseId="kb-index"
        definitions={definitions}
        canEdit
        onSaved={vi.fn()}
        panelHeading={{ title: "Document tags", description: "Tags" }}
      />
    </App>
  );
}

it("does not surface a definition whose only assignment-search hit is its hex key", async () => {
  vi.clearAllMocks();
  const user = userEvent.setup();
  renderPanelWith([autoKeyedDefinition]);
  await screen.findByRole("button", { name: "XTag" });

  const search = screen.getByRole("textbox", {
    name: "tagManagement.groupedFilter.search",
  });
  // "2" occurs only inside the auto-generated hex key, which no tag UI renders.
  await user.type(search, "2");

  await waitFor(() =>
    expect(
      screen.queryByRole("button", { name: "XTag" })
    ).not.toBeInTheDocument()
  );
});

it("narrows the value list instead of matching an auto-generated key", async () => {
  vi.clearAllMocks();
  const user = userEvent.setup();
  renderPanelWith([autoKeyedDefinition]);
  await screen.findByRole("button", { name: "XTag" });

  const search = screen.getByRole("textbox", {
    name: "tagManagement.groupedFilter.search",
  });
  // "e" occurs inside the hex key and inside "Beta", but neither in the name
  // nor in "Alpha": the row survives through Beta while the key hit must not
  // keep the non-matching Alpha option visible.
  await user.type(search, "e");

  expect(
    await screen.findByRole("checkbox", { name: "Beta" })
  ).toBeInTheDocument();
  expect(
    screen.queryByRole("checkbox", { name: "Alpha" })
  ).not.toBeInTheDocument();
});

it("opens tag management from the picker header", async () => {
  const user = userEvent.setup();
  const manage = vi.fn();
  render(
    <App>
      <TagManagementContext.Provider value={{ open: manage, revisions: {} }}>
        <TagPicker definitions={[]} loading={false} />
      </TagManagementContext.Provider>
    </App>
  );
  await user.click(
    screen.getByRole("button", { name: "tagManagement.action.addTags" })
  );
  const action = await screen.findByRole("button", {
    name: "tagManagement.action.manageDefinitions",
  });
  expect(action.closest("header")).toBeInTheDocument();
  await user.click(action);
  expect(manage).toHaveBeenCalledWith("default_resource");
});

it("updates a draft tag selection locally before a resource exists", async () => {
  vi.clearAllMocks();
  const user = userEvent.setup();
  const onChange = vi.fn();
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
      <TagPicker
        definitions={[definition]}
        loading={false}
        onChange={onChange}
      />
    </App>
  );
  await user.click(
    screen.getByRole("button", { name: "tagManagement.action.addTags" })
  );
  await user.click(await screen.findByRole("checkbox", { name: /Chart/ }));
  expect(onChange).toHaveBeenCalledWith([9]);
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
      <ResourceTagPicker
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
  const add = await screen.findByRole("button", {
    name: "tagManagement.action.addTags",
  });
  await waitFor(() => expect(add).toBeEnabled());
  await user.click(add);
  const input = await screen.findByRole("checkbox", { name: "Finance" });
  await waitFor(() => expect(input).toBeEnabled());
  await user.click(input);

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
  expect(onClose).not.toHaveBeenCalled();

  view.rerender(
    <App>
      <ResourceTagPicker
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
  const viewTags = await screen.findByRole("button", {
    name: "knowledgeBase.action.viewTags",
  });
  await waitFor(() => expect(viewTags).toBeEnabled());
  await user.click(viewTags);
  expect(
    await screen.findByRole("checkbox", { name: "Finance" })
  ).toBeDisabled();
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
      <ResourceTagPicker
        open
        resourceType="knowledge_document"
        resourceId="uploads/file.txt"
        provider="local"
        knowledgeBaseId="kb-retry"
        panelHeading={{ title: "Document tags", description: "Tags" }}
        definitions={[]}
        canEdit
        onClose={vi.fn()}
      />
    </App>
  );

  const retry = await screen.findByRole("button", {
    name: "repository.common.retry",
  });
  expect(
    screen.getByText("tagManagement.message.assignmentsLoadFailed")
  ).toBeInTheDocument();
  expect(screen.queryByRole("textbox")).toBeNull();
  await user.click(retry);
  expect(await screen.findByRole("textbox")).toBeEnabled();
  expect(retry).not.toBeInTheDocument();
});
