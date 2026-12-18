// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useTranslation } from "react-i18next";
import { Alert, Tag, Tooltip } from "antd";
import {
  ArrowDown,
  Box,
  CalendarDays,
  ChevronRight,
  FileText,
} from "lucide-react";

import type {
  AidpGraphEdge,
  AidpGraphNode,
} from "@/ext_components/aidp/shared/types/graph";
import { useGraphRelationNames } from "./hooks/useGraphRelationNames";
import {
  aliasRole,
  chunkText,
  isChunk,
  nodeSource,
  nodeText,
} from "./utils/graphNodeDetail";
import { ExpandableText, TechnicalInfo } from "./GraphDetailFields";
import GraphEdgeSources from "./GraphEdgeSources";

interface EdgeDetailProps {
  edge: AidpGraphEdge;
  source?: AidpGraphNode;
  target?: AidpGraphNode;
  nodeTypeName: (type: string) => string;
  chunks: Map<string, AidpGraphNode[]>;
  knowledgeBaseId: string;
  onNavigate: (id: string) => void;
  detailError: boolean;
}

export function EdgeBadge({ edge }: { edge: AidpGraphEdge }) {
  const { t } = useTranslation();
  const props = edge.properties;
  if (
    edge.relation === "alias_of" &&
    (props.confirm_source === "manual" || props.confirm_source === "auto")
  ) {
    return (
      <Tag className="!m-0" color="blue">
        {t(
          props.confirm_source === "manual"
            ? "aidpKnowledge.graphManualSource"
            : "aidpKnowledge.graphAutoSource"
        )}
      </Tag>
    );
  }
  return props.is_terminology === true ? (
    <Tag className="!m-0" color="green">
      {t("aidpKnowledge.graphTermImport")}
    </Tag>
  ) : null;
}

function Endpoint({
  node,
  role,
  onNavigate,
}: {
  node?: AidpGraphNode;
  role: string;
  onNavigate: (id: string) => void;
}) {
  const { t } = useTranslation();
  const chunk = node && isChunk(node);
  const event = node?.type === "event";
  const Icon = chunk ? FileText : event ? CalendarDays : Box;
  const color = chunk
    ? "bg-purple-50 text-purple-700"
    : event
      ? "bg-amber-50 text-amber-700"
      : "bg-[var(--color-select)] text-[var(--color-brand)]";
  const code = nodeText(node?.properties.term_code);
  const standard = t("aidpKnowledge.graphNodeIsStandard");
  const label = node && node.name !== node.id ? node.name : "";
  const name = chunk
    ? nodeSource(node).name ||
      (label && label !== chunkText(node)
        ? label
        : t("aidpKnowledge.graphNodeTypeChunk"))
    : label || nodeText(node?.properties.text);
  return (
    <button
      type="button"
      disabled={!node}
      onClick={() => node && onNavigate(node.id)}
      className="flex w-full items-center gap-2.5 rounded-md py-2 text-left hover:bg-[var(--color-hover)] disabled:cursor-default"
    >
      <span
        className={`flex size-8 shrink-0 items-center justify-center rounded-md ${color}`}
      >
        <Icon size={17} aria-hidden />
      </span>
      <span className="flex min-w-0 flex-1 flex-col items-start gap-1 [overflow-wrap:anywhere]">
        <span className="text-xs text-gray-600">{role}</span>
        <strong className="text-base font-semibold leading-snug">
          {name || t("aidpKnowledge.graphUnnamedNode")}
        </strong>
        {(code ||
          (node?.properties.is_standard === true && role !== standard)) && (
          <span className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-gray-600">
            {node?.properties.is_standard === true && role !== standard && (
              <span>{standard}</span>
            )}
            {code && (
              <span>
                {t("aidpKnowledge.graphNodeTermCode")}{" "}
                <span className="font-mono">{code}</span>
              </span>
            )}
          </span>
        )}
      </span>
      {node && (
        <ChevronRight
          size={15}
          className="shrink-0 text-gray-500"
          aria-hidden
        />
      )}
    </button>
  );
}

export default function AidpGraphEdgeDetail({
  edge,
  source,
  target,
  nodeTypeName,
  chunks,
  knowledgeBaseId,
  onNavigate,
  detailError,
}: EdgeDetailProps) {
  const { t } = useTranslation();
  const names = useGraphRelationNames();
  const { relation, properties: p } = edge;
  const role = (
    node: AidpGraphNode | undefined,
    other: AidpGraphNode | undefined,
    head: boolean
  ) => {
    const side = t(
      head ? "aidpKnowledge.graphEdgeSource" : "aidpKnowledge.graphEdgeTarget"
    );
    if (!node) return side;
    if (relation === "is_a")
      return t(
        head ? "aidpKnowledge.graphSubtype" : "aidpKnowledge.graphSupertype"
      );
    if (relation === "alias_of" && other) {
      const key = aliasRole(node, other);
      if (key) return t(key);
    }
    if (relation === "node_2_event" && head)
      return t("aidpKnowledge.graphParticipant");
    // AIDP points from the referenced document to the document that lists it.
    if (relation === "cite")
      return t(head ? "aidpKnowledge.graphCited" : "aidpKnowledge.graphCiting");
    return [side, nodeTypeName(node.type)].filter(Boolean).join(" · ");
  };
  const direct =
    target &&
    isChunk(target) &&
    (relation === "event_2_chunk" || relation === "text_conclude")
      ? target
      : undefined;
  const verb = direct
    ? t("aidpKnowledge.graphRelationTextConclude")
    : relation === "node_2_event"
      ? t("aidpKnowledge.graphParticipates")
      : relation === "alias_of"
        ? t("aidpKnowledge.graphMapsTo")
        : names.label(relation);
  // Endpoint chunks alone do not establish evidence for this relation.
  const ids = Array.isArray(p.chunk_ids)
    ? p.chunk_ids.map(nodeText)
    : [nodeText(p.chunk_id)];
  const primary = direct && nodeSource(direct).chunk;
  const otherIds = Array.from(
    new Set(ids.filter((id) => id && id !== primary))
  );
  const excerpt = direct ? chunkText(direct) : "";
  const text = nodeText(p.text);
  const redundant =
    source &&
    target &&
    [relation, verb].some(
      (r) => text === [source.name, r, target.name].join(" ")
    );
  const displayed = new Set(["id", "source", "target", "relation", "text"]);
  if (p.is_terminology === true) displayed.add("is_terminology");
  if (
    relation === "alias_of" &&
    (p.confirm_source === "manual" || p.confirm_source === "auto")
  )
    displayed.add("confirm_source");
  const labels = {
    raw_relation: t("aidpKnowledge.graphRawRelation"),
    weight: t("aidpKnowledge.graphWeight"),
    group_id: t("aidpKnowledge.graphTripleGroupId"),
    chunk_ids: t("aidpKnowledge.graphEvidenceIds"),
    chunk_id: t("aidpKnowledge.graphNodeChunkId"),
    is_terminology: t("aidpKnowledge.graphEdgeIsTerminology"),
    confirm_source: t("aidpKnowledge.graphConfirmationSource"),
  };
  return (
    <div data-testid="graph-edge-detail" className="space-y-3">
      <section>
        <Endpoint
          node={source}
          role={role(source, target, true)}
          onNavigate={onNavigate}
        />
        <div className="flex items-center gap-2.5">
          <ArrowDown
            className="w-8 shrink-0 text-[var(--color-brand)]"
            size={26}
            strokeWidth={1.5}
            aria-hidden
          />
          <Tooltip title={names.full(relation)}>
            <span className="min-w-0 rounded bg-[var(--color-select)] px-2.5 py-1 text-sm font-semibold text-[var(--color-brand)]">
              {verb}
            </span>
          </Tooltip>
        </div>
        <Endpoint
          node={target}
          role={role(target, source, false)}
          onNavigate={onNavigate}
        />
        {excerpt && (
          <div className="mt-2 rounded-r border-l-2 border-purple-400 bg-gray-50 px-3 py-2">
            <ExpandableText text={excerpt} highlight={source?.name} />
          </div>
        )}
      </section>
      {detailError && (
        <Alert
          type="warning"
          showIcon
          title={t("aidpKnowledge.graphEdgeDetailFailed")}
        />
      )}
      {text && !redundant && text !== excerpt && (
        <section>
          <h4 className="mb-1 text-sm font-semibold">
            {t("aidpKnowledge.graphRelationDescription")}
          </h4>
          <ExpandableText text={text} />
        </section>
      )}
      {otherIds.length > 0 && (
        <GraphEdgeSources
          knowledgeBaseId={knowledgeBaseId}
          chunks={chunks}
          chunkIds={otherIds}
          highlight={target?.name || ""}
          onNavigate={onNavigate}
        />
      )}
      <TechnicalInfo
        kind="edge"
        id={edge.id}
        properties={{ raw_relation: relation, ...p }}
        displayed={displayed}
        labels={labels}
      />
    </div>
  );
}
