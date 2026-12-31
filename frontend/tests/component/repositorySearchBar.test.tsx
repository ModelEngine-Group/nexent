// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import RepositorySearchBar from "@/app/resource-space/components/RepositorySearchBar";

test("uses the same search and filter slots and commits composed text only once", () => {
  const onChange = vi.fn();
  render(
    <RepositorySearchBar
      value=""
      placeholder="Search resources"
      onChange={onChange}
      filter={<button type="button">Tags</button>}
    />
  );

  const search = screen.getByRole("textbox");
  const filter = screen.getByRole("button", { name: "Tags" });
  expect(search.closest(".ant-input-affix-wrapper")).toHaveClass(
    "h-8",
    "w-full"
  );
  expect(filter.parentElement).toHaveClass("sm:max-w-[296px]");

  fireEvent.compositionStart(search);
  fireEvent.change(search, { target: { value: "ji" } });
  expect(search).toHaveValue("ji");
  expect(onChange).not.toHaveBeenCalled();
  fireEvent.change(search, { target: { value: "技能" } });
  fireEvent.compositionEnd(search, { data: "技能" });
  expect(onChange).toHaveBeenCalledExactlyOnceWith("技能");
  expect(search).toHaveValue("技能");
});

test("keeps newer edits when the URL catches up and follows later navigation", () => {
  const onChange = vi.fn();
  const bar = (value: string) => (
    <RepositorySearchBar
      value={value}
      placeholder="Search"
      onChange={onChange}
    />
  );
  const { rerender } = render(bar(""));
  const input = screen.getByRole("textbox");
  fireEvent.change(input, { target: { value: "AI" } });
  expect(input).toHaveValue("AI");
  fireEvent.compositionStart(input);
  fireEvent.change(input, { target: { value: "AIku" } });
  rerender(bar("AI"));
  expect(input).toHaveValue("AIku");
  fireEvent.change(input, { target: { value: "AI库" } });
  fireEvent.compositionEnd(input, { data: "库" });
  fireEvent.change(input, { target: { value: "AI库+" } });
  rerender(bar("AI库"));
  expect(input).toHaveValue("AI库+");
  rerender(bar("AI库+"));
  rerender(bar("旧搜索"));
  expect(input).toHaveValue("旧搜索");
  fireEvent.compositionStart(input);
  fireEvent.change(input, { target: { value: "旧搜索k" } });
  fireEvent.change(input, { target: { value: "旧搜索" } });
  fireEvent.compositionEnd(input, { data: "" });
  expect(onChange.mock.calls).toEqual([["AI"], ["AI库"], ["AI库+"]]);
  fireEvent.click(screen.getByRole("button", { name: "Clear" }));
  expect(input).toHaveValue("");
  expect(onChange).toHaveBeenLastCalledWith("");
});
