// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { expect, it, vi } from "vitest";
import GroupTreeSelect from "@/components/group/GroupTreeSelect";
import type { Group } from "@/services/groupService";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

// Two departments share the name "财务部": one at the top level and one under
// "行政职能部门". buildDisplayNameMap tells them apart with the parent name.
const groups: Group[] = [
  {
    group_id: 1,
    group_name: "财务部",
    parent_group_id: null,
    group_path: "/1/",
  },
  {
    group_id: 2,
    group_name: "行政职能部门",
    parent_group_id: null,
    group_path: "/2/",
  },
  {
    group_id: 3,
    group_name: "财务部",
    parent_group_id: 2,
    group_path: "/2/3/",
  },
  { group_id: 4, group_name: "内科", parent_group_id: null, group_path: "/4/" },
];

function renderSelect(
  props: Partial<React.ComponentProps<typeof GroupTreeSelect>> = {}
) {
  // The picker's own fetch stays disabled because the rows are supplied, but
  // its query hook still needs a client.
  const view = render(
    <QueryClientProvider client={new QueryClient()}>
      <GroupTreeSelect groups={groups} {...props} />
    </QueryClientProvider>
  );
  return { ...view, select: view.container.querySelector(".ant-select")! };
}

function tagTexts(select: Element) {
  return Array.from(select.querySelectorAll(".ant-select-selection-item")).map(
    (item) => item.textContent
  );
}

it("labels multi-select tags with the disambiguated name of each same-named group", () => {
  const { select } = renderSelect({ multiple: true, value: [1, 3] });

  // The top-level group keeps the bare name and the nested one carries its parent.
  expect(tagTexts(select)).toEqual(["财务部", "行政职能部门 / 财务部"]);
});

it("keeps the plain name on a tag whose group name is unique in the tenant", () => {
  const { select } = renderSelect({ multiple: true, value: [4] });

  expect(tagTexts(select)).toEqual(["内科"]);
});

it("keeps the plain name for a single selected value", () => {
  const { select } = renderSelect({ value: 3 });

  // The selected value sits in the closed box, which shows one group at a time.
  expect(select.textContent).toBe("财务部");
});

it("keeps plain names and the disabled reason on the dropdown options", async () => {
  renderSelect({
    multiple: true,
    value: [1, 3],
    disabledIds: [2],
    disabledLabels: { 2: "tenantResources.groups.movingGroupDisabled" },
  });
  fireEvent.mouseDown(screen.getByRole("combobox"));

  // Options stay readable inside the tree, so they are not prefixed with the
  // parent name, while the tags above the dropdown keep the disambiguated name.
  const tree = await screen.findByRole("tree");
  const titles = Array.from(tree.querySelectorAll(".ant-select-tree-title"));
  expect(
    titles.map((title) => title.querySelector("span")?.textContent)
  ).toEqual(["财务部", "行政职能部门", "财务部", "内科"]);
  // The option that cannot be picked explains why underneath its name.
  expect(titles[1].textContent).toBe(
    "行政职能部门tenantResources.groups.movingGroupDisabled"
  );
});

it("searches the dropdown by the plain group name", async () => {
  renderSelect({ multiple: true });
  const combobox = screen.getByRole("combobox");
  fireEvent.mouseDown(combobox);
  const tree = await screen.findByRole("tree");
  expect(within(tree).getAllByRole("treeitem")).toHaveLength(4);

  fireEvent.change(combobox, { target: { value: "内科" } });

  await waitFor(() =>
    expect(within(tree).getAllByRole("treeitem")).toHaveLength(1)
  );
  expect(within(tree).getByText("内科")).toBeInTheDocument();
});
