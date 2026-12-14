// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithRouter as render } from "../renderWithRouter";
import { beforeEach, expect, it, vi } from "vitest";
import { message } from "antd";
import AgentTasksPage from "@/app/agent-tasks/page";
import { publishAutomationConfirmation } from "@/features/agentAutomation/confirmationEvent";
import { agentAutomationService } from "@/services/agentAutomationService";
import type { AgentAutomationTask } from "@/types/agentAutomation";

const t = (key: string) => key;
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t, i18n: { language: "en" } }),
}));
vi.mock("next/navigation", async (importOriginal) => ({
  ...(await importOriginal<typeof import("next/navigation")>()),
  useRouter: () => ({ push: vi.fn() }),
  useParams: () => ({ locale: "en" }),
}));
vi.mock(
  "@/features/agentAutomation/components/AutomationDateTimePicker",
  () => ({
    default: () => null,
  })
);
vi.mock("@/services/agentAutomationService", () => ({
  agentAutomationService: {
    list: vi.fn(), runs: vi.fn(), run: vi.fn(), runResult: vi.fn(),
  },
}));

const task = {
  task_id: 31,
  conversation_id: 41,
  title: "Result fixture",
  agent_name: "Fixture agent",
  status: "PAUSED",
  last_run_status: "SUCCEEDED",
  schedule_config: {
    mode: "RECURRING",
    rule_type: "INTERVAL",
    interval_seconds: 60,
    start_at: "2026-10-21T00:00:00Z",
    timezone: "Asia/Shanghai",
  },
} as AgentAutomationTask;
const runs = {
  items: [
    {
      run_id: 51,
      task_id: 31,
      status: "SUCCEEDED",
      trigger_type: "MANUAL",
      assistant_message_id: 61,
    },
  ],
  total: 1,
  page: 1,
  page_size: 1,
};
const detail = {
  message_id: 61,
  role: "assistant",
  message: "RESULT_OUTPUT",
};

function eye() {
  return screen.getByRole("button", {
    name: /agentAutomation.page.(viewResult|collapseResult)/,
  });
}
async function openPage() {
  render(<AgentTasksPage />);
  await screen.findByText(task.title);
}
beforeEach(() => {
  vi.mocked(agentAutomationService.list)
    .mockReset()
    .mockResolvedValue({ items: [task], total: 1, page: 1, page_size: 20 });
  vi.mocked(agentAutomationService.runs)
    .mockReset()
    .mockResolvedValue(runs as never);
  vi.mocked(agentAutomationService.runResult)
    .mockReset()
    .mockResolvedValue(detail as never);
});

it("keeps only the Recent Result control and removes the empty expansion column", async () => {
  await openPage();
  expect(
    screen.queryByRole("button", { name: /Expand row|Collapse row/ })
  ).not.toBeInTheDocument();
  expect(screen.getAllByRole("columnheader")).toHaveLength(7);
  expect(eye()).toBeVisible();
  expect(agentAutomationService.runs).not.toHaveBeenCalled();
  expect(agentAutomationService.runResult).not.toHaveBeenCalled();
});

it.each([
  ["QUEUED", "cancelRun"],
  ["RUNNING", "cancelRun"],
  ["SUCCEEDED", "deleteRun"],
])("shows the %s action label on hover", async (status, action) => {
  vi.mocked(agentAutomationService.runs).mockResolvedValue({
    ...runs,
    items: [{ ...runs.items[0], status }],
  } as never);
  await openPage();
  fireEvent.click(
    screen.getByRole("button", { name: "agentAutomation.page.moreActions" })
  );
  fireEvent.click(
    await screen.findByRole("menuitem", {
      name: "agentAutomation.page.history",
    })
  );

  const dialog = within(await screen.findByRole("dialog"));
  const label = `agentAutomation.page.${action}`;
  const button = await dialog.findByRole("button", { name: label });
  expect(button).toHaveClass("ant-btn-sm", "ant-btn-icon-only");
  expect(button.textContent).toBe("");
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();

  fireEvent.mouseEnter(button);
  expect(await screen.findByRole("tooltip")).toHaveTextContent(label);
});

it("refreshes a mounted task list when chat confirms a task", async () => {
  await openPage();
  const initialRequests = vi.mocked(agentAutomationService.list).mock.calls.length;
  act(() => publishAutomationConfirmation('{"proposal_id":11,"task_id":12}'));
  await waitFor(() => {
    expect(agentAutomationService.list).toHaveBeenCalledTimes(initialRequests + 1);
  });
});

it("reuses loaded output when Recent Result is reopened", async () => {
  await openPage();
  fireEvent.click(eye());
  expect(await screen.findByText("RESULT_OUTPUT")).toBeVisible();
  expect(agentAutomationService.runs).toHaveBeenCalledWith(31, {
    page: 1,
    pageSize: 1,
  });
  expect(agentAutomationService.runResult).toHaveBeenCalledWith(51);
  fireEvent.click(eye());
  await waitFor(() =>
    expect(screen.queryByText("RESULT_OUTPUT")).not.toBeVisible()
  );
  fireEvent.click(eye());
  expect(await screen.findByText("RESULT_OUTPUT")).toBeVisible();
  expect(agentAutomationService.runs).toHaveBeenCalledTimes(1);
  expect(agentAutomationService.runResult).toHaveBeenCalledTimes(1);
});

it("displays only the root final reply and lets the user expand clean run details", async () => {
  vi.mocked(agentAutomationService.runResult).mockResolvedValue({
    ...detail,
    message: [
          {
            type: "model_output_code",
            content: "<code>print('step')</code>",
          },
          { type: "warning", content: "\u001b[31mNameError\u001b[39m" },
          {
            type: "final_answer",
            content: "Worker reply",
            invocation_id: "worker",
          },
          { type: "final_answer", content: "该喝水了。" },
    ],
  } as never);
  await openPage();
  fireEvent.click(eye());
  expect(await screen.findByText("该喝水了。")).toBeVisible();
  const summary = screen.getByText("agentAutomation.page.runDetails");
  expect(summary.parentElement).not.toHaveAttribute("open");
  const details = within(summary.parentElement!);
  const logs = details.getByText(/NameError/);
  expect(logs.textContent).toContain(
    "<code>print('step')</code>\nNameError\nWorker reply"
  );
  expect(logs.textContent).not.toContain("\u001b");
  summary.parentElement!.setAttribute("open", "");
  expect(logs).toBeVisible();
});

it.each([
  ["FAILED", "AUTOMATION_RUN_FAILED", "agentAutomation.errors.runFailed"],
  ["TIMEOUT", "AUTOMATION_RUN_TIMEOUT", "agentAutomation.errors.runTimeout"],
])(
  "shows a readable summary for %s without an assistant reply",
  async (status, code, summary) => {
    vi.mocked(agentAutomationService.runs).mockResolvedValue({
      ...runs,
      items: [
        {
          ...runs.items[0],
          assistant_message_id: undefined,
          status,
          error_code: code,
          error_message: "\u001b[31mRuntime detail\u001b[39m",
        },
      ],
    } as never);
    await openPage();
    fireEvent.click(eye());
    expect(await screen.findByText(summary)).toBeVisible();
    expect(agentAutomationService.runResult).not.toHaveBeenCalled();
    const details = screen.getByText("agentAutomation.page.runDetails");
    expect(details.parentElement).not.toHaveAttribute("open");
    expect(
      within(details.parentElement!).getByText("Runtime detail")
    ).toBeInTheDocument();
  }
);

it("shares the loading request across a quick collapse and reopen", async () => {
  let resolveRuns!: (value: never) => void;
  vi.mocked(agentAutomationService.runs).mockImplementationOnce(
    () => new Promise((resolve) => { resolveRuns = resolve; })
  );
  await openPage();
  fireEvent.click(eye());
  fireEvent.click(eye());
  fireEvent.click(eye());
  expect(agentAutomationService.runs).toHaveBeenCalledTimes(1);
  expect(agentAutomationService.runResult).not.toHaveBeenCalled();
  await act(async () => resolveRuns(runs as never));
  expect(await screen.findByText("RESULT_OUTPUT")).toBeVisible();
  expect(agentAutomationService.runResult).toHaveBeenCalledTimes(1);
});

it("reports a failed load and retries through Recent Result", async () => {
  const report = vi
    .spyOn(message, "error")
    .mockImplementation(() => ({}) as never);
  vi.mocked(agentAutomationService.runResult).mockRejectedValueOnce(
    new Error("offline")
  );
  await openPage();
  fireEvent.click(eye());
  await waitFor(() =>
    expect(report).toHaveBeenCalledWith(
      "agentAutomation.page.historyLoadFailed"
    )
  );
  fireEvent.click(eye());
  fireEvent.click(eye());
  expect(await screen.findByText("RESULT_OUTPUT")).toBeVisible();
  expect(agentAutomationService.runs).toHaveBeenCalledTimes(2);
  expect(agentAutomationService.runResult).toHaveBeenCalledTimes(2);
});

it("caches a successful empty result when reopened", async () => {
  vi.mocked(agentAutomationService.runs).mockResolvedValue({
    ...runs,
    items: [],
  });
  await openPage();
  fireEvent.click(eye());
  expect(await screen.findByText("agentAutomation.page.noRuns")).toBeVisible();
  fireEvent.click(eye());
  fireEvent.click(eye());
  expect(agentAutomationService.runs).toHaveBeenCalledTimes(1);
});

function nextResult(text: string) {
  vi.mocked(agentAutomationService.runs).mockResolvedValue({
    ...runs,
    items: [{ ...runs.items[0], run_id: 52, assistant_message_id: 62 }],
  } as never);
  vi.mocked(agentAutomationService.runResult).mockResolvedValue({
    ...detail,
    message_id: 62,
    message: text,
  } as never);
  vi.mocked(agentAutomationService.list).mockResolvedValue({
    items: [{ ...task }],
    total: 1,
    page: 1,
    page_size: 20,
  });
}

it("refreshes the open result when the list is refreshed", async () => {
  await openPage();
  fireEvent.click(eye());
  expect(await screen.findByText("RESULT_OUTPUT")).toBeVisible();
  nextResult("SCHEDULED_OUTPUT");
  fireEvent.click(screen.getByRole("button", { name: "common.refresh" }));
  expect(await screen.findByText("SCHEDULED_OUTPUT")).toBeVisible();
  expect(screen.queryByText("RESULT_OUTPUT")).not.toBeInTheDocument();
});

it("ignores a slower response after a newer refresh", async () => {
  let resolveOld!: (value: never) => void;
  vi.mocked(agentAutomationService.runs).mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        resolveOld = resolve;
      })
  );
  await openPage();
  fireEvent.click(eye());
  nextResult("NEWEST_OUTPUT");
  fireEvent.click(screen.getByRole("button", { name: "common.refresh" }));
  expect(await screen.findByText("NEWEST_OUTPUT")).toBeVisible();
  await act(async () => resolveOld(runs as never));
  expect(screen.getByText("NEWEST_OUTPUT")).toBeVisible();
  expect(screen.queryByText("RESULT_OUTPUT")).not.toBeInTheDocument();
});

it.each(["CANCELED", "FAILED", "TIMEOUT", "SKIPPED"])(
  "reports %s without a success notification",
  async (status) => {
    const success = vi
      .spyOn(message, "success")
      .mockImplementation(() => ({}) as never);
    const notify = vi
      .spyOn(
        message,
        status === "FAILED" || status === "TIMEOUT" ? "error" : "info"
      )
      .mockImplementation(() => ({}) as never);
    vi.mocked(agentAutomationService.run).mockResolvedValue({
      ...runs.items[0],
      status,
    } as never);
    await openPage();
    fireEvent.click(
      screen.getByRole("button", { name: "agentAutomation.page.run" })
    );
    await waitFor(() =>
      expect(notify).toHaveBeenCalledWith(`agentAutomation.runStatus.${status}`)
    );
    expect(success).not.toHaveBeenCalled();
  }
);

it("explains how to fix a missing source model after a manual run", async () => {
  const report = vi
    .spyOn(message, "error")
    .mockImplementation(() => ({}) as never);
  vi.mocked(agentAutomationService.run).mockResolvedValue({
    ...runs.items[0],
    status: "FAILED",
    error_code: "AUTOMATION_MODEL_UNAVAILABLE",
  } as never);
  await openPage();
  fireEvent.click(
    screen.getByRole("button", { name: "agentAutomation.page.run" })
  );
  await waitFor(() =>
    expect(report).toHaveBeenCalledWith(
      "agentAutomation.errors.modelUnavailable"
    )
  );
});

it("explains a scheduled run's missing source model in Recent Result", async () => {
  vi.mocked(agentAutomationService.runs).mockResolvedValue({
    ...runs,
    items: [
      {
        ...runs.items[0],
        status: "FAILED",
        trigger_type: "SCHEDULED",
        assistant_message_id: null,
        error_code: "AUTOMATION_MODEL_UNAVAILABLE",
        error_message: "Select a model and try again.",
      },
    ],
  } as never);
  await openPage();
  fireEvent.click(eye());
  expect(
    await screen.findByText("agentAutomation.errors.modelUnavailable")
  ).toBeVisible();
});
