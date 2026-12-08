// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { createRef } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import TagFilterTriggerButton from "../../components/tag/TagFilterTriggerButton";

describe("TagFilterTriggerButton", () => {
  it("forwards the anchoring ref and rest props to the underlying button", () => {
    const ref = createRef<HTMLButtonElement>();
    const onKeyDown = vi.fn();
    render(
      <TagFilterTriggerButton
        ref={ref}
        open={false}
        label="filter"
        selectedCount={0}
        onKeyDown={onKeyDown}
      />
    );
    const button = screen.getByRole("button", { name: "filter" });
    // Popover clones its child and anchors the popup on the injected ref;
    // dropping the ref breaks opening in the browser (jsdom tolerates it).
    expect(ref.current).toBe(button);
    fireEvent.keyDown(button, { key: "Escape" });
    expect(onKeyDown).toHaveBeenCalled();
  });

  it("turns primary and shows the selected count badge", () => {
    render(<TagFilterTriggerButton open label="filter" selectedCount={2} />);
    const button = screen.getByRole("button", { name: /filter/ });
    expect(button.className).toContain("ant-btn-primary");
    expect(screen.getByText("2")).toBeInTheDocument();
  });

  it("stays default and hides the badge without any selection", () => {
    render(
      <TagFilterTriggerButton open={false} label="filter" selectedCount={0} />
    );
    const button = screen.getByRole("button", { name: "filter" });
    expect(button.className).not.toContain("ant-btn-primary");
    expect(screen.queryByText("0")).not.toBeInTheDocument();
  });
});
