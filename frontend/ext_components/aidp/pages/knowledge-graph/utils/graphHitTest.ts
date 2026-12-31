// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { MouseEvent } from "react";

// Wide transparent paths make thin lines clickable. Where they overlap, use
// the closest curve rather than the last edge in SVG paint order.
export function closestGraphMark(event: MouseEvent<SVGSVGElement>) {
  const target = event.target as Element;
  const mark = target.closest<SVGGElement>("[data-graph-name]");
  if (!mark || target.tagName !== "path" || !mark.hasAttribute("data-edge"))
    return mark;
  const { clientX, clientY, currentTarget } = event;
  const hits = document
    .elementsFromPoint(clientX, clientY)
    .filter(
      (el): el is SVGPathElement =>
        el instanceof SVGPathElement &&
        el.ownerSVGElement === currentTarget &&
        el.parentElement?.hasAttribute("data-edge") === true
    );
  if (hits.length < 2) return mark;
  const transform = hits[0].getScreenCTM();
  if (!transform) return mark;
  const point = new DOMPoint(clientX, clientY).matrixTransform(
    transform.inverse()
  );
  let nearest = mark,
    best = Infinity;
  for (const path of hits) {
    const length = path.getTotalLength();
    const steps = Math.max(1, Math.ceil((length * transform.a) / 4));
    let a = path.getPointAtLength(0);
    for (let i = 1; i <= steps; i++) {
      const b = path.getPointAtLength((length * i) / steps);
      const dx = b.x - a.x,
        dy = b.y - a.y;
      const t = Math.max(
        0,
        Math.min(
          1,
          ((point.x - a.x) * dx + (point.y - a.y) * dy) /
            (dx * dx + dy * dy || 1)
        )
      );
      const dist =
        (point.x - a.x - t * dx) ** 2 + (point.y - a.y - t * dy) ** 2;
      if (dist < best) {
        best = dist;
        nearest = path.closest<SVGGElement>("[data-edge]")!;
      }
      a = b;
    }
  }
  return nearest;
}
