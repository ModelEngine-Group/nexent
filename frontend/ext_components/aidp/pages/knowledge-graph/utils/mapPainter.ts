// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { MapLinks } from "./mapLinks";
import { graphNodeColor } from "./graphColors";
import { kinds, other, type GraphMap } from "./overview";

const colors = kinds.map(graphNodeColor);
function rgba(color: string) {
  const value = parseInt(color.slice(1), 16);
  return ((value & 255) << 16) | (value & 0xff00) | (value >>> 16);
}
const ink = colors.map(rgba);

export type MapPanels = {
  left: boolean;
  right: boolean;
  top: boolean;
  bottom: boolean;
};
type Camera = { x: number; y: number; s: number };
type Hit = { x: number; y: number; w: number; id: number; hidden?: boolean };

function bounds(xy: Float32Array, indices?: number[]) {
  let l = Infinity,
    r = -Infinity,
    t = Infinity,
    b = -Infinity;
  const n = indices?.length ?? xy.length / 2;
  for (let k = 0; k < n; k++) {
    const i = (indices?.[k] ?? k) * 2;
    l = Math.min(l, xy[i]);
    r = Math.max(r, xy[i]);
    t = Math.min(t, xy[i + 1]);
    b = Math.max(b, xy[i + 1]);
  }
  return {
    x: (l + r) / 2,
    y: (t + b) / 2,
    w: Math.max(1, r - l),
    h: Math.max(1, b - t),
  };
}

// The index and camera are independent of the detail panel and network state.
export class MapPainter {
  private ctx: CanvasRenderingContext2D;
  private box;
  private unit: number;
  private readonly divisions: number;
  private readonly cells: (number[] | undefined)[];
  private hits: Hit[] = [];
  private links = new MapLinks();
  private raster = document.createElement("canvas");
  private dots?: ImageData;
  private view: Camera = { x: 0, y: 0, s: 0 };
  private previous?: Camera;
  private selected = -1;
  private focus = -1;
  private frame = 0;
  private timer = 0;
  private moving = false;
  private w = 0;
  private h = 0;
  private neighbors: number[] = [];
  private base = 1;
  private step = 1;
  private pointer?: { x: number; y: number; origin: Camera; moved: boolean };
  private tint = -1;
  private panels?: MapPanels;
  private outside = -1;
  private hoverTimer = 0;
  private spacing: Float32Array;
  private adjacent: Uint8Array;
  private anchors: number[] = [];
  private labelWidths = new Map<string, number>();
  private lastScale = 0;
  private lastDpr = 0;
  setPanels(panels?: MapPanels) {
    if (
      this.panels?.left === panels?.left &&
      this.panels?.right === panels?.right &&
      this.panels?.top === panels?.top &&
      this.panels?.bottom === panels?.bottom
    )
      return;
    this.panels = panels;
    this.schedule();
  }
  // Use the unobscured rectangle only on explicit navigation, never when a panel opens.
  private visibleArea() {
    const p = this.panels;
    const l = p?.left ? 364 : 0,
      r = p?.right ? 364 : 0,
      t = p?.top ? this.h * 0.46 : 0,
      b = p?.bottom ? this.h * 0.46 + 48 : 0;
    return {
      dx: (l - r) / 2,
      dy: (t - b) / 2,
      width: Math.max(1, this.w - l - r),
      height: Math.max(1, this.h - t - b),
    };
  }
  private remember() {
    this.previous = { ...this.view };
    this.onHistory?.(true);
  }
  private frameBox(box: ReturnType<typeof bounds>, scale?: number) {
    const { dx, dy, width, height } = this.visibleArea();
    const s =
      scale ??
      Math.min(
        (width * 0.86) / box.w,
        (height * 0.79) / box.h,
        this.base * 4000
      );
    this.view = { x: box.x - dx / s, y: box.y - dy / s, s };
  }

  private relations = false;
  setRelations(show: boolean) {
    this.relations = show;
    this.schedule();
  }
  private overview?: HTMLCanvasElement;
  private edgePreview?: HTMLCanvasElement;

  // A large subgraph can have thousands of long lines that cross the viewport.
  // Rasterise their world-space projection once while moving. As soon as the
  // camera rests, paint the visible edges and their labels at native resolution.
  private previewEdges(ends: Uint32Array) {
    const { x, y, w, h } = this.box;
    const { xy } = this.graph;
    const scale = 1200 / Math.max(w, h);
    const layer = document.createElement("canvas");
    layer.width = Math.ceil(w * scale);
    layer.height = Math.ceil(h * scale);
    const ctx = layer.getContext("2d")!;
    ctx.strokeStyle = "rgba(109,149,201,.48)";
    ctx.lineWidth = 0.8;
    ctx.beginPath();
    for (let j = 0; j < ends.length; j += 2) {
      const a = ends[j] * 2,
        b = ends[j + 1] * 2;
      ctx.moveTo((xy[a] - x + w / 2) * scale, (xy[a + 1] - y + h / 2) * scale);
      ctx.lineTo((xy[b] - x + w / 2) * scale, (xy[b + 1] - y + h / 2) * scale);
    }
    ctx.stroke();
    return layer;
  }
  // Cache a point layer for distant views. Labels, hits and edges still use
  // original coordinates, including all endpoints of a selected hub.
  private makeDensity() {
    const { xy, kind } = this.graph,
      { x, y, w, h } = this.box;
    const layer = document.createElement("canvas");
    const s = 1800 / Math.max(w, h);
    const W = (layer.width = Math.ceil(w * s) + 2);
    const H = (layer.height = Math.ceil(h * s) + 2);
    const ctx = layer.getContext("2d")!,
      image = ctx.createImageData(W, H);
    const pixels = new Uint32Array(image.data.buffer);
    const density = new Uint32Array(pixels.length);
    for (let i = 0; i < kind.length; i++) {
      const px = 1 + Math.floor((xy[2 * i] - x + w / 2) * s),
        py = 1 + Math.floor((xy[2 * i + 1] - y + h / 2) * s);
      const k = py * W + px;
      density[k]++;
      const color = ink[kind[i]];
      if (
        kind[i] === 0 ||
        !pixels[k] ||
        (kind[i] === 2 && (pixels[k] & 0xffffff) !== ink[0])
      )
        pixels[k] = color | 0xd0000000;
    }
    for (let i = 0; i < pixels.length; i++)
      if (density[i]) {
        const a = Math.min(250, 160 + 22 * density[i]);
        pixels[i] = (a << 24) | (pixels[i] & 0xffffff);
        if (!pixels[i - 1]) pixels[i - 1] = (pixels[i] & 0xffffff) | 0x65000000;
        if (!pixels[i + W]) pixels[i + W] = (pixels[i] & 0xffffff) | 0x65000000;
      }
    ctx.putImageData(image, 0, 0);
    return layer;
  }

  constructor(
    private canvas: HTMLCanvasElement,
    private graph: GraphMap,
    private local: boolean,
    private marker: SVGSVGElement,
    private tooltip: HTMLDivElement,
    private onOutside?: (count: number) => void,
    private onHistory?: (available: boolean) => void
  ) {
    this.spacing = new Float32Array(graph.kind.length);
    this.adjacent = new Uint8Array(graph.kind.length);

    this.ctx = canvas.getContext("2d")!;
    this.box = bounds(graph.xy);
    if (graph.kind.length > 40000) this.overview = this.makeDensity();
    this.divisions = graph.kind.length > 40000 ? 512 : 128;
    this.cells = new Array(this.divisions * this.divisions);
    this.unit = Math.max(this.box.w, this.box.h) / (this.divisions - 1);
    for (let i = 0; i < graph.kind.length; i++) {
      const x = this.cell(graph.xy[i * 2] - this.box.x),
        y = this.cell(graph.xy[i * 2 + 1] - this.box.y);
      (this.cells[y * this.divisions + x] ??= []).push(i);
    }
  }
  private cell(v: number) {
    return Math.min(
      this.divisions - 1,
      Math.max(0, Math.floor(this.divisions / 2 + v / this.unit))
    );
  }
  private visit(
    x: number,
    y: number,
    dx: number,
    dy: number,
    fn: (i: number) => void
  ) {
    const left = this.cell(x - this.box.x - dx),
      right = this.cell(x - this.box.x + dx);
    const top = this.cell(y - this.box.y - dy),
      bottom = this.cell(y - this.box.y + dy);
    for (let b = top; b <= bottom; b++)
      for (let a = left; a <= right; a++) {
        const ids = this.cells[b * this.divisions + a];
        if (!ids) continue;
        for (let k = 0; k < ids.length; k++) fn(ids[k]);
      }
  }
  resize() {
    const { clientWidth: w, clientHeight: h } = this.canvas;
    if (!w || !h) return;
    const dpr = Math.min(2, devicePixelRatio || 1);
    if (this.w === w && this.h === h && dpr === this.lastDpr) return;
    this.lastDpr = dpr;
    this.w = w;
    this.h = h;
    this.canvas.width = w * dpr;
    this.canvas.height = h * dpr;
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.base = Math.min((w * 0.88) / this.box.w, (h * 0.82) / this.box.h);
    if (!this.view.s) this.fit();
    else this.schedule();
  }
  fit() {
    this.frameBox(this.box);
    this.onHistory?.(false);
    this.previous = undefined;
    this.schedule();
  }
  select(id: number, tint = -1) {
    this.tint = tint;
    const { offsets, incident, ends } = this.graph;
    if (id !== this.selected) {
      this.selected = id;
      if (id >= 0) this.focus = -1;
      for (const i of this.neighbors) this.adjacent[i] = 0;
      this.neighbors = [];
      if (id >= 0 && offsets && incident && ends) {
        for (let j = offsets[id]; j < offsets[id + 1]; j++)
          this.neighbors.push(other(ends, incident[j], id));
        for (const i of this.neighbors) this.adjacent[i] = 1;
      }
    }
    this.schedule();
  }
  locate(i: number) {
    const { xy } = this.graph;
    this.focus = i;
    if (i >= 0) {
      this.remember();
      this.frameBox(
        { x: xy[i * 2], y: xy[i * 2 + 1], w: 1, h: 1 },
        this.base *
          Math.min(55, Math.max(2, Math.sqrt(this.graph.kind.length) / 6))
      );
    }
    this.schedule();
  }
  showAll() {
    if (this.selected < 0) return;
    const box = bounds(this.graph.xy, [this.selected, ...this.neighbors]);
    this.remember();
    if (this.neighbors.length <= 12) {
      const { width, height } = this.visibleArea();
      // Leave room for names on sparse connections, including the endpoints
      // nearest to the inspector. Use the same zoom cap as the wheel handler.
      this.frameBox(
        box,
        Math.min(
          Math.max(width * 0.48, width - 250) / box.w,
          Math.max(height * 0.52, height - 128) / box.h,
          this.base * 4000
        )
      );
    } else this.frameBox(box);
    this.schedule();
  }
  back() {
    if (this.previous) this.view = this.previous;
    this.previous = undefined;
    this.onHistory?.(false);
    this.schedule();
  }
  zoom(factor: number, x = this.w / 2, y = this.h / 2) {
    const v = this.view;
    const s = Math.max(
      this.base * 0.25,
      Math.min(this.base * 4000, v.s * factor)
    );
    v.x += (x - this.w / 2) * (1 / v.s - 1 / s);
    v.y += (y - this.h / 2) * (1 / v.s - 1 / s);
    v.s = s;
    this.schedule(true);
  }
  down(x: number, y: number) {
    this.hideTip();
    this.pointer = { x, y, origin: { ...this.view }, moved: false };
  }
  move(x: number, y: number) {
    const p = this.pointer;
    if (!p) {
      this.hideTip();
      if (this.moving) return;
      this.hoverTimer = window.setTimeout(() => {
        const id = this.pick(x, y);
        const text =
          id < -1 ? this.graph.edgeNames?.[-2 - id] : this.graph.names?.[id];
        if (!text) return;
        const el = this.tooltip;
        el.textContent = text;
        el.hidden = false;
        el.style.left =
          Math.max(4, Math.min(x + 14, this.w - el.offsetWidth - 4)) + "px";
        el.style.top =
          Math.max(
            4,
            y + el.offsetHeight + 20 > this.h
              ? y - el.offsetHeight - 12
              : y + 14
          ) + "px";
      }, 240);
      return;
    }
    const dx = x - p.x,
      dy = y - p.y;
    if (!p.moved && Math.abs(dx) + Math.abs(dy) < 3) return;
    p.moved = true;
    this.view = {
      x: p.origin.x - dx / p.origin.s,
      y: p.origin.y - dy / p.origin.s,
      s: p.origin.s,
    };
    this.schedule(true);
  }
  up(x: number, y: number) {
    const p = this.pointer;
    this.pointer = undefined;
    if (!p || p.moved) return;
    return this.pick(x, y);
  }
  cancel() {
    this.pointer = undefined;
    this.hideTip();
  }
  hideTip() {
    clearTimeout(this.hoverTimer);
    this.tooltip.hidden = true;
  }
  private pick(x: number, y: number) {
    const active = this.selected >= 0 ? this.selected : this.focus;
    if (
      active >= 0 &&
      Math.hypot(
        x -
          this.w / 2 -
          (this.graph.xy[active * 2] - this.view.x) * this.view.s,
        y -
          this.h / 2 -
          (this.graph.xy[active * 2 + 1] - this.view.y) * this.view.s
      ) <= 16
    )
      return active;
    for (const hit of this.hits)
      if (
        !hit.hidden &&
        Math.abs(x - hit.x) < hit.w &&
        Math.abs(y - hit.y) < 12
      )
        return hit.id;
    const { xy } = this.graph,
      v = this.view;
    const X = v.x + (x - this.w / 2) / v.s,
      Y = v.y + (y - this.h / 2) / v.s;
    let d = (15 / v.s) ** 2,
      id = -1;
    this.visit(X, Y, 15 / v.s, 15 / v.s, (i) => {
      const ds = (xy[i * 2] - X) ** 2 + (xy[i * 2 + 1] - Y) ** 2;
      if (ds < d) {
        d = ds;
        id = i;
      }
    });
    if (id < 0) return -1;
    // Leave genuine empty space clickable, especially between small event dots.
    const r = this.spacing[id] ? this.radius(id) : 2;
    return Math.sqrt(d) * v.s <= Math.max(4.5, r + 2) ? id : -1;
  }
  destroy() {
    this.hideTip();
    cancelAnimationFrame(this.frame);
    clearTimeout(this.timer);
  }
  private schedule(moving = false) {
    this.hideTip();
    if (moving) {
      this.moving = true;
      clearTimeout(this.timer);
      this.timer = window.setTimeout(() => {
        this.moving = false;
        this.schedule();
      }, 110);
    }
    if (!this.frame)
      this.frame = requestAnimationFrame(() => {
        this.frame = 0;
        this.paint();
      });
  }

  // Neighbor spacing is measured in graph coordinates and cached, so the
  // arrival of a dense group at one edge cannot resize the rest of the map.
  private gap(i: number) {
    if (this.spacing[i]) return this.spacing[i];
    const { xy } = this.graph,
      x = xy[i * 2],
      y = xy[i * 2 + 1];
    const count = this.graph.kind.length;
    const reach =
      count < 1500
        ? this.unit * Math.min(64, 180 / Math.sqrt(count))
        : count < 16000
          ? this.unit * 4
          : this.unit;
    let best = reach * reach;
    this.visit(x, y, reach, reach, (j) => {
      if (j === i) return;
      const dx = xy[j * 2] - x,
        dy = xy[j * 2 + 1] - y;
      best = Math.min(best, dx * dx + dy * dy);
    });
    return (this.spacing[i] = Math.max(0.00001, Math.sqrt(best)));
  }

  private radius(i: number) {
    const maxRadius = Math.max(
      2.2,
      Math.min(
        13,
        Math.sqrt(this.view.s / this.base) *
          Math.max(1.1, Math.sqrt(12000 / this.graph.kind.length))
      )
    );
    return Math.min(maxRadius, Math.max(1.8, this.gap(i) * this.view.s * 0.42));
  }
  private paint() {
    const {
      ctx: c,
      w,
      h,
      view: { x, y, s },
      selected: id,
      graph: g,
    } = this;
    if (!w || !h) return;
    const { xy, kind, degree } = g,
      z = s / this.base;
    const X = (i: number) => (xy[2 * i] - x) * s + w / 2;
    const Y = (i: number) => (xy[2 * i + 1] - y) * s + h / 2;
    const inside = (i: number) =>
      X(i) >= 0 && X(i) < w && Y(i) >= 0 && Y(i) < h;
    const selected = id >= 0 ? id : this.focus;
    const points: number[] = [];
    // Blend the density atlas into individual marks instead of switching from
    // an enlarged atlas to one faint pixel at a single zoom threshold.
    const atlasAlpha = this.overview
      ? Math.min(1, Math.max(0, (4.75 - z) / 2))
      : 0;
    if (atlasAlpha < 1)
      this.visit(x, y, (w / 2 + 20) / s, (h / 2 + 20) / s, (i) => {
        if (X(i) > -16 && X(i) < w + 16 && Y(i) > -16 && Y(i) < h + 16)
          points.push(i);
      });
    c.clearRect(0, 0, w, h);
    if (this.overview && atlasAlpha > 0) {
      const box = this.box,
        atlas = this.overview;
      c.globalAlpha = atlasAlpha * (id >= 0 ? 0.29 : 1);
      c.drawImage(
        atlas,
        1,
        1,
        atlas.width - 2,
        atlas.height - 2,
        (box.x - box.w / 2 - x) * s + w / 2,
        (box.y - box.h / 2 - y) * s + h / 2,
        box.w * s,
        box.h * s
      );
      c.globalAlpha = 1;
    }
    const near =
      id >= 0 && (!this.moving || this.neighbors.length < 900)
        ? this.neighbors.filter(inside)
        : [];
    const drawn =
      id >= 0
        ? this.links.draw(
            c,
            w,
            h,
            id,
            this.neighbors,
            X,
            Y,
            this.moving,
            s,
            kind,
            ink
          )
        : 0;
    if (this.onOutside && !this.moving) {
      const area = this.visibleArea();
      let visible = 0;
      for (const i of near) {
        if (
          Math.abs(X(i) - w / 2 - area.dx) < area.width / 2 &&
          Math.abs(Y(i) - h / 2 - area.dy) < area.height / 2
        )
          visible++;
      }
      const outside = this.neighbors.length - visible;
      if (this.outside !== outside) {
        this.outside = outside;
        this.onOutside(outside);
      }
    }
    if (this.local && id < 0 && g.ends && this.moving && g.ends.length > 3000) {
      const layer = (this.edgePreview ??= this.previewEdges(g.ends));
      const box = this.box;
      c.globalAlpha = Math.min(1, 3 / z);
      c.drawImage(
        layer,
        (box.x - box.w / 2 - x) * s + w / 2,
        (box.y - box.h / 2 - y) * s + h / 2,
        box.w * s,
        box.h * s
      );
      c.globalAlpha = 1;
    } else if (this.local && id < 0 && g.ends) {
      c.strokeStyle = "#87a6cd";
      c.globalAlpha = 0.37;
      c.lineWidth = 0.7;
      c.beginPath();
      for (let k = 0; k < g.ends.length; k += 2) {
        const a = g.ends[k],
          b = g.ends[k + 1];
        if (!inside(a) && !inside(b)) continue;
        c.moveTo(X(a), Y(a));
        c.lineTo(X(b), Y(b));
      }
      c.stroke();
      c.globalAlpha = 1;
    }

    // Fade between pixel footprints and circles rather than changing every
    // dot when a few more points enter the viewport.
    const density = Math.min(1, Math.max(0, (points.length - 2700) / 800));
    const dense = density === 1;
    const faded = (i: number) =>
      id >= 0 ? !this.adjacent[i] : this.tint >= 0 && kind[i] !== this.tint;
    if (density > 0) {
      const layer = this.raster;
      if (layer.width !== w || layer.height !== h) {
        layer.width = w;
        layer.height = h;
      }
      const context = layer.getContext("2d")!;
      if (!this.dots || this.dots.width !== w || this.dots.height !== h)
        this.dots = context.createImageData(w, h);
      const image = this.dots,
        pix = new Uint32Array(image.data.buffer);
      pix.fill(0);
      // Draw a compact footprint with full-strength centers even between
      // distant density rendering and the close-up circle renderer.
      for (const i of points) {
        const px = Math.floor(X(i)),
          py = Math.floor(Y(i));
        if (px < 1 || py < 1 || px >= w - 1 || py >= h - 1) continue;
        const k = py * w + px,
          alpha = faded(i) ? 58 : 224;
        if (pix[k] >>> 24 > alpha) continue;
        const color = ink[kind[i]];
        pix[k] = color | (alpha << 24);
        const side = color | ((alpha * 0.68) << 24);
        if (!pix[k - 1]) pix[k - 1] = side;
        if (!pix[k + 1]) pix[k + 1] = side;
        if (!pix[k - w]) pix[k - w] = side;
        if (!pix[k + w]) pix[k + w] = side;
        const rim = color | ((alpha * 0.23) << 24);
        if (!pix[k - w - 1]) pix[k - w - 1] = rim;
        if (!pix[k - w + 1]) pix[k - w + 1] = rim;
        if (!pix[k + w - 1]) pix[k + w - 1] = rim;
        if (!pix[k + w + 1]) pix[k + w + 1] = rim;
      }
      context.putImageData(image, 0, 0);
      c.globalAlpha = (1 - atlasAlpha) * density;
      c.drawImage(layer, 0, 0);
      c.globalAlpha = 1;
    }
    const radius = (i: number) => this.radius(i);
    const dot = (i: number, r: number) => {
      c.fillStyle = colors[kind[i]];
      c.beginPath();
      c.arc(X(i), Y(i), r, 0, 2 * Math.PI);
      c.fill();
      if (r >= 3.5) {
        c.strokeStyle = "white";
        c.lineWidth = Math.min(1.6, r * 0.2);
        c.stroke();
      }
    };
    if (!dense) {
      for (const i of points) {
        if (i === selected) continue;
        c.globalAlpha =
          (1 - atlasAlpha) * (1 - density) * (faded(i) ? 0.25 : 1);
        dot(i, radius(i));
      }
      c.globalAlpha = 1;
    }
    if (
      id >= 0 &&
      near.length < 650 &&
      (!this.moving || !dense || this.neighbors.length <= 12)
    ) {
      for (const i of near) if (i !== id) dot(i, Math.max(3.2, radius(i)));
    }
    const marker = this.marker.style;
    if (selected >= 0 && inside(selected)) {
      marker.transform =
        "translate(" + (X(selected) - 21) + "px," + (Y(selected) - 21) + "px)";
      marker.visibility = "visible";
    } else marker.visibility = "hidden";
    c.font = "500 12px system-ui";
    c.textAlign = "center";
    c.textBaseline = "middle";
    this.hits = [];
    // Reserve space just beyond the viewport. Tags fade near the edge
    // without giving their positions to another node during a drag.
    const prior = this.anchors;
    const anchors: number[] = [];
    const placed = new Set<number>();
    const maxLabels = Math.max(12, Math.ceil((w * h) / 27500));
    let visibleLabels = 0;
    const label = (i: number, name: string) => {
      if (placed.has(i) || !name) return;
      const xx = X(i),
        yy = Y(i) - 32;
      if (xx < -145 || xx > w + 145 || yy < -34 || yy > h + 34) return;
      const text =
        (name.length > 19 ? name.slice(0, 18) + "…" : name) +
        (z < 4 ? " · " + degree[i].toLocaleString() : "");
      let ww = this.labelWidths.get(text);
      if (!ww) {
        ww = c.measureText(text).width / 2 + 7;
        if (this.labelWidths.size > 4096) this.labelWidths.clear();
        this.labelWidths.set(text, ww);
      }
      if (
        this.hits.some(
          (a) => Math.abs(a.x - xx) < a.w + ww + 7 && Math.abs(a.y - yy) < 46
        )
      )
        return;
      if (
        i !== selected &&
        selected >= 0 &&
        Math.abs(X(selected) - xx) < ww + 23 &&
        Math.abs(Y(selected) - yy) < 34
      )
        return;
      placed.add(i);
      anchors.push(i);
      const margin = Math.min(xx - ww, w - xx - ww, yy - 11, h - yy - 11);
      this.hits.push({ x: xx, y: yy, id: i, w: ww, hidden: margin <= 0 });
      if (margin <= 0) return;
      visibleLabels++;
      c.globalAlpha = Math.min(1, margin / 18);
      if (i !== selected) {
        c.strokeStyle = "rgba(69,105,153,.58)";
        c.lineWidth = 1;
        c.beginPath();
        c.moveTo(xx, yy + 11);
        c.lineTo(
          xx,
          Y(i) - (dense || atlasAlpha > 0 ? 3.5 : Math.max(3.5, radius(i)))
        );
        c.stroke();
      }
      c.fillStyle = "rgba(255,255,255,.96)";
      c.strokeStyle = "#d6e5f8";
      c.lineWidth = 1;
      c.beginPath();
      c.roundRect(xx - ww, yy - 11, ww * 2, 22, 6);
      c.fill();
      c.stroke();
      c.fillStyle = "#19375f";
      c.fillText(text, xx, yy);
      if (i !== selected && (dense || atlasAlpha > 0 || radius(i) < 3.5))
        dot(i, 3.5);
      c.globalAlpha = 1;
    };
    if (selected >= 0 && g.names) label(selected, g.names[selected]);
    if (id >= 0 && this.neighbors.length <= 12 && g.names) {
      for (const i of this.neighbors) label(i, g.names[i]);
    }
    if (g.names && (this.lastScale === s || this.moving)) {
      for (const i of prior)
        if (z > 3 && (kind[i] === 0 || z > 18) && (id < 0 || this.adjacent[i]))
          label(i, g.names[i]);
    }
    this.lastScale = s;
    if (id < 0) for (const [i, name] of g.labels) label(i, name);
    this.anchors = anchors;
    if (
      this.local &&
      this.relations &&
      !this.moving &&
      g.ends &&
      g.edgeNames &&
      points.length < 500
    ) {
      const e = g.ends;
      for (let j = 0; j < e.length && this.hits.length < 45; j += 2) {
        const a = e[j],
          b = e[j + 1];
        if (id >= 0 && a !== id && b !== id) continue;
        if (
          !inside(a) ||
          !inside(b) ||
          Math.hypot(X(a) - X(b), Y(a) - Y(b)) < 100
        )
          continue;
        const xx = (X(a) + X(b)) / 2,
          yy = (Y(a) + Y(b)) / 2;
        const name = g.edgeNames[j / 2];
        const text = name.length > 14 ? name.slice(0, 13) + "…" : name,
          ww = c.measureText(text).width / 2 + 3;
        if (
          this.hits.some(
            (hit) =>
              Math.abs(hit.x - xx) < ww + hit.w && Math.abs(hit.y - yy) < 24
          )
        )
          continue;
        this.hits.push({ x: xx, y: yy, w: ww, id: -2 - j / 2 });
        c.fillStyle = "rgba(255,255,255,.92)";
        c.fillRect(xx - ww, yy - 9, ww * 2, 18);
        c.fillStyle = "#4a6385";
        c.fillText(text, xx, yy);
      }
    }
    if (z > 3 && g.names && !(this.moving && dense)) {
      // Pick a representative in each screen region before applying collision
      // checks. Iterating the spatial index directly would fill only the top rows.
      const candidates = new Map<number, number>();
      const cols = Math.ceil(w / 145) + 2;
      for (const i of id >= 0 ? near : points) {
        if (placed.has(i) || (kind[i] !== 0 && z <= 18)) continue;
        const bin = Math.floor(Y(i) / 95) * cols + Math.floor(X(i) / 145);
        const old = candidates.get(bin);
        if (old === undefined || degree[old] < degree[i])
          candidates.set(bin, i);
      }
      for (const i of [...candidates.values()].sort(
        (a, b) => degree[b] - degree[a]
      )) {
        if (visibleLabels >= maxLabels) break;
        label(i, g.names[i]);
      }
    }
    this.canvas.dataset.drawn = String(drawn);
    this.canvas.dataset.selected = String(id);
    this.canvas.dataset.scale = z.toFixed(2);
    this.canvas.dataset.frame = String(++this.step);
  }
}
