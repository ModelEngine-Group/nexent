// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Button, Pagination, Tooltip } from "antd";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Expand, UsersRound } from "lucide-react";
import type { AidpGraphNode } from "@/ext_components/aidp/shared/types/graph";
import { GraphNodeSwatch } from "./GraphNodeIcon";

export default function GraphGroupDetail({
  ids,
  byId,
  onExpand,
  onIsolate,
  typeName,
}: {
  ids: string[];
  byId: Map<string, AidpGraphNode>;
  onExpand: (id: string) => void;
  onIsolate: () => void;
  typeName: (type: string) => string;
}) {
  const { t } = useTranslation();
  const [page, setPage] = useState(1);
  const size = 8;
  const current = Math.min(page, Math.ceil(ids.length / size));
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap gap-2">
        <Button
          type="primary"
          icon={<Expand size={15} />}
          onClick={() => onExpand(ids[0])}
        >
          {t("aidpKnowledge.graphOpenGroup")}
        </Button>
        <Button icon={<UsersRound size={15} />} onClick={onIsolate}>
          {t("aidpKnowledge.graphOnlyGroup")}
        </Button>
      </div>
      <div className="text-xs text-gray-500">
        {t("aidpKnowledge.graphGroupMembers", { count: ids.length })}
      </div>
      <div className="divide-y divide-gray-100">
        {ids.slice((current - 1) * size, current * size).map((id) => {
          const node = byId.get(id);
          if (!node) return null;
          return (
            <button
              key={id}
              type="button"
              onClick={() => onExpand(id)}
              className="flex w-full items-center gap-2 rounded-md px-2 py-2 text-left text-sm hover:bg-blue-50"
            >
              <GraphNodeSwatch type={node.type} />
              <Tooltip title={node.name}>
                <span className="min-w-0 flex-1 truncate">{node.name}</span>
              </Tooltip>
              <span className="shrink-0 text-xs text-gray-500">
                {typeName(node.type)}
              </span>
            </button>
          );
        })}
      </div>
      <Pagination
        size="small"
        simple
        hideOnSinglePage
        current={current}
        onChange={setPage}
        total={ids.length}
        pageSize={size}
        showSizeChanger={false}
      />
    </div>
  );
}
