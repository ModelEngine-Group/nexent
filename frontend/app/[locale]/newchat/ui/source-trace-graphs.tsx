// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { lazy, Suspense, useState } from "react";
import { useAuiState } from "@assistant-ui/react";
import { ChevronDown, Network } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Select, Spin } from "antd";

import type { RetrievalTrace } from "@/ext_components/aidp/pages/knowledge-graph/utils/traceGraph";

const RetrievalGraph = lazy(
  () => import("@/ext_components/aidp/pages/knowledge-graph/AidpRetrievalGraph")
);

export function SourceTraceGraphs({
  messageId,
  selectedCitationKey,
  selectionToken,
  toolSources,
}: {
  messageId: string;
  selectedCitationKey?: string;
  selectionToken?: object;
  toolSources?: boolean;
}) {
  const traces = useAuiState(
    (s) =>
      s.thread?.messages?.find((message) => message.id === messageId)?.metadata
        ?.custom?.aidpTraceGraphs
  ) as RetrievalTrace[] | undefined;
  const { t } = useTranslation();
  const [expanded, setExpanded] = useState(false);
  const [manual, choose] = useState<{ token?: object; index: number }>();
  if (!traces?.length) return null;
  const matching = selectedCitationKey
    ? traces.findIndex((trace) =>
        trace.citationKeys.includes(selectedCitationKey.toLowerCase())
      )
    : 0;
  if (matching < 0) return null;
  const index =
    manual && manual.token === selectionToken ? manual.index : matching;
  const current = traces[index];
  return (
    <section className="shrink-0 border-b border-slate-200">
      <button
        type="button"
        aria-expanded={expanded}
        onClick={() => setExpanded(!expanded)}
        className="flex w-full items-center gap-2 px-4 py-3 text-left text-sm font-medium hover:bg-slate-50"
      >
        <Network className="size-4 text-blue-600" aria-hidden />
        {t("chat.sources.traceGraph")}
        <span className="ml-auto text-xs font-normal text-slate-500">
          {t("chat.sources.traceCount", {
            nodes: current.nodes.length,
            edges: current.edges.length,
          })}
        </span>
        <ChevronDown
          className={expanded ? "size-4 rotate-180" : "size-4"}
          aria-hidden
        />
      </button>
      {expanded && (
        <div className="px-3 pb-3">
          {!toolSources && traces.length > 1 && (
            <Select
              aria-label={t("chat.sources.traceSelect")}
              className="mb-2 w-full"
              value={index}
              onChange={(index) => choose({ token: selectionToken, index })}
              options={traces.map((trace, i) => ({
                value: i,
                label:
                  t("chat.sources.traceLookup", { number: i + 1 }) +
                  (trace.query ? " · " + trace.query : ""),
              }))}
            />
          )}
          <Suspense fallback={<Spin className="block py-6" />}>
            <RetrievalGraph key={index} trace={current} />
          </Suspense>
        </div>
      )}
    </section>
  );
}
