// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { API_ENDPOINTS, fetchWithErrorHandling } from "@/services/api";
import { fetchWithAuth } from "@/lib/auth";
import type {
  HostedArtifact,
  HostedConfig,
  HostedConfigInput,
  HostedDeployment,
  HostedOperation,
  HostedOperationInput,
} from "@/types/hostedAgent";

const endpoints = API_ENDPOINTS.hostedAgent;

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const response = await fetchWithAuth(url, options);
  return response.json() as Promise<T>;
}

export function hostedCapability(signal?: AbortSignal) {
  return request<{ hosted_agents_enabled: boolean }>(endpoints.capability, {
    signal,
  });
}

export function createHostedDraft(name: string, description: string) {
  return request<{ agent_id: number; draft_revision: number }>(
    endpoints.drafts,
    {
      method: "POST",
      body: JSON.stringify({ name, description }),
    }
  );
}

export function getHostedConfig(id: number, signal?: AbortSignal) {
  return request<HostedConfig>(endpoints.config(id), { signal });
}

export function saveHostedConfig(id: number, config: HostedConfigInput) {
  return request<HostedConfig>(endpoints.config(id), {
    method: "PUT",
    body: JSON.stringify(config),
  });
}

export function getHostedDeployments(id: number, signal?: AbortSignal) {
  return request<{ items: HostedDeployment[]; operations: HostedOperation[] }>(
    endpoints.deployments(id),
    { signal }
  );
}

export function submitHostedOperation(
  id: number,
  input: HostedOperationInput,
  idempotencyKey: string
) {
  return request<HostedOperation>(endpoints.operations(id), {
    method: "POST",
    headers: { "Idempotency-Key": idempotencyKey },
    body: JSON.stringify(input),
  });
}

export function getHostedSession(
  id: number,
  conversation: number,
  signal?: AbortSignal
) {
  return request<{ conversation_id: number; status: "active" | "archived" }>(
    endpoints.session(id, conversation),
    { signal }
  );
}

export function archiveHostedSession(id: number, conversation: number) {
  return request<{ conversation_id: number; status: "archived" }>(
    endpoints.archiveSession(id, conversation),
    { method: "POST" }
  );
}

export async function stopHostedTest(id: number, run: string) {
  await fetchWithAuth(endpoints.stopTest(id, run), { method: "POST" });
}

/** Use browser upload progress while preserving the common response and session handling. */
function sendImage(
  file: File,
  signal: AbortSignal,
  progress: (percent: number) => void
) {
  return (url: string, options: RequestInit) =>
    new Promise<Response>((resolve, reject) => {
      signal.throwIfAborted();
      const xhr = new XMLHttpRequest();
      xhr.open("PUT", url);
      new Headers(options.headers).forEach((value, key) =>
        xhr.setRequestHeader(key, value)
      );
      xhr.upload.onprogress = (event) => {
        if (event.lengthComputable && event.total > 0)
          progress(Math.round((100 * event.loaded) / event.total));
      };
      xhr.upload.onload = () => progress(100);
      const abort = () => xhr.abort();
      signal.addEventListener("abort", abort, { once: true });
      xhr.onloadend = () => signal.removeEventListener("abort", abort);
      xhr.onload = () =>
        resolve(new Response(xhr.responseText, { status: xhr.status }));
      xhr.onabort = () =>
        reject(new DOMException("Upload aborted", "AbortError"));
      xhr.onerror = () => reject(new TypeError("NetworkError"));
      xhr.send(file);
    });
}

export function reserveHostedImage(
  id: number,
  file: File,
  signal: AbortSignal
) {
  return request<{ upload_id: string; expires_at: string }>(
    endpoints.uploads(id),
    {
      method: "POST",
      body: JSON.stringify({ filename: file.name, size_bytes: file.size }),
      signal,
    }
  );
}

export async function uploadHostedImage(
  id: number,
  file: File,
  signal: AbortSignal,
  progress: (percent: number) => void,
  uploadId: string
) {
  const response = await fetchWithErrorHandling(
    endpoints.uploadContent(id, uploadId),
    {
      method: "PUT",
      headers: { "Content-Type": "application/octet-stream" },
      signal,
    },
    sendImage(file, signal, progress)
  );
  return response.json() as Promise<HostedArtifact>;
}
