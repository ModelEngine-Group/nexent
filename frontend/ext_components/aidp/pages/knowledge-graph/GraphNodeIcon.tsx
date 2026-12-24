// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { Box, CalendarDays, FileText } from "lucide-react";
import { graphNodeColor } from "./utils/graphColors";

const nodeIcons = { entity: Box, event: CalendarDays, original_text: FileText };

function iconKey(type?: string) {
  if (type === "event") return "event";
  if (type === "original_text" || type === "text") return "original_text";
  return "entity";
}

export default function GraphNodeIcon({
  type,
  size,
}: {
  type?: string;
  size: number;
}) {
  const Icon = nodeIcons[iconKey(type)];
  return <Icon size={size} aria-hidden />;
}

function foreground(type: string) {
  return type === "event" ? "var(--color-warning-bold)" : "white";
}

export function GraphNodeSwatch({ type }: { type: string }) {
  return (
    <span
      aria-hidden
      className="inline-flex size-5 shrink-0 items-center justify-center rounded-full"
      style={{ backgroundColor: graphNodeColor(type), color: foreground(type) }}
    >
      <GraphNodeIcon type={type} size={14} />
    </span>
  );
}

export function GraphCanvasIcon({
  type,
  radius,
}: {
  type: string;
  radius: number;
}) {
  return (
    <g
      color={foreground(type)}
      transform={`scale(${(radius * 1.32) / 24}) translate(-12 -12)`}
      pointerEvents="none"
    >
      <GraphNodeIcon type={type} size={24} />
    </g>
  );
}
