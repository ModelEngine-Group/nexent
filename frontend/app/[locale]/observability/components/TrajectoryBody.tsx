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
  const [wordWrap, setWordWrap] = useState(false);
  const section = useRef<HTMLElement>(null);
  const modeScroll = useRef<{ detail: HTMLElement; top: number } | null>(null);
  const [chunk, setChunk] = useState<{
    offset: number;
    next: number;
    complete: boolean;
    text: string;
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
  const offset = chunk?.offset ?? 0;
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
  const table =
    tableState && "preview" in tableState ? tableState.preview : null;
  const tableUnavailable =
    tableState && "unavailable" in tableState ? tableState.unavailable : null;
  const mode = preferredMode === "table" && !table ? "json" : preferredMode;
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
      tablePreview
        ? ""
        : Array.from(
            { length: Math.min(formatted.split("\n").length, 10000) },
            (_, index) => index + 1
          ).join("\n"),
    [formatted, tablePreview]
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
          value.next_offset < offset ||
          (!value.complete && value.next_offset === offset)
        )
          throw { code: "invalid_parameters" };
        const accumulated =
          offset === 0
            ? value.text
            : (progress.current?.text ?? "") + value.text;
        if (
          Math.max(
            accumulated.length * 2,
            new TextEncoder().encode(accumulated).length
          ) > cache.limit
        )
          throw { code: "body_budget_exceeded" };
        cache.set(key, accumulated);
        const next = {
          offset: 0,
          next: value.next_offset,
          text: accumulated,
          complete: value.complete,
        };
        progress.current = next;
        failed.current = false;
        setChunk(next);
        callbacks.current.onLoaded();
      } catch (cause) {
        if (!controller.signal.aborted) {
          if (invalidatesTrajectory(cause)) {
            cache.clear();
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
    [reference.content_id, conversationId, nodeId, slot, cache]
  );
  useEffect(() => {
    if (reference.availability === "available" && !reference.complete)
      void load(0);
    return () => {
      request.current?.abort();
      request.current = null;
    };
  }, [load, reference.availability, reference.complete]);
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
          <Segmented<BodyMode>
            size="small"
            value={mode}
            onChange={changeMode}
            options={[
              { label: t("trajectory.text"), value: "text" },
              { label: "JSON", value: "json" },
              ...(table
                ? [{ label: t("trajectory.table"), value: "table" as const }]
                : []),
            ]}
          />
          {!collapsed && tablePreview && copyButton}
        </div>
      </header>
      {!collapsed && tablePreview}
      {!collapsed && !tablePreview && (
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
                        offset === 0 && complete
                          ? "trajectory.fullContent"
                          : "trajectory.contentRange",
                        {
                          start: offset,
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
              {showLoading && (
                <div
                  role="status"
                  className="flex items-center gap-2 p-2 text-xs text-gray-500"
                >
                  <Spin size="small" />
                  {t("trajectory.loadingContent")}
                </div>
              )}
              {model &&
                chunk &&
                !complete &&
                !showLoading &&
                error === null && (
                  <div className="flex flex-wrap items-center gap-2 p-2 text-xs text-gray-500">
                    <span>{t("trajectory.tableAwaitingContent")}</span>
                    <Button size="small" onClick={() => void load(chunk.next)}>
                      {t("trajectory.loadRemainingContent")}
                    </Button>
                  </div>
                )}
              {tableUnavailable && (
                <p className="p-2 text-xs text-gray-500">
                  {t(`trajectory.${tableUnavailable}`)}
                </p>
              )}
            </>
          )}
          {error != null && (
            <TrajectoryError
              error={error}
              retry={() => void load(retryOffset.current)}
            />
          )}
        </>
      )}
    </section>
  );
}
