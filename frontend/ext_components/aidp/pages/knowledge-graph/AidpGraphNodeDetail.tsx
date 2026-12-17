// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { ExpandableText, TechnicalInfo } from "./GraphDetailFields";
import { useTranslation } from "react-i18next";
import { useParams, useRouter } from "next/navigation";
import { Alert, Button, Select, Tag, Tooltip } from "antd";
import {
  BadgeCheck,
  Box,
  CalendarDays,
  FileText,
  Focus,
  Network,
  SquareArrowOutUpRight,
} from "lucide-react";

import { CopyButton } from "@/components/common/copyButton";
import type { AidpGraphNode } from "@/ext_components/aidp/shared/types/graph";
import GraphNodeLinks from "./GraphNodeLinks";
import {
  isChunk,
  nodeSource,
  nodeText,
  type NodeLink,
} from "./utils/graphNodeDetail";

interface NodeDetailProps {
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
    "description",
    "category",
    "entity_type",
    "entityType",
    "status",
    "node_status",
    "nodeStatus",
    "labels",
    "label",
    "tags",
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
}: NodeDetailProps) {
  const { t } = useTranslation();
  const router = useRouter();
  const params = useParams();
  const p = node.properties;
  const source = nodeSource(node);
  const chunk = isChunk(node);
  const event = node.type === "event";
  const entity = node.type === "entity";
  const Icon = chunk ? FileText : event ? CalendarDays : Box;
  const code = entity ? nodeText(p.term_code) : "";
  const name = node.name === node.id ? "" : node.name.trim();
  const text = nodeText(p.text);
  const description = nodeText(p.description);
  const title = chunk
    ? source.name || (text && name !== text ? name : "")
    : name || text;
  const content = chunk ? text || name : text;
  const body = content !== title ? content : "";
  const canOpen = chunk && !!source.file && !!source.chunk;
  const canLocate =
    /^\d+$/.test(source.chunk) &&
    Number.isSafeInteger(Number(source.chunk)) &&
    Number(source.chunk) > 0;
  const openSource = () => {
    if (!canOpen) return;
    const search = new URLSearchParams({
      kb: knowledgeBaseId,
      file: source.file,
      chunk: source.chunk,
    });
    if (source.name) search.set("name", source.name);
    const locale = params?.locale || "zh";
    router.push(`/${locale}/knowledges/detail/file?${search.toString()}`);
  };
  const tags = [p.labels, p.tags, p.label].flat().map(nodeText).filter(Boolean);
  const attributes = [
    [t("aidpKnowledge.graphNodeCategory"), nodeText(p.category)],
    [
      t("aidpKnowledge.graphEntityType"),
      nodeText(p.entity_type) || nodeText(p.entityType),
    ],
    [t("aidpKnowledge.graphNodeLabel"), Array.from(new Set(tags)).join(", ")],
    [
      t("aidpKnowledge.graphNodeStatus"),
      typeof p.status === "boolean"
        ? t(p.status ? "common.yes" : "common.no")
        : nodeText(p.node_status) ||
          nodeText(p.nodeStatus) ||
          nodeText(p.status),
    ],
  ].filter(([, value]) => value && value !== title);
  return (
    <div
      data-testid="graph-node-detail"
      className="space-y-3 text-sm text-gray-900 [overflow-wrap:anywhere]"
    >
      <section className="space-y-2.5">
        <div className="flex flex-wrap items-center gap-1.5">
          <Tag
            color={chunk ? "purple" : event ? "gold" : "blue"}
            className="!m-0"
          >
            <span className="inline-flex items-center gap-1 align-middle">
              <Icon size={13} aria-hidden />
              {typeName}
            </span>
          </Tag>
          {entity && p.is_standard === true && (
            <Tooltip title={t("aidpKnowledge.graphStandardHint")}>
              <Tag color="green" className="!m-0">
                <span className="inline-flex items-center gap-1 align-middle">
                  <BadgeCheck size={13} aria-hidden />
                  {t("aidpKnowledge.graphNodeIsStandard")}
                </span>
              </Tag>
            </Tooltip>
          )}
          {score && (
            <span className="text-xs tabular-nums text-gray-500">
              {t("aidpKnowledge.graphSimilarity", { score })}
            </span>
          )}
        </div>
        {(!chunk || title) && (
          <h3 className="text-lg font-semibold leading-6">
            {title || t("aidpKnowledge.graphUnnamedNode")}
          </h3>
        )}
        {code && (
          <div className="flex items-center gap-2 rounded-md bg-gray-50 px-2.5 py-1.5">
            <Tooltip title={t("aidpKnowledge.graphTermCodeHint")}>
              <span className="shrink-0 text-xs text-gray-500">
                {t("aidpKnowledge.graphNodeTermCode")}
              </span>
            </Tooltip>
            <span className="min-w-0 flex-1 font-mono font-medium">{code}</span>
            <CopyButton
              size="sm"
              content={code}
              tooltipText={{
                copy: t("aidpKnowledge.graphCopyTermCode"),
                copied: t("copyButton.copied"),
              }}
            />
          </div>
        )}
        {body && (
          <div
            className={
              chunk
                ? "rounded-r border-l-2 border-[var(--color-brand-border)] bg-gray-50 px-3 py-2"
                : ""
            }
          >
            <ExpandableText
              text={body}
              highlight={chunk ? highlightedText : undefined}
            />
          </div>
        )}
        {description && description !== title && description !== body && (
          <ExpandableText text={description} />
        )}
        {attributes.length > 0 && (
          <dl className="space-y-1 text-xs">
            {attributes.map(([label, value]) => (
              <div key={label} className="flex gap-3">
                <dt className="shrink-0 text-gray-500">{label}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
        )}
        {!chunk && source.name && (
          <p className="flex items-center gap-1 text-xs text-gray-600">
            <FileText size={14} className="shrink-0" aria-hidden />
            {source.name}
          </p>
        )}
        {source.chunkIds.length > sources.length && (
          <p className="text-xs text-gray-500">
            {t("aidpKnowledge.graphLinkedChunks", {
              count: source.chunkIds.length,
            })}
          </p>
        )}
        {detailError && (
          <Alert
            type="warning"
            showIcon
            title={t("aidpKnowledge.graphNodeDetailFailed")}
          />
        )}
        <div className="flex flex-wrap gap-2">
          <Button
            className="flex-1"
            icon={nearby ? <Network size={15} /> : <Focus size={15} />}
            onClick={onToggleNearby}
          >
            {t(
              nearby
                ? "aidpKnowledge.graphRestoreCanvas"
                : "aidpKnowledge.graphOnlyNeighbors"
            )}
          </Button>
          {canOpen && (
            <Button
              className="flex-1"
              type="primary"
              icon={<SquareArrowOutUpRight size={15} />}
              onClick={openSource}
            >
              {t(
                canLocate
                  ? "aidpKnowledge.graphViewOriginal"
                  : "aidpKnowledge.graphViewDocument"
              )}
            </Button>
          )}
          {sources.length === 1 && (
            <Button
              className="flex-1"
              type="primary"
              icon={<FileText size={15} />}
              onClick={() => onNavigate(sources[0].id)}
            >
              {t("aidpKnowledge.graphViewSource")}
            </Button>
          )}
          {sources.length > 1 && (
            <Select
              className="w-full"
              aria-label={t("aidpKnowledge.graphViewSource")}
              placeholder={t("aidpKnowledge.graphChooseSource", {
                count: sources.length,
              })}
              showSearch={{ optionFilterProp: "label" }}
              options={sources.map((item) => ({
                value: item.id,
                label:
                  [
                    nodeSource(item).name,
                    nodeText(item.properties.text) ||
                      (item.name !== item.id ? item.name : ""),
                  ]
                    .filter(Boolean)
                    .join(" · ") || t("aidpKnowledge.graphNodeTypeChunk"),
              }))}
              onChange={(id: string) => onNavigate(id)}
            />
          )}
        </div>
      </section>
      <GraphNodeLinks
        node={node}
        links={links}
        onNavigate={onNavigate}
        onRelation={onRelation}
      />
      <NodeTechnicalInfo node={node} />
    </div>
  );
}
