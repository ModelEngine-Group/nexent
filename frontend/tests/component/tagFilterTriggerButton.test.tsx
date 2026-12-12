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

  it("uses a light filled state with a solid count pill when active", () => {
    render(<TagFilterTriggerButton open label="filter" selectedCount={2} />);
    const button = screen.getByRole("button", { name: /filter/ });
    expect(button).toHaveClass("ant-btn-color-primary");
    expect(button).toHaveClass("ant-btn-variant-filled");
    expect(button).not.toHaveClass("ant-btn-variant-solid");
    // Design: light brand fill plus a light brand border.
    expect(button.style.borderColor).not.toBe("");
    const pill = screen.getByText("2");
    expect(pill.style.backgroundColor).not.toBe("");
    // antd Badge scrolls the number on change; the pill must stay static.
    expect(document.querySelector(".ant-badge")).toBeNull();
  });

  it("caps the count pill at 99+", () => {
    render(<TagFilterTriggerButton open label="filter" selectedCount={120} />);
    expect(screen.getByText("99+")).toBeInTheDocument();
  });

  it("stays a plain default button and hides the pill without any selection", () => {
    render(
      <TagFilterTriggerButton open={false} label="filter" selectedCount={0} />
    );
    const button = screen.getByRole("button", { name: "filter" });
    expect(button).not.toHaveClass("ant-btn-color-primary");
    expect(screen.queryByText("0")).not.toBeInTheDocument();
  });
});
