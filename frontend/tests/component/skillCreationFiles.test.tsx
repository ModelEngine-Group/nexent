// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { App } from "antd";
import { expect, test, vi } from "vitest";
import SkillCreationFiles from "@/components/skill/SkillCreationFiles";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
function Editor({ save }: { save?: () => boolean } = {}) {
  const [files, setFiles] = useState([
    { path: "SKILL.md", content: "Initial body" },
  ]);
  return (
    <App>
      <SkillCreationFiles
        onSaveDraft={save}
        files={files}
        onChange={setFiles}
        disabled={false}
      />
    </App>
  );
}

test("edits Markdown directly without a preview toggle", () => {
  render(<Editor />);
  expect(screen.getByDisplayValue("Initial body")).toBeVisible();
  expect(screen.queryByRole("button", { name: "common.edit" })).toBeNull();
  fireEvent.change(
    screen.getByRole("textbox", { name: "skillCreation.fileContent" }),
    { target: { value: "Changed body" } }
  );
  expect(screen.queryByRole("button", { name: "common.save" })).toBeNull();
  fireEvent.keyDown(screen.getByDisplayValue("Changed body"), {
    key: "s",
    ctrlKey: true,
  });
  expect(screen.getByDisplayValue("Changed body")).toBeVisible();
  expect(screen.queryByRole("button", { name: "common.preview" })).toBeNull();
});

test("keeps edits and the modified indicator on failure, then saves without leaving the editor", () => {
  const save = vi.fn().mockReturnValueOnce(false).mockReturnValue(true);
  render(<Editor save={save} />);
  const input = screen.getByDisplayValue("Initial body");
  fireEvent.change(input, { target: { value: "first\nsecond\n" } });
  const gutter = screen.getByText("1 2 3");
  fireEvent.scroll(input, { target: { scrollTop: 20 } });
  expect(gutter.style.transform).toBe("translateY(-20px)");
  expect(fireEvent.keyDown(input, { key: "s", ctrlKey: true })).toBe(false);
  expect(screen.getByLabelText("skillCreation.modified")).toBeVisible();
  fireEvent.keyDown(input, { key: "s", metaKey: true });
  expect(save).toHaveBeenCalledTimes(2);
  expect(screen.queryByLabelText("skillCreation.modified")).toBeNull();
  expect(input).toHaveValue("first\nsecond\n");
});

test("keeps disabled sources read-only and skips save", () => {
  const save = vi.fn();
  render(
    <App>
      <SkillCreationFiles
        files={[{ path: "main.py", content: "print(1)" }]}
        disabled
        onChange={vi.fn()}
        onSaveDraft={save}
      />
    </App>
  );
  const source = screen.getByDisplayValue("print(1)");
  expect(source).toHaveAttribute("readonly");
  fireEvent.keyDown(source, { ctrlKey: true, key: "s" });
  expect(save).not.toHaveBeenCalled();
  expect(screen.queryByRole("button", { name: "common.preview" })).toBeNull();
});

test("opens a naming dialog without replacing the search row", async () => {
  render(<Editor />);
  const search = { name: "skillManagement.detail.files" };
  fireEvent.change(screen.getByRole("textbox", search), {
    target: { value: "SKILL" },
  });
  fireEvent.click(
    screen.getByRole("button", { name: "skillCreation.newFile" })
  );
  expect(screen.getByRole("textbox", search)).toHaveValue("SKILL");
  expect(screen.getByRole("dialog")).toBeInTheDocument();
  await waitFor(() =>
    expect(
      screen.getByRole("textbox", { name: "skillCreation.filePath" })
    ).toHaveFocus()
  );
  fireEvent.click(screen.getByRole("button", { name: "common.cancel" }));
  expect(screen.getByRole("textbox", search)).toHaveValue("SKILL");
});

test("rejects traversal paths and adds a valid nested file", async () => {
  render(<Editor />);
  fireEvent.click(
    screen.getByRole("button", { name: "skillCreation.newFile" })
  );
  fireEvent.change(
    screen.getByRole("textbox", { name: "skillCreation.filePath" }),
    { target: { value: "../escape.txt" } }
  );
  fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));
  await waitFor(() =>
    expect(screen.getByText("skillCreation.invalidPath")).toBeVisible()
  );
  fireEvent.change(
    screen.getByRole("textbox", { name: "skillCreation.filePath" }),
    { target: { value: "scripts/helper.txt" } }
  );
  fireEvent.click(screen.getByRole("button", { name: "common.confirm" }));
  expect(
    await screen.findByRole("textbox", { name: "skillCreation.fileContent" })
  ).toHaveValue("");
  expect(screen.getByTitle("scripts/helper.txt")).toBeVisible();
});

test("creates nested folders and files relative to the tree selection", async () => {
  render(<Editor />);
  const start = () => {
    fireEvent.click(
      screen.getByRole("button", { name: "skillCreation.newFile" })
    );
    return screen.getByRole("textbox", { name: "skillCreation.filePath" });
  };
  const create = (parent: string, name: string) => {
    const input = start();
    expect(input).toHaveValue("");
    if (parent) expect(screen.getByTitle(parent)).toHaveTextContent(parent);
    fireEvent.change(input, { target: { value: name } });
    fireEvent.keyDown(input, { key: "Enter" });
  };
  create("", "scripts");
  expect(screen.getByDisplayValue("Initial body")).toBeVisible();
  create("scripts/", "lib");
  create("scripts/lib/", "index.py");
  expect(screen.getByTitle("scripts/lib/index.py")).toBeVisible();
  fireEvent.click(screen.getByText("scripts"));
  create("scripts/", "helper.py");
  expect(screen.getByTitle("scripts/helper.py")).toBeVisible();
  create("scripts/", "helper.py");
  await waitFor(() =>
    expect(screen.getByText("skillCreation.invalidPath")).toBeVisible()
  );
  fireEvent.keyDown(
    screen.getByRole("textbox", { name: "skillCreation.filePath" }),
    { key: "Escape", keyCode: 27 }
  );
  expect(screen.queryByText("skillCreation.invalidPath")).toBeNull();
});

test("opens the file selected from the workbench conversation", () => {
  render(
    <App>
      <SkillCreationFiles
        files={[
          { path: "SKILL.md", content: "Main instructions" },
          { path: "references/guide.txt", content: "Selected reference" },
        ]}
        onChange={vi.fn()}
        disabled={false}
        selectedPath="references/guide.txt"
      />
    </App>
  );
  expect(screen.getByDisplayValue("Selected reference")).toBeVisible();
  expect(
    screen.queryByDisplayValue("Main instructions")
  ).not.toBeInTheDocument();
});

test.each(["Makefile", "Dockerfile", ".gitignore", "scripts/.env"])(
  "opens %s as an editable file without a type selector",
  async (name) => {
    render(<Editor />);
    fireEvent.click(
      screen.getByRole("button", { name: "skillCreation.newFile" })
    );
    const input = screen.getByRole("textbox", {
      name: "skillCreation.filePath",
    });
    fireEvent.change(input, { target: { value: name } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(screen.getAllByTitle(name).length).toBeGreaterThan(0);
    const editor = screen.getByRole("textbox", {
      name: "skillCreation.fileContent",
    });
    expect(editor).toHaveValue("");
    fireEvent.change(editor, { target: { value: "contents" } });
    expect(editor).toHaveValue("contents");
  }
);
