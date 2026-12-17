// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Button, Spin } from "antd";
import { ChevronDown, ChevronRight, FileText } from "lucide-react";

import type { AidpGraphNode } from "@/ext_components/aidp/shared/types/graph";
import { useGraphSource } from "./hooks/useAidpGraphQueries";
import { chunkText, nodeSource } from "./utils/graphNodeDetail";
import { ExpandableText } from "./GraphDetailFields";

interface SourceProps {
  knowledgeBaseId: string;
  chunkId: string;
  local?: AidpGraphNode;
  highlight: string;
  onNavigate: (id: string) => void;
}

function SourcePreview({
  knowledgeBaseId,
  chunkId,
  local,
  highlight,
  onNavigate,
}: SourceProps) {
  const { t } = useTranslation();
  const text = local ? chunkText(local) : "";
  const remote = useGraphSource(knowledgeBaseId, chunkId, !text);
  if (!text && remote.isFetching) return <Spin size="small" />;
  const content = text || remote.data?.text;
  if (!content)
    return (
      <div
        className="flex items-center justify-between gap-1 text-xs text-gray-600"
        role="status"
      >
        {t("aidpKnowledge.graphSourceUnavailable")}
        {remote.isError && (
          <Button
            type="link"
            size="small"
            onClick={() => void remote.refetch()}
          >
            {t("common.retry")}
          </Button>
        )}
      </div>
    );
  return (
    <div>
      {!text && remote.data?.name && (
        <p className="mb-1 text-xs text-gray-600">{remote.data.name}</p>
      )}
      <div className="rounded-r border-l-2 border-[var(--color-brand-border)] bg-gray-50 px-3 py-2">
        <ExpandableText text={content} highlight={highlight} />
      </div>
      {local && (
        <Button type="link" size="small" onClick={() => onNavigate(local.id)}>
          {t("aidpKnowledge.graphViewChunkNode")}
        </Button>
      )}
    </div>
  );
}

interface EdgeSourcesProps extends Omit<SourceProps, "local" | "chunkId"> {
  chunkIds: string[];
  chunks: Map<string, AidpGraphNode[]>;
}

export default function GraphEdgeSources({
  chunkIds,
  chunks,
  ...props
}: EdgeSourcesProps) {
  const { t } = useTranslation();
  const [active, setActive] = useState<string>();
  const [limit, setLimit] = useState(5);
  return (
    <section className="space-y-1 border-t border-gray-100 pt-3">
      <h4 className="text-sm font-semibold">
        {t("aidpKnowledge.graphSourceChunks")} · {chunkIds.length}
      </h4>
      {chunkIds.slice(0, limit).map((chunkId, index) => {
        const candidates = chunks.get(chunkId);
        const local = candidates?.length === 1 ? candidates[0] : undefined;
        const name = local && nodeSource(local).name;
        const title = t("aidpKnowledge.graphSourceNumber", {
          number: index + 1,
        });
        const expanded = active === chunkId;
        const Arrow = expanded ? ChevronDown : ChevronRight;
        return (
          <div key={chunkId}>
            <button
              type="button"
              className="flex w-full items-center gap-2 rounded px-1 py-2 text-left text-sm hover:bg-[var(--color-hover)] hover:text-[var(--color-brand)]"
              aria-expanded={expanded}
              onClick={() => setActive(expanded ? undefined : chunkId)}
            >
              <FileText
                size={15}
                className="shrink-0 text-[var(--color-brand)]"
                aria-hidden
              />
              <span className="min-w-0 flex-1 truncate" title={name || title}>
                {name || title}
              </span>
              {name && chunkIds.length > 1 && (
                <span className="text-xs text-gray-500">{title}</span>
              )}
              <Arrow size={14} className="shrink-0" aria-hidden />
            </button>
            {expanded &&
              (candidates && candidates.length > 1 ? (
                <p className="text-xs text-gray-600">
                  {t("aidpKnowledge.graphSourceUnavailable")}
                </p>
              ) : (
                <SourcePreview {...props} chunkId={chunkId} local={local} />
              ))}
          </div>
        );
      })}
      {chunkIds.length > limit && (
        <Button
          size="small"
          type="link"
          onClick={() => setLimit((value) => value + 10)}
        >
          {t("aidpKnowledge.graphShowMoreLinks", {
            count: chunkIds.length - limit,
          })}
        </Button>
      )}
    </section>
  );
}
