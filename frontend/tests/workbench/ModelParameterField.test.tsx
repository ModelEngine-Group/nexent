// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { Form } from "antd";
import { useState } from "react";
import { expect, it, vi } from "vitest";
import { ModelParameterField } from "@/components/model/ModelParameterField";
import type { ModelParameterRule } from "@/types/modelProfile";

vi.mock("react-i18next", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react-i18next")>()),
  useTranslation: () => ({
    t: (key: string, options?: { defaultValue: string }) =>
      options?.defaultValue ?? key,
  }),
}));

const reasoningRule: ModelParameterRule = {
  key: "reasoning_effort",
  schema: { type: "string", enum: ["low", "high"] },
  visible: true,
  editable: true,
  required: true,
  allowed_scopes: ["conversation"],
  ui_group: "reasoning",
};

function Harness() {
  const [effort, setEffort] = useState<unknown>("low");
  return (
    <Form>
      <ModelParameterField
        rule={reasoningRule}
        label="Reasoning effort"
        values={{ reasoning_effort: effort }}
        onChange={(_key, value) => setEffort(value)}
        onReset={() => setEffort("low")}
        scope="conversation"
        inModelSelector
      />
    </Form>
  );
}

it("marks only the current effort and moves the checkmark after selection", async () => {
  render(<Harness />);
  const trigger = screen.getByRole("combobox", { name: "Reasoning effort" });
  const checked = () =>
    document.querySelectorAll(
      "[data-model-effort-popup] .ant-select-item-option-state svg"
    );
  const selectedLabel = () =>
    checked()[0]?.closest(".ant-select-item-option")?.textContent;

  fireEvent.mouseDown(trigger);
  await waitFor(() => expect(checked()).toHaveLength(1));
  expect(selectedLabel()).toBe("low");

  const popup = document.querySelector("[data-model-effort-popup]");
  const next = Array.from(
    popup?.querySelectorAll(".ant-select-item-option") ?? []
  ).find((option) => option.textContent === "high");
  expect(next).toBeDefined();
  fireEvent.click(next!);

  fireEvent.mouseDown(trigger);
  await waitFor(() => expect(selectedLabel()).toBe("high"));
  expect(checked()).toHaveLength(1);
});
