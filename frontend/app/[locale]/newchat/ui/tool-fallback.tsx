// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import type { SourceAttributes } from "@/types/source";
import {
  buildCitationDisplayIndexMap,
  getCitationKey,
  withCitationDisplayIndices,
} from "@/lib/citationDisplay";

import { memo } from "react";
import { useTranslation } from "react-i18next";
import type { SandboxExecution } from "@/lib/sandboxExecution";
import { useSourcesPanelActions } from "./sources-panel-context";
import type { PanelSourceItem } from "./sources-panel";
import {
  AlertCircleIcon,
  CheckIcon,
  LoaderIcon,
  XCircleIcon,
} from "lucide-react";
import {
  useAuiState,
  type ToolCallMessagePartStatus,
  type ToolCallMessagePartProps,
  type ToolCallMessagePartComponent,
} from "@assistant-ui/react";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { cn } from "@/lib/utils";
import { SourceIcon, SourceTitle } from "./sources";
import { useToolDisplayNames } from "@/hooks/agent/useToolDisplayNames";

const statusIconMap: Record<string, typeof LoaderIcon> = {
  running: LoaderIcon,
  complete: CheckIcon,
  incomplete: XCircleIcon,
  "requires-action": AlertCircleIcon,
};

export type ToolFallbackRootProps = Omit<
  React.ComponentProps<"div">,
  "open" | "onOpenChange"
> & {
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  defaultOpen?: boolean;
};

function ToolFallbackRoot({
  className,
  children,
  ...props
}: ToolFallbackRootProps) {
  return (
    <Collapsible className={cn("mb-4 w-full", className)} {...props}>
      {children}
    </Collapsible>
  );
}

function memoryStatus(
  status: ToolCallMessagePartStatus | undefined,
  result: unknown
) {
  if (status?.type === "incomplete") {
    return status.reason === "cancelled" ? "memoryCancelled" : "memoryFailed";
  }
  if (typeof result === "string") {
    const text = result.trim();
    if (text.startsWith("Memory search failed")) return "memoryFailed";
    if (text.startsWith("Vector memory unavailable")) return "memoryUnavailable";
    if (text === "No relevant memories found.") return "memoryEmpty";
  }
  return status?.type === "running" ? "memoryRetrieving" : "memoryRetrieved";
}

function ToolFallbackTrigger({
  toolName,
  status,
  memory,
  className,
  ...props
}: React.ComponentProps<"button"> & {
  toolName: string;
  memory?: ReturnType<typeof memoryStatus>;
  status?: ToolCallMessagePartStatus;
}) {
  const { t } = useTranslation();
  const statusType = status?.type ?? "complete";
  const isRunning = statusType === "running";
  const isCancelled =
    status?.type === "incomplete" && status.reason === "cancelled";

  const Icon =
    memory === "memoryUnavailable" || memory === "memoryFailed"
      ? AlertCircleIcon
      : statusIconMap[statusType];
  const label = isCancelled ? "Cancelled tool" : "Used tool";
  const memoryLabel = memory ? t(`chatStreamHandler.${memory}`) : undefined;

  return (
    <CollapsibleTrigger asChild>
      <button
        aria-label={memoryLabel}
        className={cn(
          "flex w-full cursor-pointer items-center gap-2 rounded-lg border px-4 py-2 text-sm font-medium hover:bg-muted/50",
          className
        )}
        {...props}
      >
        <Icon className={cn("size-4", isRunning && "animate-spin")} />
        {memory ? (
          <span role="status">{memoryLabel}</span>
        ) : (
          <span>
            {label}: {toolName}
          </span>
        )}
        {isRunning && !memory && (
          <span className="ml-auto text-xs text-muted-foreground">
            {label}: {toolName}
          </span>
        )}
      </button>
    </CollapsibleTrigger>
  );
}

function ToolFallbackContent({
  className,
  children,
  ...props
}: React.ComponentProps<"div">) {
  return (
    <CollapsibleContent>
      <div
        className={cn("rounded-b-lg border border-t-0 p-4", className)}
        {...props}
      >
        {children}
      </div>
    </CollapsibleContent>
  );
}

function ToolFallbackArgs({
  argsText,
  className,
  ...props
}: React.ComponentProps<"div"> & {
  argsText?: string;
}) {
  if (!argsText) return null;

  return (
    <div className={cn("mb-2", className)} {...props}>
      <div className="mb-1 text-xs font-medium text-muted-foreground">
        Arguments:
      </div>
      <pre className="overflow-x-auto rounded bg-muted p-2 text-xs">
        {argsText}
      </pre>
    </div>
  );
}

function ToolFallbackResult({
  result,
  className,
  ...props
}: React.ComponentProps<"div"> & {
  result?: unknown;
}) {
  if (result === undefined || result === "") return null;

  return (
    <div className={cn("", className)} {...props}>
      <div className="mb-1 text-xs font-medium text-muted-foreground">
        Result:
      </div>
      <pre className="overflow-x-auto rounded bg-muted p-2 text-xs">
        {typeof result === "string" ? result : JSON.stringify(result, null, 2)}
      </pre>
    </div>
  );
}

function ToolFallbackError({
  status,
  className,
  ...props
}: React.ComponentProps<"div"> & {
  status?: ToolCallMessagePartStatus;
}) {
  if (status?.type !== "incomplete") return null;

  const error = status.error;
  const errorText = error
    ? typeof error === "string"
      ? error
      : JSON.stringify(error)
    : null;

  if (!errorText) return null;

  const isCancelled = status.reason === "cancelled";
  const headerText = isCancelled ? "Cancelled reason:" : "Error:";

  return (
    <div className={cn("mt-2 text-destructive", className)} {...props}>
      <div className="mb-1 text-xs font-medium">{headerText}</div>
      <pre className="overflow-x-auto rounded bg-destructive/10 p-2 text-xs">
        {errorText}
      </pre>
    </div>
  );
}

type ToolSearchSource = SourceAttributes & {
  url?: string;
  title?: string;
  text?: string;
  sourceType?: string;
  filename?: string;
  sourceFile?: string;
  objectName?: string;
  publishedDate?: string;
  retrievalHighlightTerms?: string[];
  downloadUrl?: string;
  citeIndex?: number;
  toolSign?: string;
  isImage?: boolean;
};

function ToolFallbackSearchContent({
  searchContent,
  className,
  ...props
}: React.ComponentProps<"div"> & {
  searchContent?: ToolSearchSource[];
}) {
  const { open } = useSourcesPanelActions();
  const messageId = useAuiState((s) => s.message.id);
  const content = useAuiState((s) => s.message.content) as readonly {
    type?: string;
    text?: unknown;
    citeIndex?: number;
    toolSign?: string;
  }[];
  const regularSources = (searchContent ?? []).filter((item) => !item.isImage);
  const panelSources: PanelSourceItem[] = regularSources.map((item, index) => ({
    sourceType:
      item.sourceType === "file" ||
      item.sourceType === "document" ||
      item.filename ||
      item.objectName
        ? "document"
        : "url",
    url: item.url,
    title: item.title || item.filename || item.sourceFile || item.url,
    text: item.text,
    filename: item.filename || item.sourceFile,
    objectName: item.objectName,
    publishedDate: item.publishedDate,
    retrievalHighlightTerms: item.retrievalHighlightTerms,
    downloadUrl: item.downloadUrl,
    citeIndex: item.citeIndex ?? index,
    toolSign: item.toolSign,
    searchType: item.searchType,
    sourceMetadata: item.sourceMetadata,
    sourceReference: item.sourceReference,
    fileRef: item.fileRef,
    imageRef: item.imageRef,
    legacyImageRef: item.legacyImageRef,
    sourceLocation: item.sourceLocation,
  }));
  const numberedSources = withCitationDisplayIndices(
    panelSources,
    buildCitationDisplayIndexMap(content, [
      ...content.filter((part) => part.type === "source"),
      ...panelSources,
    ])
  );
  if (regularSources.length === 0) return null;

  return (
    <div className={cn("mt-2", className)} {...props}>
      <div className="mb-1 text-xs font-medium text-muted-foreground">
        Sources:
      </div>
      {regularSources.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5">
          {regularSources.map((item, index) => {
            return (
              <button
                key={`src-${item.url}-${index}`}
                type="button"
                className="inline-flex"
                onClick={() =>
                  open({
                    messageId,
                    groupId: `tool-search-${index}`,
                    sources: numberedSources,
                    images: [],
                    selectedCitationKey: getCitationKey(panelSources[index]),
                  })
                }
              >
                <span className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border bg-secondary px-2 py-1 text-xs text-secondary-foreground transition-colors hover:bg-secondary/80">
                  <SourceIcon url={item.url || ""} />
                  <SourceTitle>
                    {item.title || item.url || "Source"}
                  </SourceTitle>
                </span>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

export function SandboxDetails({ receipt }: { receipt: SandboxExecution }) {
  const { t } = useTranslation();
  const label = (key: string) => t("chat.sandbox." + key);
  const rows = [
    [
      label("status"),
      label(
        receipt.phase === "not_dispatched"
          ? "not_dispatched"
          : receipt.phase === "unconfirmed"
            ? "unconfirmed"
            : receipt.status
      ),
    ],
    ...(receipt.phase === "not_dispatched"
      ? [[label("reason"), label(receipt.status)]]
      : []),
    ...(receipt.instance
      ? [
          [
            label("target"),
            [
              receipt.level === "docker" ? "Docker" : "Kubernetes",
              receipt.scope?.toUpperCase(),
              receipt.instance,
            ].join(" · "),
          ],
        ]
      : []),
    ...(receipt.command
      ? [
          [
            label("method"),
            [
              label(
                receipt.method === "native"
                  ? "native"
                  : receipt.command === "ls"
                    ? "listing"
                    : "file"
              ),
              receipt.command,
            ].join(" · "),
          ],
        ]
      : []),
    ...(receipt.elapsed_ms != null
      ? [[label("duration"), receipt.elapsed_ms + " ms"]]
      : []),
    ...(receipt.exit_code != null
      ? [[label("exit"), String(receipt.exit_code)]]
      : []),
    ...(receipt.mutation ? [[label("mutation"), label(receipt.mutation)]] : []),
  ];
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 px-4 py-2 text-sm">
      {rows.map(([key, value]) => (
        <div key={key} className="contents">
          <dt className="text-muted-foreground">{key}</dt>
          <dd className="min-w-0 break-words">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

const ToolFallbackImpl = ({
  toolName,
  argsText,
  result,
  status,
  isError,
  searchContent,
  sandboxExecution,
}: ToolCallMessagePartProps & {
  sandboxExecution?: SandboxExecution;
  searchContent?: ToolSearchSource[];
}) => {
  const resolveToolName = useToolDisplayNames();
  const displayToolName = resolveToolName(toolName);
  const hasErrorDetail =
    status?.type === "incomplete" &&
    status.reason === "error" &&
    Boolean(status.error);
  const displayStatus: ToolCallMessagePartStatus | undefined =
    isError && !hasErrorDetail
      ? {
          type: "incomplete",
          reason: "error",
          error:
            typeof result === "string" && result
              ? result
              : "Tool execution failed",
        }
      : status;
  const resultRepeatsError =
    displayStatus?.type === "incomplete" &&
    displayStatus.reason === "error" &&
    typeof result === "string" &&
    displayStatus.error === result;
  const isCancelled =
    displayStatus?.type === "incomplete" &&
    displayStatus.reason === "cancelled";

  return (
    <ToolFallbackRoot>
      <ToolFallbackTrigger
        toolName={displayToolName}
        status={displayStatus}
        memory={
          toolName === "search_memory"
            ? memoryStatus(displayStatus, result)
            : undefined
        }
      />
      {(!isCancelled || sandboxExecution) && (
        <ToolFallbackContent>
          {sandboxExecution && <SandboxDetails receipt={sandboxExecution} />}
          {toolName !== "run_sandbox_command" && <ToolFallbackArgs argsText={argsText} />}
          {!resultRepeatsError && <ToolFallbackResult result={result} />}
          <ToolFallbackSearchContent searchContent={searchContent} />
          <ToolFallbackError status={displayStatus} />
        </ToolFallbackContent>
      )}
    </ToolFallbackRoot>
  );
};

const ToolFallback = memo(
  ToolFallbackImpl
) as unknown as ToolCallMessagePartComponent & {
  Root: typeof ToolFallbackRoot;
  Trigger: typeof ToolFallbackTrigger;
  Content: typeof ToolFallbackContent;
  Args: typeof ToolFallbackArgs;
  Result: typeof ToolFallbackResult;
  Error: typeof ToolFallbackError;
  SearchContent: typeof ToolFallbackSearchContent;
};

ToolFallback.displayName = "ToolFallback";
ToolFallback.Root = ToolFallbackRoot;
ToolFallback.Trigger = ToolFallbackTrigger;
ToolFallback.Content = ToolFallbackContent;
ToolFallback.Args = ToolFallbackArgs;
ToolFallback.Result = ToolFallbackResult;
ToolFallback.Error = ToolFallbackError;
ToolFallback.SearchContent = ToolFallbackSearchContent;

export { ToolFallback };
