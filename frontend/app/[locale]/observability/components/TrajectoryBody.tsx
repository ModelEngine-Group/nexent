// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { App, Button, Segmented, Spin } from "antd";
import {
  ChevronDown,
  ChevronRight,
  Copy,
  Maximize2,
  Minimize2,
  WrapText,
} from "lucide-react";
import { useTranslation } from "react-i18next";
import { trajectoryService } from "@/services/trajectoryService";
import { BodyCache, invalidatesTrajectory } from "@/lib/trajectory";
import type { ContentReference } from "@/types/trajectory";
import { TrajectoryError } from "./TrajectoryFeedback";
import { modelInputRows, TrajectoryModelInput } from "./TrajectoryModelInput";
import {
  modelResultRows,
  TrajectoryModelResult,
} from "./TrajectoryModelResult";
import { ModelBodyPreview } from "./modelBodyPreview";
import { TrajectoryModelPreview } from "./TrajectoryModelPreview";

type BodyMode = "text" | "json" | "table";

interface TrajectoryBodyProps {
  reference: ContentReference;
  slot: string;
  model?: boolean;
  conversationId: string;
  nodeId: string;
  cache: BodyCache;
  onLoaded: () => void;
  onInvalidated?: (error: unknown) => void;
}

export function TrajectoryBody(props: TrajectoryBodyProps) {
  return (
    <TrajectoryBodyContent
      key={JSON.stringify([
        props.conversationId,
        props.nodeId,
        props.slot,
        props.model,
        props.reference.content_id,
        props.reference.availability,
        props.reference.complete,
      ])}
      {...props}
    />
  );
}

function TrajectoryBodyContent({
  reference,
  slot,
  model,
  conversationId,
  nodeId,
  cache,
  onLoaded,
  onInvalidated,
}: TrajectoryBodyProps) {
  const { t } = useTranslation();
  const { message } = App.useApp();
  const [collapsed, setCollapsed] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [preferredMode, setMode] = useState<BodyMode>(model ? "table" : "json");
  const [requestedPage, setPageIndex] = useState(0);
  const tableScroll = useRef<HTMLDivElement>(null);
  const [wordWrap, setWordWrap] = useState(false);
  const section = useRef<HTMLElement>(null);
  const modeScroll = useRef<{ detail: HTMLElement; top: number } | null>(null);
  const [chunk, setChunk] = useState<{
    lastOffset: number;
    next: number;
    complete: boolean;
    text: string;
    projection?: ModelBodyPreview;
  } | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const request = useRef<AbortController | null>(null);
  const retryOffset = useRef(0);
  const progress = useRef<typeof chunk>(null);
  const failed = useRef(false);
  const callbacks = useRef({ onLoaded, onInvalidated });
  useEffect(() => {
    callbacks.current = { onLoaded, onInvalidated };
  }, [onLoaded, onInvalidated]);
  const awaitingFirstChunk =
    reference.availability === "available" &&
    !reference.complete &&
    !!reference.content_id &&
    chunk === null;
  const showLoading = loading || (awaitingFirstChunk && error === null);
  const text = chunk?.text ?? reference.text ?? reference.preview ?? "";
  const complete = chunk?.complete ?? reference.complete;
  const modelSlot =
    model && (slot === "input" || slot === "output" || slot === "reasoning");
  const tableState = useMemo(() => {
    if (!model || !complete || reference.availability !== "available")
      return null;
    if (slot === "input") {
      const result = modelInputRows(text);
      return "rows" in result
        ? { preview: <TrajectoryModelInput rows={result.rows} /> }
        : result;
    }
    if (slot === "output" || slot === "reasoning") {
      const result = modelResultRows(text, slot);
      return "rows" in result
        ? {
            preview: (
              <TrajectoryModelResult
                rows={result.rows}
                name={t(`trajectory.${slot}`)}
              />
            ),
          }
        : result;
    }
    return null;
  }, [complete, model, reference.availability, slot, t, text]);
  const fullTable =
    tableState && "preview" in tableState ? tableState.preview : null;
  const fullTableUnavailable =
    tableState && "unavailable" in tableState ? tableState.unavailable : null;
  const canPageComplete =
    !!tableState && fullTableUnavailable !== "tableUnsupportedFormat";
  const inlineProjection = useMemo(() => {
    if (chunk?.projection || !canPageComplete) return null;
    const preview = new ModelBodyPreview(slot);
    preview.append(text, true);
    return preview;
  }, [chunk?.projection, canPageComplete, slot, text]);
  const page = useMemo(() => {
    const projection = chunk?.projection ?? inlineProjection;
    if (!projection) return null;
    const selected = projection.page(requestedPage);
    const index = Math.max(0, Math.min(requestedPage, selected.pageCount - 1));
    return {
      ...(index === requestedPage ? selected : projection.page(index)),
      index,
    };
  }, [chunk, inlineProjection, requestedPage]);
  const pageIndex = page?.index ?? 0;
  const usePage =
    !!page?.rows.length &&
    fullTableUnavailable !== "tableUnsupportedFormat" &&
    (!fullTable ||
      page.pageCount > 1 ||
      (chunk?.next ?? reference.byte_count ?? 0) > 1024 * 1024);
  const table = usePage ? (
    <TrajectoryModelPreview
      rows={page.rows}
      name={t(
        slot === "input" ? "trajectory.modelInput" : `trajectory.${slot}`
      )}
    />
  ) : (
    fullTable
  );
  const pendingTable =
    modelSlot &&
    !complete &&
    !!reference.content_id &&
    reference.availability === "available";
  const mode =
    preferredMode === "table" && !table && !pendingTable
      ? "json"
      : preferredMode;
  const changeMode = (value: BodyMode) => {
    if (model && value !== mode) {
      const detail = section.current?.closest<HTMLElement>(
        ".trajectory-node-detail"
      );
      if (detail) modeScroll.current = { detail, top: detail.scrollTop };
    }
    setMode(value);
  };
  useLayoutEffect(() => {
    const saved = modeScroll.current;
    if (!saved) return;
    modeScroll.current = null;
    const { detail, top } = saved;
    detail.style.removeProperty("--trajectory-mode-scroll-padding");
    // A shorter representation can make the previous position unreachable.
    const missing = top - (detail.scrollHeight - detail.clientHeight);
    if (missing > 0) {
      const viewportBottom =
        detail.getBoundingClientRect().top + detail.clientHeight;
      const contentBottom =
        detail.lastElementChild?.getBoundingClientRect().bottom ??
        viewportBottom;
      const unused = Math.max(
        0,
        viewportBottom - contentBottom - detail.scrollTop
      );
      detail.style.setProperty(
        "--trajectory-mode-scroll-padding",
        `${Math.ceil(missing + unused)}px`
      );
    }
    detail.scrollTop = top;
  }, [mode]);
  const tablePreview = mode === "table" ? table : null;
  useLayoutEffect(() => {
    if (tableScroll.current) tableScroll.current.scrollTop = 0;
  }, [pageIndex]);
  const formatted = useMemo(() => {
    if (mode !== "json") return text;
    try {
      return JSON.stringify(JSON.parse(text), null, 2);
    } catch {
      return JSON.stringify({ content: text }, null, 2);
    }
  }, [text, mode]);
  const lineNumbers = useMemo(
    () =>
      mode === "table"
        ? ""
        : Array.from(
            { length: Math.min(formatted.split("\n").length, 10000) },
            (_, index) => index + 1
          ).join("\n"),
    [formatted, mode]
  );
  const load = useCallback(
    async (offset: number) => {
      if (!reference.content_id || request.current) return;
      const controller = new AbortController();
      request.current = controller;
      retryOffset.current = offset;
      setLoading(true);
      setError(null);
      try {
        const key = `${nodeId}:${slot}:0`;
        // Each chunk is authorized by the server; the bounded cache supports local search only.
        const value = await trajectoryService.content(
          conversationId,
          reference.content_id,
          offset,
          controller.signal
        );
        if (controller.signal.aborted) return;
        if (
          value.offset !== offset ||
          !Number.isSafeInteger(value.next_offset) ||
          value.next_offset !==
            offset + new TextEncoder().encode(value.text).length ||
          (!value.complete && value.next_offset === offset)
        )
          throw { code: "invalid_parameters" };
        const accumulated =
          offset === 0
            ? value.text
            : (progress.current?.text ?? "") + value.text;
        if (!cache.set(key, accumulated, value.next_offset))
          throw { code: "body_budget_exceeded" };
        let projection =
          offset === 0 ? undefined : progress.current?.projection;
        if (modelSlot && !value.complete)
          projection ??= new ModelBodyPreview(slot);
        projection?.append(value.text, value.complete);
        const next = {
          lastOffset: offset,
          next: value.next_offset,
          text: accumulated,
          complete: value.complete,
          projection,
        };
        progress.current = next;
        failed.current = false;
        setChunk(next);
        callbacks.current.onLoaded();
      } catch (cause) {
        if (!controller.signal.aborted) {
          if (invalidatesTrajectory(cause)) {
            cache.clear();
            progress.current = null;
            retryOffset.current = 0;
            setChunk(null);
            callbacks.current.onInvalidated?.(cause);
          }
          failed.current = true;
          setError(cause);
        }
      } finally {
        if (request.current === controller && !controller.signal.aborted) {
          request.current = null;
          setLoading(false);
        }
      }
    },
    [reference.content_id, conversationId, nodeId, slot, cache, modelSlot]
  );
  useEffect(() => {
    let active = true;
    if (reference.availability === "available" && !reference.complete) {
      // Strict Mode can clean up and re-run this effect in the same task.
      queueMicrotask(() => {
        if (active) void load(0);
      });
    }
    return () => {
      active = false;
      request.current?.abort();
      request.current = null;
    };
  }, [load, reference.availability, reference.complete]);
  useEffect(() => {
    if (
      pendingTable &&
      preferredMode === "table" &&
      !collapsed &&
      !error &&
      chunk?.lastOffset === 0 &&
      !page?.rows.length
    ) {
      void load(chunk.next);
    }
  }, [pendingTable, preferredMode, collapsed, error, chunk, page, load]);
  const loadAtBottom = (element: HTMLElement) => {
    const current = progress.current;
    if (
      current &&
      !current.complete &&
      !failed.current &&
      element.scrollTop + element.clientHeight >= element.scrollHeight - 24
    )
      void load(current.next);
  };
  const copyButton = (
    <button
      className="trajectory-icon-button"
      aria-label={t("trajectory.copy")}
      disabled={
        awaitingFirstChunk || (!text && reference.availability !== "available")
      }
      onClick={() => {
        void navigator.clipboard.writeText(formatted).then(
          () => message.success(t("trajectory.copied")),
          () => message.error(t("trajectory.copyFailed"))
        );
      }}
    >
      <Copy size={14} />
    </button>
  );
  return (
    <section className="trajectory-body" ref={section} aria-busy={showLoading}>
      <header>
        <button
          aria-expanded={!collapsed}
          onClick={() => setCollapsed((value) => !value)}
        >
          {collapsed ? <ChevronRight size={12} /> : <ChevronDown size={12} />}{" "}
          {t(`trajectory.${slot}`)}
        </button>
        <div className="flex flex-wrap items-center gap-1">
          {!collapsed && tablePreview && !complete && (
            <span className="text-xs text-gray-500">
              {t("trajectory.partialContent")}
            </span>
          )}
          <Segmented<BodyMode>
            size="small"
            value={mode}
            onChange={changeMode}
            options={[
              { label: t("trajectory.text"), value: "text" },
              { label: "JSON", value: "json" },
              ...(table || pendingTable
                ? [{ label: t("trajectory.table"), value: "table" as const }]
                : []),
            ]}
          />
          {!collapsed && tablePreview && copyButton}
        </div>
      </header>
      {!collapsed &&
        tablePreview &&
        (usePage ? (
          <div
            className="trajectory-table-scroll"
            ref={tableScroll}
            tabIndex={0}
            onScroll={(event) => {
              if (pageIndex + 1 === page.pageCount)
                loadAtBottom(event.currentTarget);
            }}
            onWheel={(event) => {
              if (event.deltaY > 0 && pageIndex + 1 === page.pageCount)
                loadAtBottom(event.currentTarget);
            }}
          >
            {tablePreview}
          </div>
        ) : (
          tablePreview
        ))}
      {!collapsed && mode !== "table" && (
        <>
          {reference.availability !== "available" ? (
            <p className="p-3 text-xs text-gray-500">
              {t(`trajectory.bodyAvailability.${reference.availability}`, {
                defaultValue: t("trajectory.bodyUnavailable"),
              })}
            </p>
          ) : (
            <>
              {!awaitingFirstChunk && (
                <div className="trajectory-code-card">
                  <div className="trajectory-code-toolbar">
                    <span>{mode.toUpperCase()}</span>
                    <span
                      className="trajectory-code-meta"
                      title={t(
                        complete
                          ? "trajectory.fullContent"
                          : "trajectory.contentRange",
                        {
                          start: 0,
                          end:
                            chunk?.next ??
                            new TextEncoder().encode(text).length,
                          total: reference.byte_count ?? "—",
                        }
                      )}
                    >
                      {t("trajectory.characters", {
                        count: reference.char_count ?? Array.from(text).length,
                      })}
                      <span className="trajectory-code-actions">
                        <Button
                          type={wordWrap ? "primary" : "text"}
                          size="small"
                          icon={<WrapText size={14} />}
                          aria-label={t(
                            wordWrap
                              ? "trajectory.unwrapLines"
                              : "trajectory.wrapLines"
                          )}
                          title={t(
                            wordWrap
                              ? "trajectory.unwrapLines"
                              : "trajectory.wrapLines"
                          )}
                          aria-pressed={wordWrap}
                          disabled={reference.availability !== "available"}
                          onClick={() => setWordWrap((value) => !value)}
                        />
                        {copyButton}
                        <button
                          className="trajectory-icon-button"
                          aria-label={t(
                            expanded
                              ? "trajectory.collapseContent"
                              : "trajectory.expandContent"
                          )}
                          onClick={() => setExpanded((value) => !value)}
                        >
                          {expanded ? (
                            <Minimize2 size={13} />
                          ) : (
                            <Maximize2 size={13} />
                          )}
                        </button>
                      </span>
                    </span>
                  </div>
                  <div className="trajectory-code-scroll">
                    <pre
                      tabIndex={0}
                      onScroll={(event) => loadAtBottom(event.currentTarget)}
                      onWheel={(event) => {
                        if (event.deltaY > 0) loadAtBottom(event.currentTarget);
                      }}
                      className={[
                        expanded
                          ? "trajectory-body-full"
                          : "trajectory-body-preview",
                        wordWrap ? "is-wrapped" : "",
                      ].join(" ")}
                    >
                      <span className="trajectory-line-numbers" aria-hidden>
                        {lineNumbers}
                      </span>
                      <code>{formatted || t("trajectory.emptyBody")}</code>
                    </pre>
                  </div>
                </div>
              )}
              {!table && fullTableUnavailable && (
                <p className="p-2 text-xs text-gray-500">
                  {t(`trajectory.${fullTableUnavailable}`)}
                </p>
              )}
            </>
          )}
        </>
      )}
      {!collapsed && showLoading && (
        <div
          role="status"
          className="flex items-center gap-2 p-2 text-xs text-gray-500"
        >
          <Spin size="small" />
          {t("trajectory.loadingContent")}
        </div>
      )}
      {!collapsed && mode === "table" && page && page.pageCount > 1 && (
        <div className="flex items-center gap-2 p-2 text-xs">
          <Button
            size="small"
            disabled={pageIndex === 0}
            onClick={() => setPageIndex(pageIndex - 1)}
          >
            {t("trajectory.previousTablePage")}
          </Button>
          {t("trajectory.tablePage", {
            page: pageIndex + 1,
            pages: page.pageCount,
          })}
          <Button
            size="small"
            disabled={pageIndex + 1 >= page.pageCount}
            onClick={() => setPageIndex(pageIndex + 1)}
          >
            {t("trajectory.nextTablePage")}
          </Button>
        </div>
      )}
      {!collapsed && pendingTable && chunk && (
        <div className="flex flex-wrap items-center gap-2 p-2 text-xs text-gray-500">
          {mode === "table" && !table && (
            <span>{t("trajectory.tableAwaitingContent")}</span>
          )}
          {!loading &&
            !error &&
            (!tablePreview || pageIndex + 1 >= (page?.pageCount ?? 0)) && (
              <Button size="small" onClick={() => void load(chunk.next)}>
                {t("trajectory.loadRemainingContent")}
              </Button>
            )}
        </div>
      )}
      {!collapsed && error != null && (
        <TrajectoryError
          error={error}
          retry={() => void load(retryOffset.current)}
        />
      )}
    </section>
  );
}
