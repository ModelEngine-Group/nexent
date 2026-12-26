// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { other, type GraphMap } from "./overview";

const colors = ["#2179e6", "#f3a31b", "#8554df"];
const ink = [0xebeb7823, 0xd51ba5ef, 0xcdea578d];
type Camera = { x: number; y: number; s: number };
type Hit = { x: number; y: number; w: number; id: number };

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
  private cells: number[][] = Array.from({ length: 128 * 128 }, () => []);
  private hits: Hit[] = [];
  private raster = document.createElement("canvas");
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
      const color =
        kind[i] === 0 ? 0xe77721 : kind[i] === 2 ? 0xea578d : 0x1ba5ef;
      if (
        kind[i] === 0 ||
        !pixels[k] ||
        (kind[i] === 2 && (pixels[k] & 0xffffff) !== 0xe77721)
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
    private local: boolean
  ) {
    this.ctx = canvas.getContext("2d")!;
    this.box = bounds(graph.xy);
    if (graph.kind.length > 40000) this.overview = this.makeDensity();
    this.unit = Math.max(this.box.w, this.box.h) / 127;
    for (let i = 0; i < graph.kind.length; i++) {
      const x = this.cell(graph.xy[i * 2] - this.box.x),
        y = this.cell(graph.xy[i * 2 + 1] - this.box.y);
      this.cells[y * 128 + x].push(i);
    }
  }
  private cell(v: number) {
    return Math.min(127, Math.max(0, Math.floor(64 + v / this.unit)));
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
        const ids = this.cells[b * 128 + a];
        for (let k = 0; k < ids.length; k++) fn(ids[k]);
      }
  }
  resize() {
    const { clientWidth: w, clientHeight: h } = this.canvas;
    if (!w || !h) return;
    this.w = w;
    this.h = h;
    const dpr = Math.min(2, devicePixelRatio || 1);
    this.canvas.width = w * dpr;
    this.canvas.height = h * dpr;
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.base = Math.min((w * 0.88) / this.box.w, (h * 0.82) / this.box.h);
    if (!this.view.s) this.fit();
    else this.schedule();
  }
  fit() {
    this.view = { x: this.box.x, y: this.box.y, s: this.base };
    this.previous = undefined;
    this.schedule();
  }
  select(id: number, tint = -1) {
    this.tint = tint;
    const { offsets, incident, ends } = this.graph;
    if (id !== this.selected) {
      this.selected = id;
      this.neighbors = [];
      if (id >= 0 && offsets && incident && ends) {
        for (let j = offsets[id]; j < offsets[id + 1]; j++)
          this.neighbors.push(other(ends, incident[j], id));
      }
    }
    this.schedule();
  }
  locate(i: number) {
    const { xy } = this.graph;
    this.focus = i;
    if (i >= 0) {
      this.previous = { ...this.view };
      this.view = {
        x: xy[2 * i],
        y: xy[2 * i + 1],
        s:
          this.base *
          Math.min(55, Math.max(2, Math.sqrt(this.graph.kind.length) / 6)),
      };
    }
    this.schedule();
  }
  showAll() {
    if (this.selected < 0) return;
    const box = bounds(this.graph.xy, [this.selected, ...this.neighbors]);
    this.previous = { ...this.view };
    this.view = {
      x: box.x,
      y: box.y,
      s: Math.min((this.w * 0.87) / box.w, (this.h * 0.82) / box.h),
    };
    this.schedule();
  }
  back() {
    if (this.previous) this.view = this.previous;
    this.previous = undefined;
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
    this.pointer = { x, y, origin: { ...this.view }, moved: false };
  }
  move(x: number, y: number) {
    const p = this.pointer;
    if (!p) return;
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
    for (const hit of this.hits)
      if (Math.abs(x - hit.x) < hit.w && Math.abs(y - hit.y) < 12)
        return hit.id;
    const { xy } = this.graph,
      v = this.view;
    const X = v.x + (x - this.w / 2) / v.s,
      Y = v.y + (y - this.h / 2) / v.s;
    let d = (10 / v.s) ** 2,
      id = -1;
    this.visit(X, Y, 10 / v.s, 10 / v.s, (i) => {
      const ds = (xy[i * 2] - X) ** 2 + (xy[i * 2 + 1] - Y) ** 2;
      if (ds < d) {
        d = ds;
        id = i;
      }
    });
    return id;
  }
  destroy() {
    cancelAnimationFrame(this.frame);
    clearTimeout(this.timer);
  }
  private schedule(moving = false) {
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
    const X = (i: number) => (xy[2 * i] - x) * s + w / 2,
      Y = (i: number) => (xy[2 * i + 1] - y) * s + h / 2;
    const inside = (i: number) =>
      X(i) >= 0 && X(i) < w && Y(i) >= 0 && Y(i) < h;
    const points: number[] = [];
    const atlas = this.overview && z < 4.5 ? this.overview : undefined;
    if (!atlas)
      this.visit(x, y, (w / 2 + 12) / s, (h / 2 + 12) / s, (i) => {
        if (inside(i)) points.push(i);
      });
    this.hits = [];
    c.clearRect(0, 0, w, h);
    if (atlas) {
      const box = this.box;
      c.globalAlpha = id >= 0 ? 0.25 : 1;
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
    const dense = points.length > 4500;
    const radius = Math.min(
      12,
      Math.max(
        1.7,
        Math.sqrt((w * h) / Math.max(1, atlas ? kind.length : points.length)) *
          0.11
      )
    );
    const dot = (i: number, r: number) => {
      c.fillStyle = colors[kind[i]];
      c.beginPath();
      c.arc(X(i), Y(i), r, 0, 2 * Math.PI);
      c.fill();
    };
    const marked = id >= 0 && inside(id);
    const near = marked ? this.neighbors.filter(inside) : [];
    const lines = near.length > 900;
    // Pixel accumulation avoids tens of thousands of antialiased strokes per interaction.
    if (dense || lines) {
      const step = this.moving && lines ? 0.3 : this.moving ? 0.7 : 1;
      const W = Math.ceil(w * step),
        H = Math.ceil(h * step);
      const layer = this.raster;
      if (layer.width !== W || layer.height !== H) {
        layer.width = W;
        layer.height = H;
      }
      const context = layer.getContext("2d")!;
      const image = context.createImageData(W, H),
        pix = new Uint32Array(image.data.buffer);
      const pixel = (i: number) =>
        Math.floor(Y(i) * step) * W + Math.floor(X(i) * step);
      if (dense)
        for (const i of points) {
          const k = pixel(i);
          const faded = id >= 0 || (this.tint >= 0 && kind[i] !== this.tint);
          const alpha = Math.min(
            faded ? 55 : 230,
            (pix[k] >>> 24) + (faded ? 13 : kind[i] === 0 ? 134 : 65)
          );
          pix[k] = (ink[kind[i]] & 0xffffff) | (alpha << 24);
        }
      if (lines) {
        const count = new Uint32Array(pix.length),
          x0 = X(id) * step,
          y0 = Y(id) * step;
        for (const i of near) {
          const dx = X(i) * step - x0,
            dy = Y(i) * step - y0,
            n = Math.max(1, Math.ceil(Math.max(Math.abs(dx), Math.abs(dy))));
          const a = dx / n,
            b = dy / n;
          for (let k = 0; k <= n; k++)
            count[((y0 + k * b) | 0) * W + ((x0 + k * a) | 0)]++;
        }
        const exposure = near.length > 10000 ? 31 : 52;
        for (let k = 0; k < count.length; k++)
          if (count[k])
            pix[k] =
              (Math.min(220, exposure * Math.log1p(count[k])) << 24) | 0xdd7623;
        for (const i of near) pix[pixel(i)] = ink[kind[i]];
      }
      context.putImageData(image, 0, 0);
      c.drawImage(layer, 0, 0, w, h);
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
    if (!lines && near.length) {
      c.strokeStyle = "rgba(41,116,215,.48)";
      c.lineWidth = 1.1;
      c.beginPath();
      for (const i of near) {
        c.moveTo(X(id), Y(id));
        c.lineTo(X(i), Y(i));
      }
      c.stroke();
      for (const i of near) dot(i, radius + 1);
    }
    if (!dense) {
      for (const i of points) {
        c.globalAlpha =
          id >= 0 || (this.tint >= 0 && kind[i] !== this.tint) ? 0.32 : 1;
        dot(i, radius);
      }
      c.globalAlpha = 1;
    }
    const selected = id >= 0 ? id : this.focus;
    if (selected >= 0 && inside(selected)) {
      const r = Math.max(6, radius) + 2;
      c.strokeStyle = "#2377ee";
      c.lineWidth = 2;
      c.beginPath();
      c.arc(X(selected), Y(selected), r + 3, 0, Math.PI * 2);
      c.stroke();
      dot(selected, r);
    }
    c.font = "500 12px system-ui";
    c.textAlign = "center";
    c.textBaseline = "middle";
    const label = (i: number, name: string) => {
      if (!inside(i) || this.hits.length > Math.max(8, (w * h) / 21000)) return;
      const text =
        (name.length > 19 ? name.slice(0, 18) + "…" : name) +
        (z < 4 ? " · " + degree[i].toLocaleString() : "");
      const ww = c.measureText(text).width / 2 + 7,
        xx = X(i),
        yy = Y(i) - Math.max(21, radius + 16);
      if (
        xx - ww < 3 ||
        xx + ww > w - 3 ||
        yy < 14 ||
        this.hits.some(
          (a) => Math.abs(a.x - xx) < a.w + ww + 6 && Math.abs(a.y - yy) < 34
        )
      )
        return;
      this.hits.push({ x: xx, y: yy, id: i, w: ww });
      c.fillStyle = "rgba(255,255,255,.94)";
      c.strokeStyle = "#d6e5f8";
      c.lineWidth = 1;
      c.beginPath();
      c.roundRect(xx - ww, yy - 11, ww * 2, 22, 6);
      c.fill();
      c.stroke();
      c.fillStyle = "#19375f";
      c.fillText(text, xx, yy);
      dot(i, i === selected ? 7 : Math.max(3.7, radius));
    };
    if (selected >= 0 && g.names) label(selected, g.names[selected]);
    if (id < 0) for (const [i, name] of g.labels) label(i, name);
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
        const text = g.edgeNames[j / 2].slice(0, 14),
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
    if (z > 3 && g.names) {
      for (const i of id >= 0 ? near : points) {
        if (this.hits.length >= (w * h) / 16500) break;
        if (kind[i] === 0 || z > 18) label(i, g.names[i]);
      }
    }
    this.canvas.dataset.drawn = String(near.length);
    this.canvas.dataset.selected = String(id);
    this.canvas.dataset.scale = z.toFixed(2);
    this.canvas.dataset.frame = String(++this.step);
  }
}
