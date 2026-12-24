// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Alert, Button, Skeleton, Tooltip } from "antd";
import { ChevronDown, ChevronUp, FileText, Layers } from "lucide-react";

import type { AidpGraphStatistics } from "@/ext_components/aidp/shared/types/graph";
import { useGraphRelationNames } from "./hooks/useGraphRelationNames";
import { GraphNodeSwatch } from "./GraphNodeIcon";
import { graphNodeColor } from "./utils/graphColors";

const PREVIEW = 5;

interface StatisticsProps {
  data?: AidpGraphStatistics;
  error?: string;
  onRetry: () => void;
  loadedNodes: number;
  loadedEdges: number;
  documentCount?: number | null;
  chunkCount?: number | null;
  knowledgeScope?: string | null;
  nodeTypeName: (type: string) => string;
}

function Distribution({
  title,
  counts,
  total,
  label,
  description,
  nodeTypes,
  format,
}: {
  title: string;
  counts: Record<string, number>;
  total: number;
  label: (key: string) => string;
  description?: (key: string) => string | undefined;
  nodeTypes?: boolean;
  format: Intl.NumberFormat;
}) {
  const { t } = useTranslation();
  const [all, setAll] = useState(false);
  const entries = Object.entries(counts).sort((a, b) => b[1] - a[1]);
  if (!entries.length) return null;
  return (
    <section className="space-y-2 border-t border-gray-100 pt-3">
      <h4 className="text-sm font-semibold">{title}</h4>
      <ul className="grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] items-center gap-2">
        {entries
          .slice(0, all ? entries.length : PREVIEW)
          .map(([key, count]) => {
            const name = label(key);
            const explanation = description?.(key);
            const tone = nodeTypes ? graphNodeColor(key) : "var(--color-brand)";
            return (
              <Tooltip
                key={key}
                placement="right"
                trigger={["hover", "focus"]}
                title={
                  explanation ?? (name === key ? key : name + " (" + key + ")")
                }
              >
                <li
                  className={`col-span-full grid grid-cols-subgrid items-center text-xs ${explanation ? "cursor-help rounded hover:bg-[var(--color-hover)] focus-visible:bg-[var(--color-hover)]" : ""}`}
                  tabIndex={explanation ? 0 : undefined}
                >
                  <span className="flex min-w-0 items-center gap-1.5 text-gray-700">
                    {nodeTypes && <GraphNodeSwatch type={key} />}
                    <span className="truncate">{name}</span>
                  </span>
                  <div
                    aria-hidden
                    className="h-1.5 overflow-hidden rounded-full bg-gray-100"
                  >
                    <div
                      className="h-full rounded-full"
                      style={{
                        backgroundColor: tone,
                        width:
                          total > 0
                            ? Math.min(100, (count * 100) / total) + "%"
                            : "0%",
                      }}
                    />
                  </div>
                  <span className="min-w-8 text-right font-medium tabular-nums">
                    {format.format(count)}
                  </span>
                </li>
              </Tooltip>
            );
          })}
      </ul>
      {entries.length > PREVIEW && (
        <Button
          block
          type="text"
          size="small"
          aria-expanded={all}
          icon={all ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
          onClick={() => setAll((value) => !value)}
        >
          {all
            ? t("aidpKnowledge.graphCollapseText")
            : t("aidpKnowledge.graphShowMoreLinks", {
                count: entries.length - PREVIEW,
              })}
        </Button>
      )}
    </section>
  );
}

export default function GraphStatistics({
  data,
  error,
  onRetry,
  loadedNodes,
  loadedEdges,
  documentCount,
  chunkCount,
  knowledgeScope,
  nodeTypeName,
}: StatisticsProps) {
  const { t, i18n } = useTranslation();
  const relations = useGraphRelationNames();
  const format = new Intl.NumberFormat(i18n.language);
  return (
    <div className="space-y-3" data-testid="graph-statistics">
      {error && (
        <Alert
          type="warning"
          title={error}
          action={
            <Button size="small" onClick={onRetry}>
              {t("common.retry")}
            </Button>
          }
        />
      )}
      {!data && !error && (
        <Skeleton active title={false} paragraph={{ rows: 3 }} />
      )}
      {data && (
        <>
          <dl className="grid grid-cols-2 divide-x divide-gray-200 rounded-md bg-gray-50 py-2">
            {[
              {
                title: t("aidpKnowledge.graphTotalNodes"),
                value: data.total_node_count,
              },
              {
                title: t("aidpKnowledge.graphTotalEdges"),
                value: data.total_edge_count,
              },
            ].map((item) => (
              <div className="px-3" key={item.title}>
                <dt className="text-xs text-gray-600">{item.title}</dt>
                <dd className="mt-0.5 text-xl font-semibold tabular-nums">
                  {format.format(item.value)}
                </dd>
              </div>
            ))}
          </dl>
          <p className="text-xs text-gray-600">
            {t("aidpKnowledge.graphLoadedCounts", {
              nodes: format.format(loadedNodes),
              edges: format.format(loadedEdges),
            })}
          </p>
          <Distribution
            title={t("aidpKnowledge.graphNodeTypes")}
            counts={data.node_statistics}
            total={data.total_node_count}
            label={nodeTypeName}
            nodeTypes
            format={format}
          />
          <Distribution
            title={t("aidpKnowledge.graphEdgeTypes")}
            counts={data.edge_statistics}
            total={data.total_edge_count}
            label={relations.label}
            description={relations.description}
            format={format}
          />
        </>
      )}
      {(knowledgeScope || documentCount != null || chunkCount != null) && (
        <section className="space-y-2 border-t border-gray-100 pt-3 text-xs text-gray-600">
          {knowledgeScope && (
            <p>
              {t("aidpKnowledge.graphKnowledgeScope")} · {knowledgeScope}
            </p>
          )}
          <div className="flex flex-wrap gap-x-4 gap-y-1">
            {documentCount != null && (
              <span className="inline-flex items-center gap-1.5">
                <FileText size={14} aria-hidden />
                {t("aidpKnowledge.graphDocumentCount")}{" "}
                <b className="font-medium text-gray-900">
                  {format.format(documentCount)}
                </b>
              </span>
            )}
            {chunkCount != null && (
              <span className="inline-flex items-center gap-1.5">
                <Layers size={14} aria-hidden />
                {t("aidpKnowledge.graphChunkCount")}{" "}
                <b className="font-medium text-gray-900">
                  {format.format(chunkCount)}
                </b>
              </span>
            )}
          </div>
        </section>
      )}
    </div>
  );
}
