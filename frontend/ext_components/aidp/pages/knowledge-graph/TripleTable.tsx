// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useLayoutEffect, useRef, useState } from "react";
import { Table } from "antd";
import type { TableProps } from "antd";
import type { ColumnsType } from "antd/es/table";

import AidpResizableTitle from "@/ext_components/aidp/pages/knowledge-list/AidpResizableTitle";
import {
  sumColumnWidths,
  withResizableHeaders,
} from "@/ext_components/aidp/pages/knowledge-files/utils/aidpKnowledgeDetailUtils";

const SELECTION_WIDTH = 42;
const MIN_WIDTHS = {
  source: 120,
  target: 120,
  relation: 90,
  entity: 96,
  standard: 130,
  group_id: 96,
  score: 100,
  chunks: 96,
  status: 100,
  actions: 90,
};

// Keep the three sets of user-adjusted widths independent across tab switches.
export function useTripleColumnWidths<T>(columns: ColumnsType<T>) {
  const [widths, setWidths] = useState<Record<string, number>>({});
  const headers = withResizableHeaders(columns, widths, MIN_WIDTHS, setWidths);
  // Share spare space between names until the user drags a column boundary.
  // Keep the second name flexible so resizing the window never stretches actions.
  return {
    minTableWidth: sumColumnWidths(headers),
    columns: headers.map((column) => {
      const key = String(column.key);
      const flexible =
        key === "standard" ||
        key === "target" ||
        ((key === "entity" || key === "source") && widths[key] === undefined);
      return flexible ? { ...column, width: undefined } : column;
    }),
  };
}

type TripleTableProps<T extends object> = Pick<
  TableProps<T>,
  "dataSource" | "loading" | "rowSelection" | "locale"
> & {
  columns: ColumnsType<T>;
  minTableWidth: number;
};

export function TripleTable<T extends object>({
  columns,
  minTableWidth,
  rowSelection,
  ...props
}: TripleTableProps<T>) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [bodyHeight, setBodyHeight] = useState(1);

  useLayoutEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const header = container.querySelector(".ant-table-header");
    const measure = () => {
      const headerHeight = header?.getBoundingClientRect().height ?? 0;
      setBodyHeight(
        Math.max(1, Math.floor(container.clientHeight - headerHeight))
      );
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(container);
    if (header) observer.observe(header);
    return () => observer.disconnect();
  }, []);

  return (
    <div
      ref={containerRef}
      className="min-h-[112px] min-w-0 flex-1 overflow-hidden [--aidp-primary:var(--color-brand)] [&_.ant-table-body]:overscroll-contain"
    >
      <Table<T>
        {...props}
        rowKey="edge_id"
        columns={columns}
        rowSelection={
          rowSelection && { ...rowSelection, columnWidth: SELECTION_WIDTH }
        }
        tableLayout="fixed"
        pagination={false}
        size="middle"
        components={{ header: { cell: AidpResizableTitle } }}
        scroll={{
          x: minTableWidth + (rowSelection ? SELECTION_WIDTH : 0),
          y: bodyHeight,
        }}
      />
    </div>
  );
}
