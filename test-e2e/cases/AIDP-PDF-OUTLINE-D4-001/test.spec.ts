// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { Locator } from "playwright/test";
import { journey } from "../../infra/automation/d4/runner/journey";
import { loginCurrent } from "../../infra/automation/d4/runner/sessions";

journey("AIDP-PDF-OUTLINE-D4-001", async ({ page, contract, expect }) => {
  const root = "/api/aidp-mgmt/knowledge-bases";
  const pdf = page.locator(".react-pdf__Document");
  const preview = pdf.locator("..");
  const pageInput = page.getByRole("spinbutton").first();
  const chunks = page.getByRole("tab", { name: "语义切片" });
  const outline = page.getByRole("complementary", { name: "文档目录" });
  const active = page.locator('[data-chunk-id][aria-current="true"]');
  const cards = page.locator("[data-chunk-id]");
  const selected = outline.locator('[aria-selected="true"]');
  const lookups: number[] = [];
  let kb: string;
  let checkedPosition = "";
  let noPagesStart = 0;

  page.on("request", (request) => {
    if (request.url().endsWith("/chunks/locate")) {
      lookups.push(request.postDataJSON().page_id);
    }
  });
  const open = async (kind: number) => {
    const file = "00000000-0000-0000-0000-00000000000" + kind;
    await page.goto(
      `/zh/knowledges/detail/file?kb=${kb}&file=${file}&type=pdf&name=handbook-${kind}.pdf`,
      { waitUntil: "domcontentloaded" },
    );
    await expect(page.getByRole("tab", { name: "摘要" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    await expect(pdf.locator('[data-page-number="1"] canvas')).toBeVisible();
    await expect(outline).toHaveCount(0);
  };
  const wheel = async (pane: Locator, delta: number) => {
    await pane.hover();
    await page.mouse.wheel(0, delta);
  };
  const check = async (number: number, id: number, title?: string) => {
    await expect(pageInput).toHaveValue(String(number));
    await expect(
      pdf.locator(`[data-page-number="${number}"] canvas`),
    ).toBeInViewport({ ratio: 0.45 });
    await expect(active).toHaveAttribute("data-chunk-id", String(id));
    await expect(active).toBeInViewport();
    if (title) {
      await expect(selected).toHaveText(title);
      await expect(selected).toBeInViewport({ ratio: 0.99 });
    }
    await expect(page.locator("[data-chunk-id] input:checked")).toHaveCount(0);
    checkedPosition = [number, id, title].join("/");
  };
  const pick = (title: string) =>
    outline.getByText(title, { exact: true }).click();

  await contract.precondition(
    contract.expectedIds("preconditions")[0],
    async () => {
      await page.setViewportSize({ width: 1580, height: 960 });
      await loginCurrent(page, "tenant_a_admin");
      return "Logged into the isolated tenant.";
    },
  );
  await contract.precondition(
    contract.expectedIds("preconditions")[1],
    async () => {
      const response = await page.request.post(root, {
        data: {
          name: "Reader_" + Date.now(),
          description: "PDF navigation sample",
          embedding_model: "bge-m3",
          summary_enable: true,
          summary_model: "sample-summary",
        },
      });
      expect(response.ok()).toBeTruthy();
      kb = (await response.json()).kds_id;
      contract.deferCleanup(async () => {
        expect(
          (await page.request.delete(root + "/" + encodeURIComponent(kb))).ok(),
        ).toBeTruthy();
      });
      await open(1);
      return "Run-owned mock knowledge base with three PDFs.";
    },
  );
  await contract.step(contract.expectedIds("steps")[0], async () => {
    const height = await preview.evaluate((el) => (el.scrollHeight - 48) / 12);
    await wheel(preview, Math.round(height * 5.1));
    await expect(pageInput).toHaveValue("6");
    expect(lookups).toEqual([]);
    await chunks.click();
    await check(6, 1060, "Headings");
    await expect(cards.first()).toHaveAttribute("data-chunk-id", "1060");
    await expect(
      page
        .getByRole("tabpanel", { name: "语义切片" })
        .getByRole("complementary", { name: "文档目录" }),
    ).toBeVisible();
    // The inactive chapter also starts open, with its nested sections folded.
    await expect(outline.getByText("Retrieval", { exact: true })).toBeVisible();
    await expect(outline.getByText("Review", { exact: true })).toHaveCount(0);
    await page.screenshot({
      path: contract.caseDir + "/summary-to-chunks.png",
    });
    return "PDF page 6, chunk page 2, automatic ancestor expansion.";
  });
  const firstLookup = lookups[0];
  await contract.step(contract.expectedIds("steps")[1], async () => {
    const before = lookups.length;
    await pick("Subheadings");
    await check(6, 1066, "Subheadings");
    await pick("Source files");
    await check(4, 1036, "Source files");
    await expect(cards.first()).toHaveAttribute("data-chunk-id", "1000");
    await pick("Publishing");
    await check(7, 1072, "Tables");
    await pick("Headings");
    await check(6, 1060, "Headings");
    expect(lookups).toHaveLength(before);
    // Make the tree taller than its own viewport and constrain the title width.
    await page.setViewportSize({ width: 1120, height: 540 });
    const label = outline.getByText("Document layout", { exact: true });
    await expect
      .poll(() => label.evaluate((el) => el.scrollWidth > el.clientWidth))
      .toBe(true);
    await label.hover();
    await expect(page.getByRole("tooltip")).toHaveText("Document layout");
    await wheel(cards.first().locator(".."), 30000);
    await check(10, 1117, "Search");
    await expect(cards.last()).toHaveAttribute("data-chunk-id", "1117");
    await wheel(preview, -30000);
    await check(1, 1000, "Overview");
    await wheel(preview, 30000);
    await check(12, 1132, "Version history");
    await page.screenshot({ path: contract.caseDir + "/outline-bottom.png" });
    await page.setViewportSize({ width: 1580, height: 960 });
    await page.locator(".ant-pagination-prev button").click();
    await check(6, 1060, "Headings");
    return "Same-page siblings, both directions, last PDF page and manual paging verified.";
  });
  const afterManualPage = checkedPosition;
  await contract.step(contract.expectedIds("steps")[2], async () => {
    await open(2);
    await chunks.click();
    await check(1, 2000);
    await wheel(preview, 30000);
    await check(12, 2132);
    await expect(outline).toHaveCount(0);
    await open(3);
    noPagesStart = lookups.length;
    const structure = page.waitForResponse(
      (res) => res.url().endsWith("/structure") && res.ok(),
    );
    await chunks.click();
    await structure;
    await expect(cards.first()).toHaveAttribute("data-chunk-id", "3000");
    await wheel(preview, 30000);
    await expect(pageInput).toHaveValue("12");
    await wheel(cards.first().locator(".."), 30000);
    await expect(cards.last()).toBeInViewport();
    await expect(cards.last()).toHaveAttribute("data-chunk-id", "3057");
    return "Empty tree retains bidirectional reading. Missing pages retain manual browsing.";
  });
  await contract.assertion(contract.expectedIds("assertions")[0], async () => {
    expect(firstLookup).toBe(6);
    return "The first Locate request used the summary reading position.";
  });
  await contract.assertion(contract.expectedIds("assertions")[1], async () => {
    expect(afterManualPage).toBe("6/1060/Headings");
    return "Manual pagination returned from the last PDF page to the matching subtitle.";
  });
  await contract.assertion(contract.expectedIds("assertions")[2], async () => {
    await expect(pageInput).toHaveValue("12");
    await expect(active).toHaveCount(0);
    await expect(outline).toHaveCount(0);
    expect(lookups).toHaveLength(noPagesStart);
    return "No Locate, highlighting or automatic page changes on a PDF without page metadata.";
  });
});
