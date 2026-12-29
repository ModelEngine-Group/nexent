// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { GRAPH_PALETTE } from "./graphColors";

// Clip before rasterizing. A line to a distant neighbor can be millions of
// screen pixels long, and both endpoints may be outside the viewport.
function clip(
  x: number,
  y: number,
  dx: number,
  dy: number,
  w: number,
  h: number,
  draw: (ax: number, ay: number, bx: number, by: number) => void
) {
  let a = 0,
    b = 1;
  if (dx === 0) {
    if (x < 0 || x > w) return;
  } else {
    const l = -x / dx,
      r = (w - x) / dx;
    a = Math.max(a, Math.min(l, r));
    b = Math.min(b, Math.max(l, r));
  }
  if (dy === 0) {
    if (y < 0 || y > h) return;
  } else {
    const t = -y / dy,
      d = (h - y) / dy;
    a = Math.max(a, Math.min(t, d));
    b = Math.min(b, Math.max(t, d));
  }
  if (a < b) draw(x + a * dx, y + a * dy, x + b * dx, y + b * dy);
}

export class MapLinks {
  private layer = document.createElement("canvas");
  private counts = new Uint32Array();
  private image?: ImageData;
  private cache?: {
    id: number;
    scale: number;
    x: number;
    y: number;
    w: number;
    h: number;
    drawn: number;
  };
  draw(
    c: CanvasRenderingContext2D,
    w: number,
    h: number,
    id: number,
    neighbors: number[],
    X: (i: number) => number,
    Y: (i: number) => number,
    moving: boolean,
    scale: number,
    kind: Uint8Array,
    palette: number[]
  ) {
    if (!neighbors.length) return 0;
    const x = X(id),
      y = Y(id);
    let drawn = 0;
    if (neighbors.length <= 900) {
      c.save();
      c.beginPath();
      c.strokeStyle = GRAPH_PALETTE[0];
      c.lineWidth = neighbors.length > 150 ? 1.25 : 1.85;
      c.globalAlpha = neighbors.length > 150 ? 0.7 : 0.9;
      const line = (ax: number, ay: number, bx: number, by: number) => {
        c.moveTo(ax, ay);
        c.lineTo(bx, by);
        drawn++;
      };
      for (const other of neighbors)
        clip(x, y, X(other) - x, Y(other) - y, w, h, line);
      c.stroke();
      c.restore();
      return drawn;
    }
    // Batch coincident strokes by pixel coverage. Retain every relationship
    // without drawing the same ray repeatedly for off-screen endpoints.
    const prev = this.cache;
    if (moving && prev?.id === id) {
      const k = scale / prev.scale,
        l = x - prev.x * k,
        t = y - prev.y * k;
      if (
        k <= 1.75 &&
        l <= 0 &&
        t <= 0 &&
        l + prev.w * k >= w &&
        t + prev.h * k >= h
      ) {
        c.drawImage(this.layer, l, t, prev.w * k, prev.h * k);
        return prev.drawn;
      }
    }
    // A padded tile allows small pans or zooms to reuse every clipped ray.
    // At rest render the exact viewport at native resolution.
    const step = moving ? 0.3 : 1;
    const padX = moving ? Math.floor(w * 0.24) : 0,
      padY = moving ? Math.floor(h * 0.24) : 0;
    const W = Math.ceil((w + 2 * padX) * step),
      H = Math.ceil((h + 2 * padY) * step);
    const px = (x + padX) * step,
      py = (y + padY) * step;
    const layer = this.layer,
      context = layer.getContext("2d")!;
    if (!this.image || layer.width !== W || layer.height !== H) {
      layer.width = W;
      layer.height = H;
      this.image = context.createImageData(W, H);
      this.counts = new Uint32Array(W * H);
    }
    const counts = this.counts;
    counts.fill(0);
    const originInside = px >= 0 && py >= 0 && px <= W - 1 && py <= H - 1;
    const rays = originInside ? new Uint32Array((W + H) * 2) : undefined;
    const trace = (
      ax: number,
      ay: number,
      bx: number,
      by: number,
      weight = 1
    ) => {
      const dx = bx - ax,
        dy = by - ay,
        n = Math.max(1, Math.ceil(Math.max(Math.abs(dx), Math.abs(dy))));
      const sx = dx / n,
        sy = dy / n;
      for (let k = 0; k <= n; k++)
        counts[((ay + k * sy) | 0) * W + ((ax + k * sx) | 0)] += weight;
    };
    const line = (ax: number, ay: number, bx: number, by: number) => {
      drawn++;
      if (rays) {
        if (bx < 0.5) {
          rays[by | 0]++;
          return;
        }
        if (bx >= W - 1.5) {
          rays[H + (by | 0)]++;
          return;
        }
        if (by < 0.5) {
          rays[H * 2 + (bx | 0)]++;
          return;
        }
        if (by >= H - 1.5) {
          rays[H * 2 + W + (bx | 0)]++;
          return;
        }
      }
      trace(ax, ay, bx, by);
    };
    for (const other of neighbors)
      clip(
        px,
        py,
        (X(other) - x) * step,
        (Y(other) - y) * step,
        W - 1,
        H - 1,
        line
      );
    if (rays)
      for (let j = 0; j < rays.length; j++)
        if (rays[j]) {
          const horizontal = j >= 2 * H;
          trace(
            px,
            py,
            horizontal ? (j - 2 * H) % W : j < H ? 0 : W - 1,
            horizontal ? (j < 2 * H + W ? 0 : H - 1) : j % H,
            rays[j]
          );
        }
    const data = this.image.data;
    const color = parseInt(GRAPH_PALETTE[0].slice(1), 16);
    for (let j = 0; j < counts.length; j++) {
      const i = j * 4;
      if (!counts[j]) {
        data[i + 3] = 0;
        continue;
      }
      data[i] = color >> 16;
      data[i + 1] = (color >> 8) & 255;
      data[i + 2] = color & 255;
      data[i + 3] = Math.min(
        drawn > 8000 ? 138 : 210,
        (drawn > 8000 ? 45 : 100) + Math.log(counts[j]) * 22
      );
    }
    // Keep the endpoint colors above the fan of links, including at atlas scale.
    const pixels = new Uint32Array(data.buffer);
    for (const other of neighbors) {
      const u = Math.floor((X(other) + padX) * step),
        v = Math.floor((Y(other) + padY) * step);
      if (u >= 0 && u < W && v >= 0 && v < H)
        pixels[v * W + u] = palette[kind[other]] | 0xef000000;
    }
    context.putImageData(this.image, 0, 0);
    this.cache = {
      id,
      scale,
      x: x + padX,
      y: y + padY,
      w: W / step,
      h: H / step,
      drawn,
    };
    c.drawImage(layer, -padX, -padY, W / step, H / step);
    return drawn;
  }
}
