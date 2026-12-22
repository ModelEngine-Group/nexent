// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import React from "react";
import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import {
  base,
  chooseFiles,
  deferred,
  expandSection,
  fillBasic,
  identity,
  kb,
  matching,
  models,
  mount,
  prompt,
  reply,
  select,
  server,
  settle,
  t,
  UploadTransport,
} from "../../infra/automation/d1/frontend/aidp-fixtures";
import AidpCreateKbPage from "@/ext_components/aidp/pages/knowledge-create/AidpCreateKbPage";
import AidpUpdateKbModal from "@/ext_components/aidp/pages/knowledge-files/AidpUpdateKbModal";
import AidpImportDrawer from "@/ext_components/aidp/features/file-import/AidpImportDrawer";

const permissionPath = "/api/aidp-mgmt/aidp-permissions/kb-a";
const submit = () =>
  fireEvent.click(document.querySelector("footer button.ant-btn-primary")!);
async function createReady() {
  mount(<AidpCreateKbPage />);
  await fillReady();
}
async function fillReady() {
  fillBasic();
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: t("aidpKnowledge.createSubmit") }),
    ).toBeEnabled(),
  );
}
const enableGraph = () =>
  fireEvent.click(document.getElementById("is_exist_graph")!);
const enableVlm = async () => {
  fireEvent.click(
    screen.getByRole("switch", {
      name: t("aidpKnowledge.createCaptionEnable"),
    }),
  );
  await settle();
};
const importFiles = () =>
  mount(
    <AidpImportDrawer
      open
      title="Import"
      knowledgeBase={kb}
      onClose={() => {}}
    />,
  );

describe("UT-FE-AUTO-BA4BBC902BC06BE6", () => {
  it("required fields block requests and USER submits private defaults once", async () => {
    const pending = deferred<Response>();
    const original = server.handler;
    server.handler = (request) =>
      request.method === "POST" ? pending.promise : original(request);
    mount(<AidpCreateKbPage />);
    const create = screen.getByRole("button", {
      name: t("aidpKnowledge.createSubmit"),
    });
    expect(create).toBeDisabled();
    fillBasic("Invalid%");
    await screen.findByText(t("aidpKnowledge.kbNameInvalid"));
    expect(create).toBeDisabled();
    submit();
    expect(matching(base, "POST")).toHaveLength(0);
    expect(
      screen.queryByText(t("aidpKnowledge.createIngroupPermission")),
    ).toBeNull();
    await fillReady();
    enableGraph();
    await waitFor(() =>
      expect(document.getElementById("graph_prompt_text")).toHaveValue(
        prompt("chinese", "常规"),
      ),
    );
    enableGraph();
    expandSection("vector");
    await enableVlm();
    await enableVlm();
    expandSection("retrieval");
    const topk = screen.getByRole("spinbutton", {
      name: t("aidpKnowledge.createTopk"),
    });
    fireEvent.change(topk, { target: { value: "1.5" } });
    fireEvent.blur(topk);
    await screen.findByText(t("aidpKnowledge.validation.topK"));
    expect(create).toBeDisabled();
    fireEvent.change(topk, { target: { value: "2" } });
    await waitFor(() => expect(create).toBeEnabled());
    submit();
    submit();
    await waitFor(() => expect(matching(base, "POST")).toHaveLength(1));
    expect(matching(base, "POST")[0].body).toMatchObject({
      name: "CreatedKnowledge",
      description: "Description",
      embedding_model: "embed-a",
      chunk_token_num: 512,
      chunk_overlap_num: 51,
      topk: 2,
      similarity: 0,
      is_personal: 0,
      caption_enable: 0,
      vlm_model: "",
      is_exist_graph: false,
      ingroup_permission: "PRIVATE",
      group_ids: [],
    });
    expect(matching(base, "POST")[0].body.graph_config).toBeUndefined();
    await act(async () =>
      pending.resolve(reply({ ...kb, kds_id: "created-kb" })),
    );
    await waitFor(() =>
      expect(identity.push).toHaveBeenCalledWith(
        "/zh/knowledges/detail?kb=created-kb",
      ),
    );
  });
  it.each(["READ_ONLY", "EDIT"])(
    "shared %s creation requires groups and submits the selected group",
    async (permission) => {
      identity.user!.role = "SU";
      const original = server.handler;
      server.handler = (request) =>
        request.method === "POST" ? reply(kb) : original(request);
      await createReady();
      if (permission === "EDIT")
        await select(
          "ingroup_permission",
          t("aidpKnowledge.createIngroupPermissionEdit"),
        );
      submit();
      await screen.findByText(t("aidpKnowledge.createAccessGroupsRequired"));
      expect(matching(base, "POST")).toHaveLength(0);
      await select("group_ids", "Group A");
      submit();
      await waitFor(() => expect(matching(base, "POST")).toHaveLength(1));
      expect(matching(base, "POST")[0].body).toMatchObject({
        ingroup_permission: permission,
        group_ids: [1],
      });
    },
  );
  it("typed models and language/domain templates reach the create payload", async () => {
    const original = server.handler;
    server.handler = (request) =>
      request.method === "POST" ? reply(kb) : original(request);
    await createReady();
    enableGraph();
    expandSection("graph");
    await waitFor(() =>
      expect(document.getElementById("graph_prompt_text")).toHaveValue(
        prompt("chinese", "常规"),
      ),
    );
    const request = matching("/api/aidp-mgmt/models")[0];
    expect(request.url.searchParams.get("service")).toBe("");
    expect(request.url.searchParams.get("app")).toBe("KnowledgeBase");
    await select("graph_domain", t("aidpKnowledge.createGraphDomainMedical"));
    await waitFor(() =>
      expect(document.getElementById("graph_prompt_text")).toHaveValue(
        prompt("chinese", "医疗"),
      ),
    );
    await select(
      "graph_prompt_language",
      t("aidpKnowledge.createGraphPromptEn"),
    );
    await waitFor(() =>
      expect(document.getElementById("graph_prompt_text")).toHaveValue(
        prompt("english", "医疗"),
      ),
    );
    fireEvent.change(document.getElementById("graph_prompt_text")!, {
      target: { value: "Custom prompt" },
    });
    fireEvent.click(
      screen.getByRole("button", {
        name: t("aidpKnowledge.createGraphUseDefaultPrompt"),
      }),
    );
    expect(document.getElementById("graph_prompt_text")).toHaveValue(
      prompt("english", "医疗"),
    );
    expandSection("vector");
    await enableVlm();
    expect(document.getElementById("aidp-create-vlm-model")).toBeEnabled();
    expect(
      document.querySelector("#embedding_model")!.closest(".ant-select"),
    ).toHaveTextContent("Vector A");
    expect(
      document.querySelector("#llm_model_name")!.closest(".ant-select"),
    ).toHaveTextContent("Language A");
    expect(
      document.querySelector("#aidp-create-vlm-model")!.closest(".ant-select"),
    ).toHaveTextContent("Vision A");
    for (const id of [
      "graph_thinking",
      "graph_synonym_merge",
      "graph_disambiguation",
    ])
      await select(id, t("aidpKnowledge.createYes"));
    submit();
    await waitFor(() => expect(matching(base, "POST")).toHaveLength(1));
    expect(matching(base, "POST")[0].body).toMatchObject({
      embedding_model: "embed-a",
      caption_enable: 1,
      vlm_model: "vlm-a",
      is_exist_graph: true,
      graph_config: {
        domain: "医疗",
        prompt_language: "英文",
        prompt_text: prompt("english", "医疗"),
        llm_model_name: "llm-a",
        no_think_mode: "否",
        retrieve_subgraph_hop: "2",
        synonym_merge_enable: "是",
        disambiguation_enable: "是",
      },
    });
  });
  it("missing VLM cannot submit a fabricated model", async () => {
    const original = server.handler;
    server.handler = (request) =>
      request.url.pathname === "/api/aidp-mgmt/models"
        ? reply({
            models: models.models.filter((model) => model.model_type !== "vlm"),
          })
        : original(request);
    await createReady();
    expandSection("vector");
    await enableVlm();
    submit();
    await waitFor(() =>
      expect(document.getElementById("aidp-create-vlm-model")).toHaveAttribute(
        "aria-invalid",
        "true",
      ),
    );
    expect(matching(base, "POST")).toHaveLength(0);
  });
  it("create business error preserves the message and does not navigate", async () => {
    const original = server.handler;
    server.handler = (request) =>
      request.method === "POST"
        ? reply(
            { code: "130502", message: "upstream configuration error" },
            400,
          )
        : original(request);
    await createReady();
    submit();
    await screen.findByText("upstream configuration error");
    expect(identity.push).not.toHaveBeenCalled();
    expect(matching(base, "POST")).toHaveLength(1);
  });
  it.each(["models", "graph-template"])(
    "%s fetch failure blocks creation with its business error",
    async (endpoint) => {
      const original = server.handler;
      const path =
        endpoint === "models"
          ? "/api/aidp-mgmt/models"
          : base + "/graph-template";
      server.handler = (request) =>
        request.url.pathname === path
          ? reply({ code: "130503", message: "provider unavailable" }, 503)
          : original(request);
      if (endpoint === "models") mount(<AidpCreateKbPage />);
      else {
        await createReady();
        enableGraph();
      }
      await screen.findByText(t("errorCode.130503"));
      expect(
        document.querySelector("footer button.ant-btn-primary"),
      ).toBeDisabled();
      submit();
      expect(matching(base, "POST")).toHaveLength(0);
    },
  );
  it("update preserves no-change and metadata failure behavior", async () => {
    const results: (typeof kb)[] = [];
    const modal = () => (
      <AidpUpdateKbModal
        open
        mode="metadata"
        knowledgeBase={kb}
        onCancel={() => {}}
        onSuccess={(value) => results.push(value)}
      />
    );
    const view = mount(modal());
    await waitFor(() =>
      expect(screen.getByRole("button", { name: t("common.confirm") })).toBeEnabled(),
    );
    fireEvent.click(screen.getByRole("button", { name: t("common.confirm") }));
    await waitFor(() => expect(results).toHaveLength(1));
    expect(matching(permissionPath, "PATCH")).toHaveLength(0);
    expect(results[0]).toEqual(kb);
    view.unmount();
    server.handler = () =>
      reply({ metadata_status: "failed", permissions_saved: true });
    mount(modal());
    const nameInput = screen.getByPlaceholderText(
      t("aidpKnowledge.kbNamePlaceholder"),
    );
    await waitFor(() => expect(nameInput).toHaveValue(kb.kds_name));
    fireEvent.change(nameInput, { target: { value: "ChangedName" } });
    await waitFor(() =>
      expect(screen.getByRole("button", { name: t("common.confirm") })).toBeEnabled(),
    );
    fireEvent.click(screen.getByRole("button", { name: t("common.confirm") }));
    await waitFor(() => expect(results).toHaveLength(2));
    expect(matching(permissionPath, "PATCH")[0].body).toEqual({
      name: "ChangedName",
      ingroup_permission: "PRIVATE",
      group_ids: [],
    });
    expect(results[1]).toMatchObject({
      kds_name: kb.kds_name,
      description: kb.description,
    });
    await screen.findByText(t("aidpKnowledge.updateKbMetadataFailed"));
  });
  it("permission-only update clears groups without submitting metadata", async () => {
    identity.user!.role = "SU";
    const results: (typeof kb)[] = [];
    server.handler = () =>
      reply({ metadata_status: "not_requested", permissions_saved: true });
    mount(
      <AidpUpdateKbModal
        open
        mode="permissions"
        knowledgeBase={{
          ...kb,
          ingroup_permission: "READ_ONLY",
          group_ids: [1],
        }}
        onCancel={() => {}}
        onSuccess={(value) => results.push(value)}
      />,
    );
    await select(
      "ingroup_permission",
      t("aidpKnowledge.createIngroupPermissionPrivate"),
    );
    fireEvent.click(screen.getByRole("button", { name: t("common.confirm") }));
    await waitFor(() => expect(results).toHaveLength(1));
    expect(matching(permissionPath, "PATCH")[0].body).toEqual({
      ingroup_permission: "PRIVATE",
      group_ids: [],
    });
  });
  it("queues files on import and shows per-file outcomes in the upload center", async () => {
    const closes: number[] = [];
    mount(
      <AidpImportDrawer
        open
        title="Import"
        knowledgeBase={kb}
        onClose={() => closes.push(1)}
      />,
    );
    await chooseFiles([
      new File(["a".repeat(1024)], "good.txt"),
      new File(["b"], "bad.txt"),
    ]);
    fireEvent.click(
      screen.getByRole("button", { name: t("aidpKnowledge.importAction") }),
    );
    await waitFor(() => expect(UploadTransport.sent).toHaveLength(1));
    const xhr = UploadTransport.sent[0];
    expect(
      xhr.body.getAll("files").map((value) => (value as File).name),
    ).toEqual(["good.txt", "bad.txt"]);
    expect(xhr.headers).not.toHaveProperty("Content-Type");
    expect(xhr.headers).not.toHaveProperty("api_key");
    expect(closes).toHaveLength(1);

    await act(async () =>
      xhr.complete({
        summary: { total: 2, success: 1, failed: 1 },
        success_list: [{ file_name: "good.txt" }],
        failed_list: [{ file_name: "bad.txt", reason_zh: "Per-file rejected" }],
      }),
    );
    await screen.findByText("Per-file rejected");
    expect(
      screen.getAllByText(t("uploadCenter.statusUploadFailed")).length,
    ).toBeGreaterThan(0);
    expect(
      screen.getAllByText(t("uploadCenter.statusSuccess")).length,
    ).toBeGreaterThan(0);
    const retry = screen.getByRole("button", { name: /重试上传失败/ });
    fireEvent.click(retry);
    await waitFor(() => expect(UploadTransport.sent).toHaveLength(2));
    expect(
      UploadTransport.sent[1].body
        .getAll("files")
        .map((value) => (value as File).name),
    ).toEqual(["bad.txt"]);
    await act(async () =>
      UploadTransport.sent[1].complete({
        summary: { total: 1, success: 1, failed: 0 },
        success_list: [{ file_name: "bad.txt" }],
        failed_list: [],
      }),
    );
    await waitFor(() =>
      expect(
        screen.queryByText(t("uploadCenter.statusUploadFailed")),
      ).toBeNull(),
    );
    fireEvent.click(
      screen.getByRole("button", { name: t("uploadCenter.close") }),
    );
    expect(
      screen.queryByRole("region", { name: t("uploadCenter.title") }),
    ).toBeNull();
  });
  it.each([
    [
      "business-code",
      JSON.stringify({ code: "130502", message: "raw configuration error" }),
      "raw configuration error",
    ],
    ["raw-text", "Gateway unavailable", "Gateway unavailable"],
    [
      "upstream-reason",
      JSON.stringify({
        message: "Outer error",
        details: { upstream_reason: "Provider rejected file" },
      }),
      "Provider rejected file",
    ],
    [
      "message",
      JSON.stringify({ message: "File service failed" }),
      "File service failed",
    ],
  ])(
    "upload %s failure stays in the upload center",
    async (_kind, response, expected) => {
      importFiles();
      await chooseFiles([new File(["x"], "failed.txt")]);
      fireEvent.click(
        screen.getByRole("button", {
          name: t("aidpKnowledge.importAction"),
        }),
      );
      await waitFor(() => expect(UploadTransport.sent).toHaveLength(1));
      await act(async () => UploadTransport.sent[0].complete(response, 500));
      await screen.findByText(t(expected));
      expect(
        screen.getByRole("button", { name: /重试上传失败/ }),
      ).toBeEnabled();
    },
  );
  it("validation failures stay in the upload center without being sent", async () => {
    importFiles();
    const sized = (name: string, size: number) =>
      Object.defineProperty(new File(["x"], name), "size", { value: size });
    const valid = ["json", "md", "html"].map((ext) =>
      sized(`valid.${ext}`, 20 * 1024 * 1024),
    );
    const oversized = ["json", "md", "html"].map((ext) =>
      sized(`large.${ext}`, 20 * 1024 * 1024 + 1),
    );
    await chooseFiles([
      ...valid,
      valid[0],
      ...oversized,
      new File(["x"], "invalid.exe"),
    ]);
    fireEvent.click(
      screen.getByRole("button", { name: t("aidpKnowledge.importAction") }),
    );
    await waitFor(() => expect(UploadTransport.sent).toHaveLength(1));
    expect(
      UploadTransport.sent[0].body
        .getAll("files")
        .map((value) => (value as File).name),
    ).toEqual(valid.map((value) => value.name));
    expect(screen.getByText(/large\.json 超过 20 MB/)).toBeInTheDocument();
    expect(
      screen.getByText(/不支持的文件类型：invalid\.exe/),
    ).toBeInTheDocument();
  });
  it("selection over 50 files is split into batches", async () => {
    importFiles();
    const files = Array.from(
      { length: 51 },
      (_, index) => new File(["x".repeat(index === 50 ? 51200 : 1024)], `file-${index}.txt`),
    );
    await chooseFiles(files);
    const clock = vi.spyOn(performance, "now").mockReturnValue(1000);
    const headline = (processed: number, eta: string) =>
      t("uploadCenter.importingHeadline", { processed, total: 51, eta });
    try {
      fireEvent.click(
        screen.getByRole("button", { name: t("aidpKnowledge.importAction") }),
      );
      await waitFor(() => expect(UploadTransport.sent).toHaveLength(1));
      const first = UploadTransport.sent[0];
      expect(first.body.getAll("files")).toHaveLength(50);

      // At 1 KiB per 3 seconds, 99 KiB remain to send and 100 KiB to forward.
      clock.mockReturnValue(3000);
      await act(async () => first.progress(800, 60000));
      expect(
        screen.getByText(headline(0, t("uploadCenter.etaCalculating"))),
      ).toBeInTheDocument();
      clock.mockReturnValue(4000);
      await act(async () => first.progress(1200, 60000));
      expect(
        screen.getByText(headline(0, t("uploadCenter.etaMinutes", { minutes: 10 }))),
      ).toBeInTheDocument();
      clock.mockReturnValue(151000);
      await act(async () => first.upload.onload?.());
      expect(screen.getByText("25%")).toBeInTheDocument();
      expect(screen.getAllByText(t("uploadCenter.processing"))).toHaveLength(50);
      expect(
        screen.getByText(headline(0, t("uploadCenter.etaMinutes", { minutes: 8 }))),
      ).toBeInTheDocument();

      // The server leg advances without a browser progress event.
      clock.mockReturnValue(211000);
      await screen.findByText(
        headline(0, t("uploadCenter.etaMinutes", { minutes: 7 })),
        {},
        { timeout: 2500 },
      );
      expect(screen.getByText("35%")).toBeInTheDocument();

      // The first 50 KiB has waited 240 s instead of 150 s. The queue
      // includes a 15 s extension, 150 s to send and 240 s to forward.
      clock.mockReturnValue(391000);
      await screen.findByText("50%", {}, { timeout: 2500 });
      expect(
        screen.getByText(headline(0, t("uploadCenter.etaMinutes", { minutes: 7 }))),
      ).toBeInTheDocument();

      const abort = vi.spyOn(first, "abort");
      fireEvent.click(
        screen.getByRole("button", { name: t("uploadCenter.cancelQueued") }),
      );
      expect(abort).not.toHaveBeenCalled();
      expect(screen.queryByText(t("uploadCenter.cancelQueued"))).toBeNull();
      expect(screen.queryByText(t("uploadCenter.cancelTask"))).toBeNull();
      expect(screen.getAllByText(t("uploadCenter.statusCancelled")).length).toBeGreaterThan(0);
      fireEvent.click(screen.getByRole("button", { name: /重试上传失败/ }));
      expect(UploadTransport.sent).toHaveLength(1);

      // The second batch has the same byte size as the first.
      await act(async () =>
        first.complete({
          summary: { total: 50, success: 50, failed: 0 },
          success_list: files
            .slice(0, 50)
            .map((file) => ({ file_name: file.name })),
          failed_list: [],
        }),
      );
      await waitFor(() => expect(UploadTransport.sent).toHaveLength(2));
      const second = UploadTransport.sent[1];
      expect(second.body.getAll("files")).toEqual([files[50]]);
      expect(
        screen.getByText(headline(50, t("uploadCenter.etaMinutes", { minutes: 7 }))),
      ).toBeInTheDocument();
      // The browser can finish the request without a final progress event.
      clock.mockReturnValue(541000);
      await act(async () => second.upload.onload?.());
      expect(screen.getByText("75%")).toBeInTheDocument();
      expect(
        screen.getByText(headline(50, t("uploadCenter.etaMinutes", { minutes: 4 }))),
      ).toBeInTheDocument();
      clock.mockReturnValue(862000);
      await screen.findByText("99%", {}, { timeout: 2500 });
      expect(
        screen.getByText(headline(50, t("uploadCenter.etaLessThanMinute"))),
      ).toBeInTheDocument();
      expect(screen.queryByText(t("uploadCenter.cancelTask"))).toBeNull();
      expect(screen.queryByText(t("uploadCenter.cancelQueued"))).toBeNull();
      await act(async () =>
        second.complete({
          summary: { total: 1, success: 1, failed: 0 },
          success_list: [{ file_name: files[50].name }],
          failed_list: [],
        }),
      );
      expect(
        screen.getByText(t("uploadCenter.successHeadline", { success: 51, total: 51 })),
      ).toBeInTheDocument();
    } finally {
      clock.mockRestore();
    }
  });
});
