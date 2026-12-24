// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { TechnicalInfo } from "./GraphDetailFields";
import { useTranslation } from "react-i18next";
import { useParams } from "next/navigation";
import { Alert, Button, Tooltip } from "antd";
import {
  ArrowLeft,
  X,
  BadgeCheck,
  FileText,
  Focus,
  Network,
  SquareArrowOutUpRight,
} from "lucide-react";

import { CopyButton } from "@/components/common/copyButton";
import type { AidpGraphNode } from "@/ext_components/aidp/shared/types/graph";
import GraphNodeIcon from "./GraphNodeIcon";
import GraphNodeLinks, { SectionHeading } from "./GraphNodeLinks";
import {
  chunkText,
  isChunk,
  nodeSource,
  nodeText,
  type NodeLink,
} from "./utils/graphNodeDetail";

import { useState, useRef, useMemo, useEffect, type ReactNode } from "react";
import { sanitizeAidpTableHtml } from "@/ext_components/aidp/shared/utils/aidpTableHtml";
import styles from "./GraphInspector.module.css";
interface NodeDetailProps {
  compact: boolean;
  back?: { label: string; onClick: () => void };
  onClose: () => void;
  node: AidpGraphNode;
  knowledgeBaseId: string;
  typeName: string;
  score?: string;
  links: NodeLink[];
  onNavigate: (id: string) => void;
  onRelation: (id: string) => void;
  sources: AidpGraphNode[];
  highlightedText?: string;
  onToggleNearby: () => void;
  nearby: boolean;
  detailError: boolean;
}

function NodeTechnicalInfo({ node }: { node: AidpGraphNode }) {
  const { t } = useTranslation();
  const p = node.properties;
  const labels: Record<string, string> = {
    doc_id: t("aidpKnowledge.graphNodeDocId"),
    chunk_id: t("aidpKnowledge.graphNodeChunkId"),
    chunk_ids: t("aidpKnowledge.graphNodeChunkIds"),
    entity_id: t("aidpKnowledge.graphEntityId"),
    entityId: t("aidpKnowledge.graphEntityId"),
    file_path: t("aidpKnowledge.graphFilePath"),
    filePath: t("aidpKnowledge.graphFilePath"),
    is_standard: t("aidpKnowledge.graphNodeIsStandard"),
  };
  const displayed = new Set([
    "id",
    "node_type",
    "type",
    "name",
    "text",
    "score",
    "similarity",
    "file_name",
    "fileName",
    "original_file_name",
    "originalFileName",
  ]);
  if (node.type === "entity") {
    displayed.add("term_code");
    if (p.is_standard === true) displayed.add("is_standard");
  }
  return (
    <TechnicalInfo
      kind="node"
      id={node.id}
      properties={p}
      displayed={displayed}
      labels={labels}
    />
  );
}

function Highlight({
  text,
  term,
  excerpt,
}: {
  text: string;
  term?: string;
  excerpt?: boolean;
}) {
  const table = useMemo(() => sanitizeAidpTableHtml(text), [text]);
  if (table) return <>{table.caption || table.table.textContent}</>;
  const at = term ? text.indexOf(term) : -1;
  if (at < 0 || !term) return <>{text}</>;
  const start = excerpt ? Math.max(0, at - 16) : 0;
  return (
    <>
      {start > 0 && "…"}
      {text.slice(start, at)}
      <mark>{term}</mark>
      {text.slice(at + term.length)}
    </>
  );
}
export default function AidpGraphNodeDetail({
  node,
  knowledgeBaseId,
  typeName,
  score,
  links,
  onNavigate,
  onRelation,
  sources,
  highlightedText,
  onToggleNearby,
  nearby,
  detailError,
  compact,
  back,
  onClose,
}: NodeDetailProps) {
  const { t } = useTranslation();
  const locale = useParams()?.locale || "zh";
  const [sourcePage, setPage] = useState(1);
  const [reading, setReading] = useState<AidpGraphNode>();
  const size = compact ? 1 : 2;
  const page = Math.max(
    1,
    Math.min(sourcePage, Math.ceil(sources.length / size))
  );
  const active = reading ?? node;
  const chunk = isChunk(active);
  const source = nodeSource(active);
  const text = chunk ? chunkText(active) : active.name;
  const code =
    active.type === "entity" ? nodeText(active.properties.term_code) : "";
  const [expanded, setExpanded] = useState(false);
  const full = !!reading || expanded;
  const table = useMemo(
    () => (chunk ? sanitizeAidpTableHtml(text) : null),
    [text, chunk]
  );
  const goBack = full
    ? () => {
        setReading(undefined);
        setExpanded(false);
      }
    : back?.onClick;
  const openSource = () => {
    const search = new URLSearchParams({
      kb: knowledgeBaseId,
      file: source.file,
      graph_chunk_id: source.chunk,
    });
    if (source.name) search.set("name", source.name);
    window.open(
      `/${locale}/knowledges/detail/file?${search}`,
      "_blank",
      "noopener,noreferrer"
    );
  };
  const action = (label: string, icon: ReactNode, click: () => void) => (
    <Tooltip title={label}>
      <Button
        size="small"
        type="text"
        aria-label={label}
        icon={icon}
        onClick={click}
      />
    </Tooltip>
  );
  const previewRef = useRef<HTMLDivElement>(null);
  const [clipped, setClipped] = useState(false);
  useEffect(() => {
    const el = previewRef.current;
    if (!el || full) return;
    const observer = new ResizeObserver(() =>
      setClipped(el.scrollHeight > el.clientHeight + 1)
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [full]);
  const header = (
    <header className={styles.header}>
      {goBack &&
        action(
          full ? t("aidpKnowledge.graphBackDetails") : back!.label,
          <ArrowLeft size={16} />,
          goBack
        )}
      <span className={styles.icon} data-type={active.type}>
        <GraphNodeIcon type={active.type} size={16} />
      </span>
      <h3 className="truncate text-sm font-semibold">
        {reading ? t("aidpKnowledge.graphNodeTypeChunk") : typeName}
      </h3>
      {score && !reading && (
        <span className="text-xs text-gray-500">{score}</span>
      )}
      <div className="ml-auto flex items-center gap-1 text-slate-600">
        {reading
          ? action(
              t("aidpKnowledge.graphViewOriginal"),
              <Network size={16} />,
              () => onNavigate(reading.id)
            )
          : action(
              t(
                nearby
                  ? "aidpKnowledge.graphRestoreCanvas"
                  : "aidpKnowledge.graphOnlyNeighbors"
              ),
              <Focus size={16} />,
              onToggleNearby
            )}
        {chunk &&
          source.file &&
          source.chunk &&
          action(
            t("aidpKnowledge.graphOpenChunk"),
            <SquareArrowOutUpRight size={15} />,
            openSource
          )}
        {text && (
          <CopyButton
            content={text}
            size="sm"
            tooltipText={{
              copy: t(
                chunk
                  ? "aidpKnowledge.graphCopyOriginal"
                  : "aidpKnowledge.graphCopyLabel"
              ),
              copied: t("copyButton.copied"),
            }}
          />
        )}
        <span className="mx-1 h-3.5 border-l border-gray-200" />
        {action(t("aidpKnowledge.graphCloseDetail"), <X size={16} />, onClose)}
      </div>
    </header>
  );
  return (
    <div className={compact ? styles.compact : undefined}>
      {header}
      <div className={styles.body}>
        {detailError && (
          <Alert
            type="warning"
            title={t("aidpKnowledge.graphNodeDetailFailed")}
          />
        )}
        {full && (
          <article className="py-2 text-sm leading-6">
            {source.name && (
              <h4 className="mb-3 font-semibold">{source.name}</h4>
            )}
            {table ? (
              <div className="overflow-x-auto [&_td]:border [&_th]:border [&_th]:bg-gray-50 [&_td]:p-1 [&_th]:p-1">
                {table.caption}
                <div
                  ref={(el) => {
                    if (el) el.replaceChildren(table.table.cloneNode(true));
                  }}
                />
              </div>
            ) : (
              <div className="whitespace-pre-wrap">{text}</div>
            )}
          </article>
        )}
        <div hidden={full}>
          <div className="pb-2">
            {isChunk(node) && source.name && (
              <div className="mb-1 truncate font-semibold" title={source.name}>
                {source.name}
              </div>
            )}
            <div
              className={
                isChunk(node)
                  ? "rounded-md bg-violet-50/60 px-2 py-1 text-[13px] leading-5"
                  : node.type === "event"
                    ? "text-base font-medium leading-6"
                    : "text-lg font-semibold leading-6"
              }
            >
              <div
                ref={previewRef}
                className={
                  isChunk(node)
                    ? "line-clamp-3 whitespace-pre-wrap"
                    : "line-clamp-2"
                }
              >
                <Highlight
                  text={isChunk(node) ? chunkText(node) : node.name}
                  term={highlightedText}
                />
              </div>
              {(clipped || table) && (
                <button
                  type="button"
                  className="text-xs font-normal text-blue-600"
                  onClick={() => setExpanded(true)}
                >
                  {t("aidpKnowledge.graphReadFull")}
                </button>
              )}
            </div>
            {node.type === "entity" &&
              (node.properties.is_standard === true || code) && (
                <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-slate-600">
                  {node.properties.is_standard === true && (
                    <span className="inline-flex items-center gap-1 rounded bg-blue-50 px-1.5 py-1 text-blue-700">
                      <BadgeCheck size={14} />
                      {t("aidpKnowledge.graphNodeIsStandard")}
                    </span>
                  )}
                  {code && (
                    <>
                      {t("aidpKnowledge.graphNodeTermCode")}{" "}
                      <span className="font-mono">{code}</span>
                      <CopyButton
                        size="sm"
                        content={code}
                        tooltipText={{
                          copy: t("aidpKnowledge.graphCopyTermCode"),
                          copied: t("copyButton.copied"),
                        }}
                      />
                    </>
                  )}
                </div>
              )}
          </div>
          <GraphNodeLinks
            node={node}
            links={links}
            compact={compact}
            onNavigate={onNavigate}
            onRelation={onRelation}
          />
          {!!sources.length && (
            <section className={styles.section}>
              <SectionHeading
                title={t("aidpKnowledge.graphOrigins")}
                total={sources.length}
                page={page}
                size={size}
                onPage={setPage}
              />
              {sources.slice((page - 1) * size, page * size).map((item) => {
                const name =
                  nodeSource(item).name ||
                  t("aidpKnowledge.graphNodeTypeChunk");
                return (
                  <button
                    type="button"
                    key={item.id}
                    className={styles.source}
                    onClick={() => setReading(item)}
                  >
                    <span className="mb-0.5 flex items-center gap-1.5">
                      <FileText
                        size={14}
                        className="shrink-0 text-violet-500"
                      />
                      <span className="truncate font-medium" title={name}>
                        {name}
                      </span>
                      <span className="ml-auto shrink-0 text-blue-600">
                        {t("aidpKnowledge.graphReadFull")}
                      </span>
                    </span>
                    <span className="line-clamp-2">
                      <Highlight
                        text={chunkText(item)}
                        term={node.name}
                        excerpt
                      />
                    </span>
                  </button>
                );
              })}
            </section>
          )}
          <NodeTechnicalInfo node={node} />
        </div>
      </div>
    </div>
  );
}
