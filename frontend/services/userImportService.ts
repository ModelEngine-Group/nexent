// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { fetchWithAuth } from "@/lib/auth";
import { API_ENDPOINTS } from "./api";

type ImportAction = "create" | "update" | "problem";

export interface UserImportIssue {
  code: string;
  value?: string;
}

export interface UserImportRow {
  line?: number;
  name: string;
  email: string;
  roles: string;
  groups: string;
  action: ImportAction;
  issues?: UserImportIssue[];
  password?: string;
}

export interface UserImportBatch {
  batch_id: string;
  summary: Record<ImportAction | "total", number>;
  rows: UserImportRow[];
  result_available?: boolean;
}

const workbookType =
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";

export async function previewUserImport(tenantId: string, workbook: File) {
  const response = await fetchWithAuth(
    API_ENDPOINTS.users.importWorkbook(tenantId, "preview"),
    {
      method: "POST",
      headers: { "Content-Type": workbookType },
      body: workbook,
    }
  );
  return (await response.json()).data as UserImportBatch;
}

export async function executeUserImport(tenantId: string, batchId: string) {
  const response = await fetchWithAuth(
    API_ENDPOINTS.users.importWorkbook(tenantId, `${batchId}/execute`),
    { method: "POST" }
  );
  return (await response.json()).data as UserImportBatch;
}

export async function closeUserImport(tenantId: string, batchId: string) {
  await fetchWithAuth(API_ENDPOINTS.users.importWorkbook(tenantId, batchId), {
    method: "DELETE",
    keepalive: true,
  });
}

export async function downloadUserImportWorkbook(
  tenantId: string,
  kind: "template" | "problems" | "result",
  batchId?: string
) {
  const response = await fetchWithAuth(
    API_ENDPOINTS.users.importWorkbook(
      tenantId,
      batchId ? `${batchId}/${kind}` : kind
    )
  );
  const url = URL.createObjectURL(await response.blob());
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `user-import-${kind}.xlsx`;
  anchor.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
