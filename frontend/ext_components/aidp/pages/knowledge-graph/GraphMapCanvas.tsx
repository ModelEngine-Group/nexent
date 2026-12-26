// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  useEffect,
  useLayoutEffect,
  useImperativeHandle,
  useRef,
  type MutableRefObject,
} from "react";
import { useTranslation } from "react-i18next";
import { Button, Space } from "antd";
import { Maximize2, Minimize2, Minus, Plus, Scan } from "lucide-react";
import { MapPainter } from "./utils/mapPainter";
import type { GraphMap } from "./utils/overview";

interface Props {
  graph: GraphMap;
  selected: number;
  local?: boolean;
  tint?: number;
  focus?: number;
  onSelect: (i: number) => void;
  onToggleFullscreen: () => void;
  fullscreen: boolean;
  painter?: MutableRefObject<MapPainter | null>;
  onEdge?: (i: number) => void;
  showRelations?: boolean;
  onContext?: (i: number, x: number, y: number) => void;
}

export default function GraphMapCanvas({
  graph,
  selected,
  local = false,
  tint = -1,
  focus = -1,
  onSelect,
  fullscreen,
  onToggleFullscreen,
  painter,
  onContext,
  onEdge,
  showRelations = false,
}: Props) {
  const { t } = useTranslation();
  const canvas = useRef<HTMLCanvasElement>(null),
    ref = useRef<MapPainter | null>(null);
  useLayoutEffect(() => {
    const el = canvas.current!;
    const p = (ref.current = new MapPainter(el, graph, local));
    const observer = new ResizeObserver(() => p.resize());
    observer.observe(el);
    p.resize();
    const wheel = (e: WheelEvent) => {
      e.preventDefault();
      p.zoom(
        Math.exp(-Math.max(-250, Math.min(250, e.deltaY)) * 0.0025),
        e.offsetX,
        e.offsetY
      );
    };
    el.addEventListener("wheel", wheel, { passive: false });
    return () => {
      p.destroy();
      observer.disconnect();
      el.removeEventListener("wheel", wheel);
      ref.current = null;
    };
  }, [graph, local]);
  useImperativeHandle(painter, () => ref.current!);
  useEffect(
    () => ref.current?.select(selected, tint),
    [selected, graph, ref, tint]
  );
  useEffect(() => ref.current?.locate(focus), [focus, graph]);
  useEffect(
    () => ref.current?.setRelations(showRelations),
    [showRelations, graph]
  );
  return (
    <>
      <canvas
        ref={canvas}
        aria-label={t("aidpKnowledge.graphCanvasAria")}
        tabIndex={0}
        data-graph={local ? "subgraph" : "overview"}
        data-nodes={graph.kind.length}
        data-edges={(graph.ends?.length ?? 0) / 2}
        className="absolute inset-0 h-full w-full cursor-grab touch-none outline-none active:cursor-grabbing"
        onKeyDown={(e) => {
          if (e.key === "0") ref.current?.fit();
          if (e.key === "+") ref.current?.zoom(1.4);
          if (e.key === "-") ref.current?.zoom(0.7);
        }}
        onPointerDown={(e) => {
          e.currentTarget.setPointerCapture(e.pointerId);
          ref.current?.down(e.nativeEvent.offsetX, e.nativeEvent.offsetY);
        }}
        onPointerMove={(e) =>
          ref.current?.move(e.nativeEvent.offsetX, e.nativeEvent.offsetY)
        }
        onContextMenu={(e) => e.preventDefault()}
        onPointerUp={(e) => {
          const { offsetX: x, offsetY: y } = e.nativeEvent;
          const i = ref.current?.up(x, y);
          if (i === undefined) return;
          if (i < -1) {
            onEdge?.(-i - 2);
            return;
          }
          if (e.button === 2 && i >= 0 && onContext) onContext(i, x, y);
          else onSelect(i);
        }}
      />
      <Space.Compact className="!absolute bottom-3 right-3 z-10 shadow-sm">
        <Button
          title={t("aidpKnowledge.graphZoomOut")}
          icon={<Minus size={15} />}
          onClick={() => ref.current?.zoom(0.7)}
        />
        <Button
          title={t("aidpKnowledge.graphZoomIn")}
          icon={<Plus size={15} />}
          onClick={() => ref.current?.zoom(1.4)}
        />
        <Button
          title={t("aidpKnowledge.graphFitView")}
          icon={<Scan size={15} />}
          onClick={() => ref.current?.fit()}
        />
        <Button
          title={t(
            fullscreen
              ? "aidpKnowledge.graphExitFullscreen"
              : "aidpKnowledge.graphFullscreen"
          )}
          icon={fullscreen ? <Minimize2 size={15} /> : <Maximize2 size={15} />}
          onClick={onToggleFullscreen}
        />
      </Space.Compact>
    </>
  );
}
