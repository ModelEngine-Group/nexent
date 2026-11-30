// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import {
  DocumentProvider,
  useDocumentContext,
} from "../../app/[locale]/knowledges/contexts/DocumentContext";
import { DOCUMENT_ACTION_TYPES } from "@/const/knowledgeBase";
import type { Document } from "@/types/knowledgeBase";

const translate = (key: string) => key;
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: translate }) }));

const document: Document = {
  id: "docs/example.txt",
  file_id: "a".repeat(32),
  kb_id: "knowledge",
  name: "example.txt",
  type: "txt",
  size: 1,
  create_time: "2026-11-24T00:00:00Z",
  chunk_num: 0,
  token_num: 0,
  status: "FAILED",
  latest_task_id: "",
};

function setup(response: Response) {
  const request = vi.fn().mockResolvedValue(response);
  vi.stubGlobal("fetch", request);
  const { result } = renderHook(useDocumentContext, {
    wrapper: DocumentProvider,
  });
  act(() => {
    result.current.dispatch({
      type: DOCUMENT_ACTION_TYPES.FETCH_SUCCESS,
      payload: { kbId: document.kb_id, documents: [document] },
    });
  });
  return {
    result,
    request,
    remove: () =>
      result.current.deleteDocument(
        document.kb_id,
        document.id,
        document.file_id
      ),
  };
}

afterEach(() => vi.unstubAllGlobals());

it.each([
  [500, { message: "Storage is unavailable" }, 500],
  [
    409,
    {
      message: {
        code: "KNOWLEDGE_DELETION_SOURCE_UNVERIFIED",
        message: "Source unverified",
      },
    },
    "KNOWLEDGE_DELETION_SOURCE_UNVERIFIED",
  ],
] as const)(
  "propagates HTTP %i to the page and preserves the document",
  async (status, body, code) => {
    const { result, remove } = setup(Response.json(body, { status }));
    await act(async () => {
      await expect(remove()).rejects.toMatchObject({ code });
    });
    expect(result.current.state.documentsMap[document.kb_id]).toEqual([
      document,
    ]);
  }
);

it("keeps a document whose deletion is still pending", async () => {
  const { result, remove } = setup(
    Response.json({ status: "pending", deletion_pending: true })
  );
  await act(async () => {
    await expect(remove()).resolves.toBe("pending");
  });
  expect(result.current.state.documentsMap[document.kb_id]).toEqual([document]);
});

it("removes a document only after confirmed deletion", async () => {
  const { result, request, remove } = setup(
    Response.json({ status: "success" })
  );
  await act(async () => {
    await expect(remove()).resolves.toBe("success");
  });
  expect(request).toHaveBeenCalledWith(
    expect.stringContaining(`file_id=${document.file_id}`),
    expect.objectContaining({ method: "DELETE" })
  );
  expect(result.current.state.documentsMap[document.kb_id]).toEqual([]);
});
