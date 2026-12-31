// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

const { isAbsolute } = require("node:path");

const guideContext = {
  viewport: { width: 1840, height: 1134 },
  deviceScaleFactor: 1.5,
};

/** Capture a real, already prepared Playwright page with temporary focus rings. */
async function capture(page, outputPng, targets) {
  if (!isAbsolute(outputPng) || !/\.png$/i.test(outputPng)) {
    throw new Error("Use an absolute .png output path.");
  }
  if (!Array.isArray(targets) || targets.length < 1 || targets.length > 2) {
    throw new Error("Choose one or two focus targets.");
  }
  for (const target of targets) {
    if (target.page() !== page) throw new Error("Target belongs to another page.");
    await target.waitFor({ state: "visible", timeout: 5000 });
  }
  await page.evaluate(async () => {
    await document.fonts.ready;
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  });
  const boxes = await Promise.all(targets.map((target) => target.boundingBox()));
  const overlay = await page.evaluateHandle((rects) => {
    const layer = document.createElement("div");
    layer.setAttribute("aria-hidden", "true");
    layer.style.cssText =
      "position:fixed;inset:0;pointer-events:none;z-index:2147483647;overflow:hidden";
    for (const rect of rects) {
      if (!rect || rect.width <= 0 || rect.height <= 0 || rect.x < 0 ||
          rect.y < 0 || rect.x + rect.width > innerWidth ||
          rect.y + rect.height > innerHeight) {
        throw new Error("Focus target is clipped. Reposition it or increase the viewport.");
      }
      const left = Math.max(0, rect.x - 7);
      const top = Math.max(0, rect.y - 7);
      const ring = document.createElement("div");
      Object.assign(ring.style, {
        position: "absolute",
        boxSizing: "border-box",
        left: left + "px",
        top: top + "px",
        width: Math.min(innerWidth, rect.x + rect.width + 7) - left + "px",
        height: Math.min(innerHeight, rect.y + rect.height + 7) - top + "px",
        border: "3px solid #eb252c",
        borderRadius: "8px",
        outline: "1px solid rgba(255,255,255,.65)",
      });
      layer.appendChild(ring);
    }
    document.body.appendChild(layer);
    return layer;
  }, boxes);
  try {
    await page.screenshot({
      path: outputPng,
      type: "png",
      fullPage: false,
      animations: "disabled",
      caret: "hide",
      scale: "device",
    });
  } finally {
    await overlay.evaluate((element) => element.remove());
    await overlay.dispose();
  }
}

module.exports = { guideContext, capture };
