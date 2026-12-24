// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState } from "react";
import { expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import GroupedTagFilter from "@/components/tag/GroupedTagFilter";
import type {
  TagDefinition,
  TagDocumentPredicate,
} from "@/types/tagManagement";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

const definitions: TagDefinition[] = [
  {
    definition_id: 1,
    bucket_id: 1,
    definition_key: "business",
    definition_name: "Business",
    selection_mode: "multi_select",
    sort_order: 0,
    status: "active",
    active_value_count: 2,
    value_capacity: 10,
    values: [
      {
        value_id: 1,
        display_value: "Finance",
        normalized_value: "finance",
        sort_order: 0,
        status: "active",
      },
      {
        value_id: 2,
        display_value: "Tech",
        normalized_value: "tech",
        sort_order: 1,
        status: "active",
      },
    ],
  },
];

it("keeps the grouped panel open while adding and removing values", async () => {
  const user = userEvent.setup();
  const changed = vi.fn();
  function Harness() {
    const [value, setValue] = useState<TagDocumentPredicate[]>([]);
    return (
      <GroupedTagFilter
        label="Filter"
        title="Tags"
        definitions={definitions}
        value={value}
        onChange={(next) => {
          changed(next);
          setValue(next);
        }}
      />
    );
  }
  render(<Harness />);
  await user.click(screen.getByRole("button", { name: "Filter" }));
  await user.click(await screen.findByRole("checkbox", { name: "Finance" }));
  await user.click(screen.getByRole("checkbox", { name: "Tech" }));
  expect(changed).toHaveBeenLastCalledWith([
    { definition_id: 1, value_ids: [1, 2] },
  ]);
  await user.click(screen.getByRole("checkbox", { name: "Finance" }));
  expect(changed).toHaveBeenLastCalledWith([
    { definition_id: 1, value_ids: [2] },
  ]);
});
