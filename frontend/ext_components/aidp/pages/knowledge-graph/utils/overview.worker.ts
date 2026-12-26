// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { adjacency } from "./overview";

self.onmessage = async ({
  data: { bytes, count },
}: MessageEvent<{ bytes: ArrayBuffer; count: number }>) => {
  try {
    const start = performance.now();
    const buffer = await new Response(
      new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip"))
    ).arrayBuffer();
    const length = new DataView(buffer).getUint32(0, true);
    const { version, columns, ...part } = JSON.parse(
      new TextDecoder().decode(new Uint8Array(buffer, 4, length))
    );
    if (version !== 1) throw new Error("Unsupported graph format");
    const transfer = [buffer];
    for (const name in columns) {
      const [type, size, offset] = columns[name];
      const ArrayType =
        type === "<f4"
          ? Float32Array
          : type === "<u4"
            ? Uint32Array
            : Uint8Array;
      part[name] = new ArrayType(buffer, 4 + length + offset, size);
    }
    const decoded = performance.now();
    if (part.ends) {
      const index = adjacency(part.ends, count);
      Object.assign(part, index);
      transfer.push(index.incident.buffer, index.offsets.buffer);
    }
    self.postMessage(
      { part, decodeMs: decoded - start, indexMs: performance.now() - decoded },
      { transfer }
    );
  } catch (error) {
    self.postMessage({ error: String(error) });
  }
};
