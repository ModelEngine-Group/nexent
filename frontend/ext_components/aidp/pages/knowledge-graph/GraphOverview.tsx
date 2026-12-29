// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import React, { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  Alert,
  AutoComplete,
  Button,
  Input,
  Pagination,
  Progress,
  Spin,
  Tooltip,
} from "antd";
import {
  ArrowLeft,
  ArrowRight,
  Globe2,
  RefreshCw,
  Search,
  Network,
  Scan,
  Undo2,
  Share2,
} from "lucide-react";
import type { AidpGraphNode } from "@/ext_components/aidp/shared/types/graph";
import { useGraphOverview } from "./hooks/useGraphOverview";
import { useGraphRelationNames } from "./hooks/useGraphRelationNames";
import { useGraphNodeDetail } from "./hooks/useAidpGraphQueries";
import { kinds, other } from "./utils/overview";
import type { MapPainter } from "./utils/mapPainter";
import GraphPanel from "./GraphPanel";
import GraphMapCanvas from "./GraphMapCanvas";
import { GraphNodeSwatch } from "./GraphNodeIcon";

interface Props {
  kb: string;
  target?: string;
  active: boolean;
  compact: boolean;
  stacked: boolean;
  statsLoading: boolean;
  fullscreen: boolean;
  onToggleFullscreen: () => void;
  onExplore: (node: AidpGraphNode) => void;
  typeName: (type: string) => string;
  statistics: (loadedNodes: number, loadedEdges: number) => React.ReactNode;
  onLocated: () => void;
}
const number = (v: number) => v.toLocaleString();
export default function GraphOverview({
  kb,
  target,
  active,
  compact,
  stacked,
  statsLoading,
  onExplore,
  typeName,
  statistics,
  onLocated,
  ...screen
}: Props) {
  const { t } = useTranslation(),
    rel = useGraphRelationNames();
  const { map, generate, progress, cancel, failure } = useGraphOverview(kb);
  const [selected, choose] = useState(-1),
    [focus, locate] = useState(-1);
  const [search, query] = useState(""),
    [missing, setMissing] = useState(false);
  const [page, turn] = useState(1);
  const [statsOpen, setStatsOpen] = useState(false);
  const [detailOpen, setDetailOpen] = useState(false);
  const [flipped, setFlipped] = useState(false);
  const [alignTop, setAlignTop] = useState(false);
  const [canReturn, setCanReturn] = useState(false);
  const [outside, setOutside] = useState(0);
  const painter = useRef<MapPainter | null>(null);
  const ready = !!map?.ids;
  const detail = useGraphNodeDetail(
    kb,
    selected >= 0 ? map?.ids?.[selected] : undefined,
    selected >= 0 && map?.kind[selected] !== 0
  );
  const options = useMemo(() => {
    const term = search.toLowerCase().trim();
    if (!map?.names || !term) return [];
    const hits: number[] = [];
    for (let i = 0; i < map.kind.length; i++) {
      if (!map.kind[i] && map.names[i].toLowerCase().includes(term))
        hits.push(i);
    }
    hits.sort(
      (a, b) =>
        map!.names![a].length - map!.names![b].length ||
        map.degree[b] - map.degree[a]
    );
    return hits.slice(0, 50).map((i) => ({
      value: String(i),
      label: (
        <div className="flex justify-between gap-2">
          <span className="truncate">{map.names![i]}</span>
          <span className="text-slate-400">{number(map.degree[i])}</span>
        </div>
      ),
    }));
  }, [search, map]);
  const counts = useMemo(() => {
    const result = [0, 0, 0];
    if (map) for (const k of map.kind) result[k]++;
    return result;
  }, [map]);
  function openDetail(open: boolean) {
    if (open && compact) setStatsOpen(false);
    setDetailOpen(open);
  }
  function select(i: number) {
    openDetail(i >= 0);
    turn(1);
    choose(i);
    setMissing(false);
  }
  function find(i: number) {
    select(-1);
    locate(i);
    openDetail(i >= 0);
    setFlipped(false);
    setAlignTop(false);
    if (i === focus) painter.current?.locate(i);
    query("");
    setMissing(i < 0);
  }
  useEffect(() => {
    if (!active || !target || !map?.ids) return;
    const id = map.ids.indexOf(target);
    const frame = requestAnimationFrame(() => {
      choose(-1);
      turn(1);
      locate(id);
      setDetailOpen(id >= 0);
      if (compact && id >= 0) setStatsOpen(false);
      setFlipped(false);
      setAlignTop(false);
      if (id === focus) painter.current?.locate(id);
      setMissing(id < 0);
      onLocated();
    });
    return () => cancelAnimationFrame(frame);
  }, [active, target, map, onLocated, focus, compact]);
  const [displayed, setDisplayed] = useState(map?.xy);
  if (displayed !== map?.xy) {
    setDisplayed(map?.xy);
    setDetailOpen(false);
    setCanReturn(false);
    setOutside(0);
    choose(-1);
    locate(-1);
    turn(1);
  }
  const current = selected >= 0 ? selected : focus;
  const pageSize = 6;
  const draw = !!map?.kind.length;
  const shown = draw && ready && current >= 0;
  const showDetail = shown && detailOpen;
  const showStats = statsOpen && !(compact && showDetail);
  const fitPanels = {
    left: !stacked && (shown && flipped ? showDetail : showStats),
    right: !stacked && (shown && flipped ? showStats : showDetail),
    top: stacked && alignTop && showDetail,
    bottom: stacked && ((showDetail && !alignTop) || showStats),
  };
  const status = progress?.stage;
  const progressText = status ? t("aidpKnowledge.mapStage" + status) : "";
  const banner = progress && (
    <div className="flex w-80 flex-col items-center gap-3 rounded-xl border border-blue-100 bg-white/95 p-5 text-sm shadow-sm">
      <Spin />
      <strong>{progressText}</strong>
      {progress.stage === "reading" && progress.total > 0 && (
        <>
          <Progress
            size="small"
            percent={Math.floor((100 * progress.rows) / progress.total)}
          />
          <span className="text-xs tabular-nums text-slate-500">
            {number(progress.rows)} / {number(progress.total)}
          </span>
        </>
      )}
      <Button size="small" onClick={cancel}>
        {t("aidpKnowledge.mapCancel")}
      </Button>
    </div>
  );
  return (
    <div
      style={{ display: active ? "flex" : "none" }}
      className="min-h-0 flex-1 flex-col"
    >
      <div className="flex min-h-12 flex-wrap items-center gap-3 border-b border-slate-100 px-3 py-2">
        <AutoComplete
          value={search}
          options={options}
          onSearch={query}
          onChange={query}
          disabled={!ready}
          onSelect={(value) => find(Number(value))}
          style={{ width: 280 }}
          allowClear
        >
          <Input
            prefix={<Search size={14} color="#94a3b8" />}
            placeholder={t("aidpKnowledge.mapSearch")}
            onPressEnter={() => {
              if (options.length) find(Number(options[0].value));
              else if (search) setMissing(true);
            }}
          />
        </AutoComplete>
        {ready &&
          kinds.map((type, i) => (
            <span
              key={type}
              className="flex items-center gap-1 text-xs text-slate-500"
            >
              <GraphNodeSwatch type={type} />
              {typeName(type)} {number(counts[i])}
            </span>
          ))}
        {ready && (
          <Button
            className="ml-auto"
            disabled={!!progress}
            icon={<RefreshCw size={14} />}
            onClick={() => void generate()}
          >
            {t("aidpKnowledge.mapAgain")}
          </Button>
        )}
      </div>
      <div className="relative flex min-h-0 flex-1 overflow-hidden">
        <div className="relative min-w-0 flex-1 bg-white">
          {draw && (
            <GraphMapCanvas
              graph={map}
              selected={selected}
              focus={focus}
              painter={painter}
              panels={fitPanels}
              onOutside={setOutside}
              onHistory={setCanReturn}
              onSelect={(i, point) => {
                if (ready) {
                  if (i >= 0) {
                    // Open away from the picked point. Never shift the camera to accommodate a panel.
                    setFlipped(!stacked && point.width - point.x < 378);
                    setAlignTop(stacked && point.y > point.height * 0.5);
                  }
                  locate(-1);
                  select(i);
                }
              }}
              {...screen}
            />
          )}
          {!draw && !progress && (
            <div className="absolute inset-0 flex flex-col items-center justify-center gap-4 text-center">
              <div className="rounded-full bg-blue-50 p-4 text-blue-500 ring-8 ring-blue-50/60">
                <Globe2 size={42} strokeWidth={1.3} />
              </div>
              <h3 className="text-lg font-semibold text-slate-800">
                {t(ready ? "aidpKnowledge.mapEmpty" : "aidpKnowledge.mapTitle")}
              </h3>
              <p className="max-w-sm px-4 text-sm leading-6 text-slate-500">
                {t("aidpKnowledge.mapIntro")}
              </p>
              <Button
                type="primary"
                size="large"
                onClick={() => void generate()}
              >
                {t("aidpKnowledge.mapBuild")}
              </Button>
            </div>
          )}
          {progress && (
            <div className="absolute inset-0 z-20 flex items-center justify-center">
              {banner}
            </div>
          )}
          {(failure || missing) && (
            <div className="absolute left-1/2 top-3 z-20 -translate-x-1/2">
              <Alert
                showIcon
                closable
                type={failure ? "error" : "info"}
                title={
                  failure
                    ? t("aidpKnowledge.mapFailed") + " " + failure
                    : t("aidpKnowledge.mapMissing")
                }
              />
            </div>
          )}
          <GraphPanel
            fullHeight
            side="stats"
            title={t("aidpKnowledge.graphStatsTitle")}
            open={showStats}
            flipped={shown && flipped}
            stacked={stacked}
            loading={statsLoading}
            onToggle={(open) => {
              if (open && compact) setDetailOpen(false);
              setStatsOpen(open);
            }}
          >
            {statistics(map?.kind.length ?? 0, (map?.ends?.length ?? 0) / 2)}
          </GraphPanel>
        </div>
        {shown && (
          <GraphPanel
            key={current}
            fullHeight
            side="detail"
            badge={
              <span className="flex items-center gap-1 text-xs text-gray-600">
                <GraphNodeSwatch type={kinds[map.kind[current]]} />
                {typeName(kinds[map.kind[current]])}
              </span>
            }
            title={t("aidpKnowledge.graphNodeDetailTitle")}
            open={detailOpen}
            stacked={stacked}
            flipped={flipped}
            alignTop={alignTop && showDetail}
            loading={detail.isFetching}
            onToggle={openDetail}
          >
            <div
              className={
                stacked ? "flex flex-col gap-3" : "flex h-full flex-col gap-3"
              }
            >
              <h3 className="max-h-28 shrink-0 overflow-auto text-base font-semibold leading-6 text-gray-900">
                {detail.data?.name || map.names![current]}
              </h3>
              <div className="grid grid-cols-3 gap-1.5">
                <Tooltip
                  placement="bottom"
                  title={t(
                    focus >= 0
                      ? "aidpKnowledge.mapShowHint"
                      : "aidpKnowledge.mapFitHint"
                  )}
                >
                  <Button
                    size="small"
                    className="!h-auto !min-h-8 !whitespace-normal !px-1 !text-xs"
                    icon={
                      focus >= 0 ? <Share2 size={14} /> : <Scan size={14} />
                    }
                    onClick={() => {
                      if (focus >= 0) {
                        select(focus);
                        locate(-1);
                      } else painter.current?.showAll();
                    }}
                  >
                    {t(
                      focus >= 0
                        ? "aidpKnowledge.mapShow"
                        : "aidpKnowledge.mapFit"
                    )}
                  </Button>
                </Tooltip>
                <Tooltip
                  placement="bottom"
                  title={t("aidpKnowledge.mapExploreHint")}
                >
                  <Button
                    size="small"
                    className="!h-auto !min-h-8 !whitespace-normal !px-1 !text-xs"
                    icon={<Network size={14} />}
                    onClick={() =>
                      onExplore(
                        detail.data ?? {
                          id: map.ids![current],
                          name: map.names![current],
                          type: kinds[map.kind[current]],
                          properties: {},
                        }
                      )
                    }
                  >
                    {t("aidpKnowledge.mapExplore")}
                  </Button>
                </Tooltip>
                <Tooltip
                  placement="bottom"
                  title={t(
                    canReturn
                      ? "aidpKnowledge.mapBackHint"
                      : "aidpKnowledge.mapNoHistory"
                  )}
                >
                  <Button
                    size="small"
                    className="!h-auto !min-h-8 !whitespace-normal !px-1 !text-xs"
                    icon={<Undo2 size={14} />}
                    disabled={!canReturn}
                    onClick={() => painter.current?.back()}
                  >
                    {t("aidpKnowledge.mapBack")}
                  </Button>
                </Tooltip>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-1 border-t border-gray-100 pt-3 text-sm font-semibold">
                {t("aidpKnowledge.mapDirect", {
                  count: number(map.degree[current]),
                })}
                {selected >= 0 && outside > 0 && (
                  <Tooltip title={t("aidpKnowledge.mapFitHint")}>
                    <button
                      type="button"
                      onClick={() => painter.current?.showAll()}
                      className="text-xs font-normal tabular-nums text-[var(--color-brand)] hover:underline"
                    >
                      {t("aidpKnowledge.mapOutside", {
                        count: number(outside),
                      })}
                    </button>
                  </Tooltip>
                )}
              </div>
              <div
                key={page}
                className={
                  stacked
                    ? "flex flex-col gap-1"
                    : "flex min-h-20 flex-1 flex-col gap-1 overflow-y-auto overscroll-contain"
                }
              >
                {map
                  .incident!.subarray(
                    map.offsets![current] + (page - 1) * pageSize,
                    Math.min(
                      map.offsets![current + 1],
                      map.offsets![current] + page * pageSize
                    )
                  )
                  .reduce<React.ReactNode[]>((rows, e, j) => {
                    const next = other(map.ends!, e, current),
                      forward = map.ends![e * 2] === current;
                    rows.push(
                      <button
                        key={j}
                        type="button"
                        className="flex min-w-0 shrink-0 flex-col gap-1 rounded-md bg-gray-50 px-2.5 py-2 text-left hover:bg-blue-50"
                        onClick={() => {
                          locate(-1);
                          select(next);
                          painter.current?.locate(next);
                        }}
                      >
                        <span className="flex w-full items-center gap-1 text-xs text-slate-500">
                          {forward ? (
                            <ArrowRight size={13} />
                          ) : (
                            <ArrowLeft size={13} />
                          )}
                          <span
                            className="truncate"
                            title={rel.full(map.relations![map.types![e]])}
                          >
                            {rel.label(map.relations![map.types![e]])}
                          </span>
                        </span>
                        <span className="flex w-full min-w-0 items-center gap-1.5 text-blue-700">
                          <GraphNodeSwatch type={kinds[map.kind[next]]} />
                          <span className="truncate" title={map.names![next]}>
                            {map.names![next]}
                          </span>
                        </span>
                      </button>
                    );
                    return rows;
                  }, [])}
              </div>
              <Pagination
                className="self-center"
                size="small"
                simple
                current={page}
                onChange={turn}
                pageSize={pageSize}
                total={map.degree[current]}
                hideOnSinglePage
                showSizeChanger={false}
              />
            </div>
          </GraphPanel>
        )}
      </div>
    </div>
  );
}
