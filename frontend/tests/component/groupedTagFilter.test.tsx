// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import GroupedTagFilter from "@/components/tag/GroupedTagFilter";
import type { GroupedTagFilterProps } from "@/components/tag/GroupedTagFilter";
import type { TagDefinition } from "@/types/tagManagement";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

const definitions: TagDefinition[] = [
  {
    definition_id: 10,
    bucket_id: 1,
    definition_key: "topic",
    definition_name: "Topic",
    selection_mode: "multi_select",
    sort_order: 0,
    status: "active",
    active_value_count: 2,
    value_capacity: 10,
    values: [
      {
        value_id: 11,
        display_value: "Engineering",
        normalized_value: "engineering",
        sort_order: 0,
        status: "active",
      },
      {
        value_id: 12,
        display_value: "Finance",
        normalized_value: "finance",
        sort_order: 1,
        status: "active",
      },
    ],
  },
  {
    definition_id: 20,
    bucket_id: 1,
    definition_key: "sector",
    definition_name: "Sector",
    selection_mode: "single_select",
    sort_order: 1,
    status: "active",
    active_value_count: 1,
    value_capacity: 10,
    values: [
      {
        value_id: 21,
        display_value: "Health",
        normalized_value: "health",
        sort_order: 0,
        status: "active",
      },
    ],
  },
];

function makeProps(overrides: Partial<GroupedTagFilterProps> = {}) {
  const props: GroupedTagFilterProps = {
    definitions,
    value: [],
    onChange: vi.fn(),
    label: "filter by tags",
    title: "Resource tags",
    ...overrides,
  };
  return props;
}

function baseProps(overrides: Partial<GroupedTagFilterProps> = {}) {
  const props = makeProps(overrides);
  return { props, ...render(<GroupedTagFilter {...props} />) };
}

// With a badge the accessible name becomes "<label> <count>", so match loosely.
const trigger = () => screen.getByRole("button", { name: /filter by tags/ });
const togglePopover = () => fireEvent.click(trigger());
const countWithin = (label: HTMLElement | null) => within(label!).queryByText;

describe("GroupedTagFilter", () => {
  it("opens a titled popover and reports selections through onChange", () => {
    const onOpenChange = vi.fn();
    const { props } = baseProps({
      description: "Counts per tag",
      onOpenChange,
    });
    expect(screen.queryByRole("heading")).not.toBeInTheDocument();

    togglePopover();
    // antd keeps the entry motion's inline opacity in jsdom, so presence is
    // the reliable assertion for popover content.
    expect(
      screen.getByRole("heading", { name: "Resource tags" })
    ).toBeInTheDocument();
    expect(screen.getByText("Counts per tag")).toBeInTheDocument();
    expect(onOpenChange).toHaveBeenLastCalledWith(true);

    fireEvent.click(screen.getByRole("checkbox", { name: "Engineering" }));
    expect(props.onChange).toHaveBeenLastCalledWith([
      { definition_id: 10, value_ids: [11] },
    ]);
    // Selection stays caller-controlled: the pill only tracks `value`.
    expect(within(trigger()).queryByText("1")).toBeNull();
  });

  it("badges the trigger with the total number of selected values", () => {
    baseProps({
      value: [
        { definition_id: 10, value_ids: [11, 12] },
        { definition_id: 20, value_ids: [21] },
      ],
    });
    expect(within(trigger()).getByText("3")).toBeInTheDocument();
    expect(trigger()).toHaveAttribute("aria-expanded", "false");
  });

  it("loads counts once per open and clears them on close", async () => {
    const loadCounts = vi.fn(async () => new Map([[11, 4]]));
    baseProps({ loadCounts });

    togglePopover();
    const engineering = await screen.findByRole("checkbox", {
      name: "Engineering",
    });
    expect(
      await within(engineering.closest("label")!).findByText("4")
    ).toBeInTheDocument();
    // Values without assignments still show a number once counts are known.
    const finance = screen.getByRole("checkbox", { name: "Finance" });
    expect(
      within(finance.closest("label")!).getByText("0")
    ).toBeInTheDocument();
    expect(loadCounts).toHaveBeenCalledTimes(1);

    togglePopover();
    await waitFor(() =>
      expect(screen.queryByRole("heading")).not.toBeInTheDocument()
    );
    togglePopover();
    await waitFor(() => expect(loadCounts).toHaveBeenCalledTimes(2));
  });

  it("hides the numbers when no count loader is provided", async () => {
    baseProps();
    togglePopover();
    const engineering = await screen.findByRole("checkbox", {
      name: "Engineering",
    });
    const label = engineering.closest("label");
    expect(countWithin(label)("0")).toBeNull();
    expect(countWithin(label)("4")).toBeNull();
  });

  it("shows a spinner while loading and a retry button on error", () => {
    const onRetry = vi.fn();
    const props = makeProps({ loading: true });
    const { rerender } = render(<GroupedTagFilter {...props} />);
    togglePopover();
    expect(
      document.querySelector(".ant-popover .ant-spin")
    ).toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();

    rerender(
      <GroupedTagFilter
        {...props}
        loading={false}
        error="boom"
        onRetry={onRetry}
      />
    );
    expect(document.querySelector(".ant-popover .ant-spin")).toBeNull();
    fireEvent.click(
      screen.getByRole("button", { name: "repository.common.retry" })
    );
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("closes on Escape from the trigger and from inside the panel", () => {
    const onOpenChange = vi.fn();
    baseProps({ onOpenChange });

    togglePopover();
    fireEvent.keyDown(
      screen.getByRole("textbox", {
        name: "tagManagement.groupedFilter.search",
      }),
      { key: "Escape" }
    );
    expect(screen.queryByRole("heading")).not.toBeInTheDocument();

    togglePopover();
    fireEvent.keyDown(trigger(), { key: "Escape" });
    expect(screen.queryByRole("heading")).not.toBeInTheDocument();
    expect(onOpenChange).toHaveBeenLastCalledWith(false);
  });
});
