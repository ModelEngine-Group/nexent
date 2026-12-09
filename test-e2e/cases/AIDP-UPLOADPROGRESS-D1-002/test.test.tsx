// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import React from "react";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import {
  advance,
  base,
  deferred,
  mount,
  reply,
  requests,
  server,
  settle,
  t,
} from "../../infra/automation/d1/frontend/aidp-fixtures";
import AidpKnowledgeTasksTab from "@/ext_components/aidp/pages/knowledge-files/AidpKnowledgeTasksTab";
import type { AidpDocumentItem } from "@/ext_components/aidp/shared/types/management";

const CASE_ID = "AIDP-UPLOADPROGRESS-D1-002";
const tasksPath = `${base}/kb-a/upload-tasks`;
const archivePath = (fileUuid: string) =>
  `${base}/kb-a/upload-tasks/${fileUuid}/archive`;

const uuid = (value: number) =>
  `00000000-0000-4000-8000-${String(value).padStart(12, "0")}`;

const STAGE_BASE = Math.floor(Date.now() / 1000) - 600;
const stage = (name: string, percent: number, status = "PENDING") => ({
  stage_name: name,
  progress_current: percent > 0 ? Math.round(percent) : 0,
  progress_total: percent > 0 ? 100 : 0,
  stage_progress_percent: percent,
  stage_status: status,
  start_time: STAGE_BASE,
  end_time: percent >= 100 ? STAGE_BASE + 120 : 0,
});

const task = (overrides: Partial<AidpDocumentItem>): AidpDocumentItem => ({
  file_uuid: uuid(1),
  file_ino_no: "1",
  file_name: "task.pdf",
  file_type: "pdf",
  file_size: 1024,
  status: "EXTRACTING",
  created_at: "2026-11-01T10:00:00Z",
  updated_at: "2026-11-01T10:05:00Z",
  stages: [],
  ...overrides,
});

const tasksResponse = (items: AidpDocumentItem[]) => ({
  value: items,
  total_count: items.length,
  total_reliable: true,
  has_more: false,
  stats: {
    total: items.length,
    success: items.filter((item) => item.status === "COMPLETED").length,
    extracting: items.filter((item) => item.status === "EXTRACTING").length,
    failed: items.filter((item) => item.status === "FAILED").length,
    queued: 0,
  },
  retention_days: 30,
});

const archiveResponse = (
  fileUuid: string,
  total: number,
  reason?: string
) => ({
  file_uuid: fileUuid,
  status: "COMPLETED",
  stage_durations: { ocr: total / 2, chunker: total / 2 },
  stage_progresses: { ocr: 100, chunker: 100 },
  total_duration: total,
  ...(reason ? { extraction_failure_reason: reason } : {}),
});

const mountTab = (canEdit = false) => (
  <AidpKnowledgeTasksTab
    knowledgeBaseId="kb-a"
    canEdit={canEdit}
    pollingPaused={false}
  />
);

const rowOf = (name: string) =>
  screen.getAllByText(name)[0].closest("tr")!;

const openDetail = (name: string) =>
  fireEvent.click(
    within(rowOf(name)).getByRole("button", {
      name: t("aidpKnowledge.taskDetails"),
    })
  );

const dialog = () => screen.getByRole("dialog");

describe(CASE_ID, () => {
  it("opens running detail from History without requesting the archive", async () => {
    vi.useFakeTimers();
    let percent = 30;
    server.handler = (request) => {
      if (request.url.pathname === tasksPath)
        return reply(
          tasksResponse([
            task({
              file_name: "running.pdf",
              stages: [
                stage("ocr", 100, "COMPLETED"),
                stage("chunker", percent, "RUNNING"),
                stage("embedding", 0),
                stage("vdb", 0),
                stage("graph", 0),
              ],
            }),
          ])
        );
      throw new Error(`Unhandled ${request.url.pathname}`);
    };
    mount(mountTab());
    await advance(5);
    openDetail("running.pdf");
    await advance(5);

    expect(within(dialog()).getByText(/26%/)).toBeInTheDocument();
    expect(
      within(dialog()).getByText(t("aidpKnowledge.taskStageChunker"))
    ).toBeInTheDocument();
    expect(
      within(dialog()).getAllByTestId("task-stage-timeline").length
    ).toBeGreaterThan(0);
    expect(
      requests.filter((request) => request.url.pathname.endsWith("/archive"))
    ).toHaveLength(0);

    percent = 60;
    await advance(10_000);
    await advance(5);
    expect(within(dialog()).getByText(/32%/)).toBeInTheDocument();
  });

  it("loads archive durations for terminal tasks and keeps the original failure reason", async () => {
    const completed = task({
      file_uuid: uuid(2),
      file_ino_no: "2",
      file_name: "completed.pdf",
      status: "COMPLETED",
      stages: [stage("ocr", 100, "COMPLETED"), stage("chunker", 100, "COMPLETED")],
    });
    const failed = task({
      file_uuid: uuid(3),
      file_ino_no: "3",
      file_name: "failed.pdf",
      status: "FAILED",
      stages: [
        stage("ocr", 100, "COMPLETED"),
        stage("chunker", 100, "COMPLETED"),
        stage("embedding", 40, "FAILED"),
      ],
      extraction_failure_reason: JSON.stringify({
        error_code: 1520,
        msg: "history reason",
      }),
    });
    server.handler = (request) => {
      if (request.url.pathname === tasksPath)
        return reply(tasksResponse([completed, failed]));
      if (request.url.pathname === archivePath(uuid(2)))
        return reply(archiveResponse(uuid(2), 270));
      if (request.url.pathname === archivePath(uuid(3)))
        return reply(
          archiveResponse(
            uuid(3),
            90,
            JSON.stringify({ error_code: 7, msg: "archive reason" })
          )
        );
      throw new Error(`Unhandled ${request.url.pathname}`);
    };
    mount(mountTab(true));
    await screen.findByText("completed.pdf");

    openDetail("completed.pdf");
    await screen.findByText("4m 30s");
    expect(
      within(dialog()).queryAllByTestId("task-stage-timeline")
    ).toHaveLength(0);
    expect(
      within(dialog()).getAllByTestId("task-stage-progress").length
    ).toBeGreaterThan(0);
    expect(screen.queryByText(t("aidpKnowledge.detailFailureReason"))).toBeNull();
    fireEvent.click(
      within(dialog()).getByRole("button", { name: t("common.close") })
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

    openDetail("failed.pdf");
    await screen.findByText("archive reason");
    expect(within(dialog()).getByText("7")).toBeInTheDocument();
    expect(
      within(dialog()).getByRole("button", {
        name: t("aidpKnowledge.retryTask"),
      })
    ).toBeInTheDocument();
  });

  it("degrades to History when the archive is unavailable and retries on demand", async () => {
    let attempts = 0;
    const failed = task({
      file_name: "degraded.pdf",
      status: "FAILED",
      stages: [stage("ocr", 100, "COMPLETED"), stage("chunker", 50, "FAILED")],
      extraction_failure_reason: JSON.stringify({
        error_code: 1520,
        msg: "history reason",
      }),
    });
    server.handler = (request) => {
      if (request.url.pathname === tasksPath)
        return reply(tasksResponse([failed]));
      if (request.url.pathname === archivePath(uuid(1))) {
        attempts += 1;
        return attempts === 1
          ? reply({ message: "archive not ready" }, 500)
          : reply(archiveResponse(uuid(1), 120, "archive reason"));
      }
      throw new Error(`Unhandled ${request.url.pathname}`);
    };
    mount(mountTab(true));
    await screen.findByText("degraded.pdf");
    openDetail("degraded.pdf");

    await screen.findByText(t("aidpKnowledge.taskArchiveUnavailable"));
    expect(
      within(dialog()).getByText(t("aidpKnowledge.taskStageChunker"))
    ).toBeInTheDocument();
    expect(within(dialog()).getByText("history reason")).toBeInTheDocument();

    fireEvent.click(
      within(dialog()).getByRole("button", {
        name: t("aidpKnowledge.taskArchiveRetry"),
      })
    );
    await screen.findByText("archive reason");
    expect(within(dialog()).getByText("2m")).toBeInTheDocument();
    expect(attempts).toBe(2);
  });

  it("ignores a late archive response for a previously opened same-name file", async () => {
    const first = deferred<Response>();
    const rowA = task({
      file_uuid: uuid(4),
      file_ino_no: "4",
      file_name: "same.pdf",
      status: "COMPLETED",
      stages: [stage("ocr", 100, "COMPLETED")],
    });
    const rowB = task({
      file_uuid: uuid(5),
      file_ino_no: "5",
      file_name: "same.pdf",
      status: "COMPLETED",
      stages: [stage("ocr", 100, "COMPLETED")],
    });
    server.handler = (request) => {
      if (request.url.pathname === tasksPath)
        return reply(tasksResponse([rowA, rowB]));
      if (request.url.pathname === archivePath(uuid(4))) return first.promise;
      if (request.url.pathname === archivePath(uuid(5)))
        return reply(archiveResponse(uuid(5), 60));
      throw new Error(`Unhandled ${request.url.pathname}`);
    };
    mount(mountTab());
    await screen.findAllByText("same.pdf");

    const rows = screen
      .getAllByText("same.pdf")
      .map((cell) => cell.closest("tr")!);
    fireEvent.click(
      within(rows[0]).getByRole("button", {
        name: t("aidpKnowledge.taskDetails"),
      })
    );
    await settle();
    fireEvent.click(
      within(rows[1]).getByRole("button", {
        name: t("aidpKnowledge.taskDetails"),
      })
    );
    await screen.findByText("1m");

    first.resolve(reply(archiveResponse(uuid(4), 120)));
    await settle();

    expect(within(dialog()).queryByText("2m")).toBeNull();
    expect(within(dialog()).getByText("1m")).toBeInTheDocument();
    fireEvent.click(
      within(dialog()).getByRole("button", { name: t("common.close") })
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    const before = requests.filter(
      (request) => request.url.pathname === archivePath(uuid(4))
    ).length;
    await settle();
    expect(
      requests.filter(
        (request) => request.url.pathname === archivePath(uuid(4))
      ).length
    ).toBe(before);
  });
});
