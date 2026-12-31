// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { App } from "antd";
import { createInstance } from "i18next";
import type { ReactNode } from "react";
import { I18nextProvider } from "react-i18next";
import { render, screen, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { TrajectoryNodeDetail } from "@/app/observability/components/TrajectoryNodeDetail";
import { TrajectoryTimeline } from "@/app/observability/components/TrajectoryTimeline";
import { BodyCache } from "@/lib/trajectory";
import en from "@/public/locales/en/common.json";
import zh from "@/public/locales/zh/common.json";
import type { TrajectoryNode } from "@/types/trajectory";
import { body, traceNode } from "./trajectoryFixtures";

const rejection = {
  request_id: "req-rejected",
  reason: "arguments_required",
  tool_name: "add",
  missing_fields: ["b"],
};

async function mount(element: ReactNode, language = "zh") {
  const i18n = createInstance();
  await i18n.init({
    lng: language,
    defaultNS: "common",
    resources: { zh: { common: zh }, en: { common: en } },
    interpolation: { escapeValue: false },
  });
  return render(
    <I18nextProvider i18n={i18n}>
      <App>{element}</App>
    </I18nextProvider>
  );
}

function detail(node: TrajectoryNode) {
  return (
    <TrajectoryNodeDetail
      node={node}
      conversationId="1"
      cache={new BodyCache()}
      onParent={vi.fn()}
      onLoaded={vi.fn()}
    />
  );
}

it.each([
  [
    "zh",
    "成功",
    "工具参数校验失败",
    "本次工具调用未执行。",
    "缺少必填字段 b。",
  ],
  [
    "en",
    "Success",
    "Tool argument validation failed",
    "This tool call was not executed.",
    "Missing required fields (b).",
  ],
])(
  "shows the rejection on the completed model request in %s",
  async (lang, success, title, outcome, missing) => {
    const node = traceNode({
      kind: "model",
      status: "completed",
      tool_argument_rejection: rejection,
    });
    await mount(detail(node), lang);
    expect(screen.getByText(success)).toBeVisible();
    const alert = screen.getByRole("alert");
    expect(alert).toHaveClass("ant-alert-warning");
    for (const text of [title, outcome, missing, "add", "req-rejected"]) {
      expect(within(alert).getByText(text, { exact: false })).toBeVisible();
    }
  }
);

it.each(["phase", "agent"])(
  "shows the dispatch rejection on the failed %s",
  async (kind) => {
    const node = traceNode({
      kind,
      name: kind === "phase" ? "jiuwen.tool_arguments.rejected" : "Root",
      status: "failed",
      failure_reason: "already represented",
      tool_argument_rejection: {
        ...rejection,
        reason: "arguments_invalid_json",
        missing_fields: [],
      },
    });
    await mount(detail(node));
    if (kind === "phase")
      expect(
        screen.getByRole("heading", { name: "工具参数校验" })
      ).toBeVisible();
    expect(screen.getByText("失败", { exact: true })).toBeVisible();
    const alert = screen.getByRole("alert");
    expect(alert).toHaveClass("ant-alert-error");
    expect(alert).toHaveTextContent("工具参数的 JSON 格式有误。");
    expect(alert).not.toHaveTextContent("already represented");
    expect(alert).not.toHaveTextContent("缺少必填字段");
  }
);

it("shows a generic diagnostic for an unknown reason and keeps the tool name as plain text", async () => {
  await mount(
    detail(
      traceNode({
        kind: "model",
        tool_argument_rejection: {
          reason: "future_code",
          request_id: "req-other",
          tool_name: "<img src=invalid>",
        },
      })
    )
  );
  const alert = screen.getByRole("alert");
  expect(alert).toHaveTextContent("工具参数不符合工具定义。");
  expect(alert).toHaveTextContent("<img src=invalid>");
  expect(alert).not.toHaveTextContent("future_code");
  expect(alert.querySelector("img")).toBeNull();
});

it("marks the rejected model request in the tree without marking the successful correction", async () => {
  await mount(
    <TrajectoryTimeline
      nodes={[
        traceNode(),
        traceNode({
          kind: "model",
          id: "first",
          parent_id: "root",
          name: "First",
          tool_argument_rejection: rejection,
        }),
        traceNode({
          kind: "model",
          id: "next",
          parent_id: "root",
          name: "Correction",
        }),
      ]}
      complete
      cache={new BodyCache()}
      onSelect={vi.fn()}
    />
  );
  expect(
    screen.getByRole("treeitem", { name: /First.*工具参数校验失败/ })
  ).toBeVisible();
  expect(screen.getByRole("treeitem", { name: "Correction" })).toBeVisible();
});

it("does not infer a rejection from the arguments in historical model output", async () => {
  await mount(
    detail(
      traceNode({
        kind: "model",
        output: body(
          JSON.stringify({
            tool_calls: [{ function: { name: "add", arguments: "{broken" } }],
          })
        ),
      })
    )
  );
  expect(screen.getByText("成功")).toBeVisible();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it("explains a rejected code action without reporting a JSON argument error", async () => {
  await mount(
    detail(
      traceNode({
        kind: "phase",
        name: "agent.action.rejected",
        status: "failed",
        tool_argument_rejection: {
          request_id: "action-1",
          reason: "action_malformed",
        },
      })
    )
  );
  const alert = screen.getByRole("alert");
  expect(alert).toHaveTextContent("模型输出校验失败");
  expect(alert).toHaveTextContent("未执行该操作");
  expect(alert).toHaveTextContent("action-1");
  expect(alert).not.toHaveTextContent("JSON");
});

it("shows an unlinked failure without an empty request ID", async () => {
  await mount(
    detail(
      traceNode({
        kind: "phase",
        name: "agent.tool_arguments.rejected",
        status: "failed",
        tool_argument_rejection: {
          reason: "arguments_required",
          missing_fields: ["value"],
        },
      })
    )
  );
  const alert = screen.getByRole("alert");
  expect(alert).toHaveTextContent("缺少必填字段 value");
  expect(alert).not.toHaveTextContent("模型请求 ID");
});
