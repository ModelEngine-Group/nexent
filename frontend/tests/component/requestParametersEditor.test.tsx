// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { RequestParametersEditor } from "../../components/model/RequestParametersEditor";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
function Harness({
  initial,
  changed,
}: {
  initial: Array<{ path: string; value: unknown }>;
  changed: (value: string) => void;
}) {
  const [value, setValue] = useState(JSON.stringify(initial));
  return (
    <RequestParametersEditor
      value={value}
      onChange={(next) => {
        setValue(next);
        changed(next);
      }}
    />
  );
}

it("edits numbers, booleans and JSON using one text field per value", () => {
  const changed = vi.fn();
  const initial = [
    { path: "/flag", value: false },
    { path: "/count", value: 0 },
    { path: "/empty", value: null },
    { path: "/text", value: "false" },
    { path: "/list", value: ["one", false, null] },
    {
      path: "/options",
      value: { nested: { size: 3 }, tags: ["one", false, null] },
    },
  ];
  render(<Harness initial={initial} changed={changed} />);
  expect(
    screen.getAllByRole("textbox", { name: /^modelProfile\.parameterValue / })
  ).toHaveLength(initial.length);
  fireEvent.change(
    screen.getByRole("textbox", { name: "modelProfile.parameterName 1" }),
    { target: { value: "renamed" } }
  );
  expect(JSON.parse(changed.mock.calls.at(-1)![0])).toEqual([
    { path: "/renamed", value: false },
    ...initial.slice(1),
  ]);
  const object = screen.getByRole("textbox", {
    name: "modelProfile.parameterValue 6",
  });
  fireEvent.change(object, { target: { value: '{"nested":{"size":1e999}}' } });
  expect(object).toHaveAttribute("aria-invalid", "true");
  expect(changed).toHaveBeenCalledTimes(1);
  fireEvent.change(object, { target: { value: '{"nested":{"size":0}}' } });
  expect(JSON.parse(changed.mock.calls.at(-1)![0])).toEqual([
    { path: "/renamed", value: false },
    ...initial.slice(1, 5),
    { path: "/options", value: { nested: { size: 0 } } },
  ]);
});

it("retains incomplete and duplicate rows for correction and deletes only the selected row", () => {
  const changed = vi.fn();
  render(
    <Harness initial={[{ path: "/flag", value: false }]} changed={changed} />
  );
  fireEvent.click(
    screen.getByRole("button", { name: "modelProfile.addParameter" })
  );
  const added = screen.getByRole("textbox", {
    name: "modelProfile.parameterName 2",
  });
  expect(added).toHaveFocus();
  expect(added).toHaveAttribute("aria-invalid", "true");
  expect(changed).not.toHaveBeenCalled();
  fireEvent.change(added, { target: { value: "flag" } });
  expect(screen.getByText("modelProfile.parameterRowsInvalid")).toBeVisible();
  fireEvent.change(added, { target: { value: "second" } });
  expect(JSON.parse(changed.mock.calls.at(-1)![0])).toEqual([
    { path: "/flag", value: false },
    { path: "/second", value: "" },
  ]);
  expect(added).toHaveAttribute("aria-invalid", "false");
  fireEvent.click(screen.getByRole("button", { name: "common.delete 1" }));
  expect(JSON.parse(changed.mock.calls.at(-1)![0])).toEqual([
    { path: "/second", value: "" },
  ]);
});

it("keeps existing nested paths and escapes literal names instead of changing API keys", () => {
  const changed = vi.fn();
  render(
    <Harness
      initial={[
        { path: "/options/flag", value: false },
        { path: "/literal~1name", value: "yes" },
      ]}
      changed={changed}
    />
  );
  fireEvent.change(
    screen.getByRole("textbox", { name: "modelProfile.parameterValue 2" }),
    { target: { value: "updated" } }
  );
  expect(JSON.parse(changed.mock.calls.at(-1)![0])).toEqual([
    { path: "/options/flag", value: false },
    { path: "/literal~1name", value: "updated" },
  ]);
});
