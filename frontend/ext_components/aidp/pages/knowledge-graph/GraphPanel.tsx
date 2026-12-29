// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Button, Spin, Tooltip } from "antd";
import { ArrowLeft, ChevronLeft, ChevronRight, X } from "lucide-react";

interface GraphPanelProps {
  inspector?: boolean;
  flipped?: boolean;
  alignTop?: boolean;
  side: "stats" | "detail";
  title: string;
  open: boolean;
  stacked: boolean;
  fullHeight?: boolean;
  loading: boolean;
  onToggle: (open: boolean) => void;
  back?: { label: string; onClick: () => void };
  badge?: ReactNode;
  children: ReactNode;
}

export default function GraphPanel({
  side,
  inspector,
  flipped = false,
  alignTop = false,
  title,
  open,
  stacked,
  fullHeight = false,
  loading,
  onToggle,
  back,
  badge,
  children,
}: GraphPanelProps) {
  const { t } = useTranslation();
  const stats = side === "stats";
  const left = flipped ? !stats : stats;
  const close = t(
    stats ? "aidpKnowledge.graphCloseStats" : "aidpKnowledge.graphCloseDetail"
  );
  const Chevron = left ? ChevronRight : ChevronLeft;
  if (!open) {
    const expand = t(
      stats
        ? "aidpKnowledge.graphExpandStats"
        : "aidpKnowledge.graphExpandDetail"
    );
    return (
      <button
        type="button"
        aria-label={expand}
        title={expand}
        onClick={() => onToggle(true)}
        className={`absolute z-20 flex flex-col items-center gap-1 border border-gray-200 bg-white px-1.5 py-3 text-xs text-gray-700 shadow-sm hover:bg-gray-50 ${left ? "left-0 rounded-r-lg border-l-0" : "right-0 rounded-l-lg border-r-0"} ${stacked ? (alignTop ? "bottom-14" : "top-3") : "top-1/2 -translate-y-1/2"}`}
      >
        <Chevron size={14} aria-hidden />
        <span className="[writing-mode:vertical-rl]">
          {t(
            stats
              ? "aidpKnowledge.graphPanelStats"
              : "aidpKnowledge.graphPanelDetail"
          )}
        </span>
      </button>
    );
  }
  return (
    <aside
      aria-label={title}
      className={`absolute z-20 flex max-w-[calc(100%-1.5rem)] flex-col overflow-hidden rounded-lg border border-gray-200 bg-white text-sm text-gray-900 shadow-lg ${left ? "left-3" : "right-3"} ${stacked ? (alignTop ? "top-3 max-h-[44%] w-full" : "bottom-14 max-h-[44%] w-full") : fullHeight ? "top-3 bottom-14" : "top-3 max-h-[calc(100%-4.25rem)]"} ${!stacked ? (inspector ? "w-[418px]" : "w-[340px]") : ""}`}
    >
      {!inspector && (
        <header className="flex min-h-11 shrink-0 items-center gap-2 border-b border-gray-100 py-2 pl-4 pr-3">
          {back && (
            <Button
              type="text"
              size="small"
              aria-label={back.label}
              title={back.label}
              icon={<ArrowLeft size={16} />}
              onClick={back.onClick}
            />
          )}
          <h3 className="min-w-0 truncate text-sm font-semibold">{title}</h3>
          {badge}
          <div className="ml-auto flex shrink-0 items-center gap-2">
            {loading && <Spin size="small" />}
            <Tooltip title={close}>
              <Button
                type="text"
                size="small"
                aria-label={close}
                icon={<X size={15} />}
                onClick={() => onToggle(false)}
              />
            </Tooltip>
          </div>
        </header>
      )}
      <div
        className={`min-h-0 flex-1 overflow-y-auto overscroll-contain [overflow-wrap:anywhere] ${inspector ? "" : "p-4"}`}
      >
        {children}
      </div>
    </aside>
  );
}
