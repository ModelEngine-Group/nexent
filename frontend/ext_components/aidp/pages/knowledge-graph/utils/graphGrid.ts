// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

interface Bounds<T> {
  value?: T;
  left: number;
  right: number;
  top: number;
  bottom: number;
}

/** Uniform grid for nearby labels and node footprints. */
export class GraphGrid<T = never> {
  private cells = new Map<number, Map<number, Bounds<T>[]>>();

  overlaps(
    x: number,
    y: number,
    halfWidth: number,
    halfHeight: number,
    matches?: (value: T) => boolean
  ) {
    const left = x - halfWidth,
      right = x + halfWidth,
      top = y - halfHeight,
      bottom = y + halfHeight;
    for (let i = Math.floor(left / 64); i <= Math.floor(right / 64); i++) {
      const column = this.cells.get(i);
      if (!column) continue;
      for (let j = Math.floor(top / 64); j <= Math.floor(bottom / 64); j++) {
        if (
          column
            .get(j)
            ?.some(
              (b) =>
                left < b.right &&
                right > b.left &&
                top < b.bottom &&
                bottom > b.top &&
                (!matches || (b.value !== undefined && matches(b.value)))
            )
        )
          return true;
      }
    }
    return false;
  }

  add(x: number, y: number, halfWidth: number, halfHeight: number, value?: T) {
    const bounds = {
      value,
      left: x - halfWidth,
      right: x + halfWidth,
      top: y - halfHeight,
      bottom: y + halfHeight,
    };
    for (
      let i = Math.floor(bounds.left / 64);
      i <= Math.floor(bounds.right / 64);
      i++
    ) {
      let column = this.cells.get(i);
      if (!column) {
        column = new Map();
        this.cells.set(i, column);
      }
      for (
        let j = Math.floor(bounds.top / 64);
        j <= Math.floor(bounds.bottom / 64);
        j++
      ) {
        const bucket = column.get(j);
        if (bucket) bucket.push(bounds);
        else column.set(j, [bounds]);
      }
    }
  }
}
