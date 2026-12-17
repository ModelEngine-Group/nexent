// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import React from "react";
import { useTranslation } from "react-i18next";
import { Tag, Tooltip } from "antd";
import type { ColumnsType } from "antd/es/table";

import type {
  AidpGraphMappingRecord,
  AidpGraphOrdinaryTripleRecord,
  AidpGraphTerminologyRecord,
} from "@/ext_components/aidp/shared/types/graph";
import { useGraphRelationNames } from "./useGraphRelationNames";

const DASH = "—";

function NameCell({
  name,
  code,
  badge,
}: {
  name: string | null;
  code?: string | null;
  badge?: { label: string; color: string };
}) {
  const { t } = useTranslation();
  const label = (
    <span className="truncate" title={code ? undefined : name || undefined}>
      {name || DASH}
    </span>
  );
  return (
    <div className="flex min-w-0 items-center gap-1.5">
      {badge && (
        <Tag color={badge.color} className="m-0 shrink-0">
          {badge.label}
        </Tag>
      )}
      {code ? (
        <Tooltip
          title={
            <>
              {name && <div>{name}</div>}
              {t("aidpKnowledge.graphTermCode", { code })}
            </>
          }
        >
          {label}
        </Tooltip>
      ) : (
        label
      )}
    </div>
  );
}

/** Keep optional columns stable while filtering the current page. */
export function useTripleColumns(
  terminologyRows: AidpGraphTerminologyRecord[],
  ordinaryRows: AidpGraphOrdinaryTripleRecord[],
  mappingRows: AidpGraphMappingRecord[]
) {
  const { t } = useTranslation();
  const relations = useGraphRelationNames();
  const standardLabel = t("aidpKnowledge.graphMappingStandard");
  const aliasLabel = t("aidpKnowledge.graphMappingEntity");
  const renderRelation = (value: string | null) =>
    value ? (
      <Tooltip title={relations.full(value)}>
        <span className="block truncate">{relations.label(value)}</span>
      </Tooltip>
    ) : (
      DASH
    );
  const relationColumn = {
    title: t("aidpKnowledge.graphTripleRelation"),
    dataIndex: "relation",
    key: "relation",
    width: 150,
    render: renderRelation,
  };
  const termColumn = (side: "source" | "target", title: string) => ({
    title,
    key: side,
    width: 240,
    render: (_: unknown, record: AidpGraphTerminologyRecord) => {
      const term = record[side];
      return <NameCell name={term.term} code={term.term_code} />;
    },
  });
  const terminology: ColumnsType<AidpGraphTerminologyRecord> = [
    termColumn("source", t("aidpKnowledge.graphTripleSourceTerm")),
    relationColumn,
    termColumn("target", t("aidpKnowledge.graphTripleTargetTerm")),
  ];

  if (terminologyRows.some((row) => row.group_id)) {
    terminology.push({
      title: t("aidpKnowledge.graphTripleGroupId"),
      key: "group_id",
      dataIndex: "group_id",
      width: 130,
      ellipsis: true,
      render: (group: string | null) => group || DASH,
    });
  }
  const chunk = { label: t("aidpKnowledge.graphNodeChunk"), color: "purple" };
  const nodeTypes = new Map([
    ["entity", { label: t("aidpKnowledge.graphNodeEntity"), color: "blue" }],
    ["event", { label: t("aidpKnowledge.graphNodeEvent"), color: "gold" }],
    ["original_text", chunk],
    ["chunk", chunk],
    ["text", chunk],
  ]);
  const nodeColumn = (side: "source" | "target", title: string) => ({
    title,
    key: side,
    width: 240,
    render: (_: unknown, record: AidpGraphOrdinaryTripleRecord) => (
      <NameCell
        name={record[side]}
        badge={nodeTypes.get(
          record[side === "source" ? "source_type" : "target_type"] ?? ""
        )}
      />
    ),
  });
  const ordinary: ColumnsType<AidpGraphOrdinaryTripleRecord> = [
    nodeColumn("source", t("aidpKnowledge.graphSourceObject")),
    relationColumn,
    nodeColumn("target", t("aidpKnowledge.graphTargetObject")),
  ];
  if (ordinaryRows.some((row) => row.weight != null)) {
    ordinary.push({
      title: t("aidpKnowledge.graphWeight"),
      dataIndex: "weight",
      key: "weight",
      width: 100,
      render: (weight: number | null) =>
        weight == null ? (
          DASH
        ) : (
          <span className="block truncate tabular-nums" title={String(weight)}>
            {weight}
          </span>
        ),
    });
  }
  if (ordinaryRows.some((row) => row.chunk_ids?.length)) {
    ordinary.push({
      title: t("aidpKnowledge.graphTripleChunkIds"),
      key: "chunks",
      width: 200,
      render: (_, { chunk_ids: ids }) =>
        !ids?.length ? (
          DASH
        ) : (
          <Tooltip title={<span className="break-all">{ids.join(", ")}</span>}>
            <span className="flex items-center gap-1">
              <span className="truncate">{ids[0]}</span>
              {ids.length > 1 && (
                <Tag className="m-0 shrink-0">+{ids.length - 1}</Tag>
              )}
            </span>
          </Tooltip>
        ),
    });
  }

  const mappings: ColumnsType<AidpGraphMappingRecord> = [
    {
      title: standardLabel,
      key: "standard",
      width: 240,
      render: (_, row) => (
        <NameCell name={row.standard} code={row.standard_code} />
      ),
    },
    {
      title: aliasLabel,
      key: "entity",
      width: 200,
      render: (_, row) => <NameCell name={row.entity} />,
    },
  ];
  if (mappingRows.some((row) => row.score != null)) {
    mappings.push({
      title: t("aidpKnowledge.graphMappingScore"),
      key: "score",
      dataIndex: "score",
      width: 100,
      render: (score: number | null) => score ?? DASH,
    });
  }
  return { terminology, ordinary, mappings, renderRelation };
}
