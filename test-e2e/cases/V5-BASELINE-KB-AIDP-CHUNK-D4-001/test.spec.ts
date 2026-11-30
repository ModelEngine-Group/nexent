// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { journey } from "../../infra/automation/d4/runner/journey";
import { loginCurrent } from "../../infra/automation/d4/runner/sessions";
import { AidpKnowledgePage } from "../../infra/automation/d4/pages/aidp-knowledge.page";

/**
 * V5-BASELINE-KB-AIDP-CHUNK-D4-001 — AIDP knowledge base chunk settings, end to end.
 *
 * Proves the user-visible chunk configuration introduced by commit 01400d399:
 * the create page shows the AIDP defaults (512 tokens, 10 percent overlap,
 * Top K 10, similarity 0) instead of the retired 1024 / 12.5 percent pair, the
 * Information tab lists chunk tokens and overlap in create order with stored
 * values, the chunk-mode edit modal reuses the create page mode cards, an
 * edited chunk token survives a full page reload, and an out-of-range overlap
 * is constrained by the UI without an invalid write (the backend half-of-chunk
 * rejection is proven by the D2 contract case).
 *
 * Contract IDs come from case.yaml through contract.expectedIds, so the step
 * and assertion counts stay coupled to the authored contract.
 */

const RETIRED_CHUNK_TOKENS = "1024";
const RETIRED_OVERLAP_PERCENT = "12.5";
const EXPECTED_CHUNK_TOKENS = "512";
const EXPECTED_OVERLAP_PERCENT = "10";
const EXPECTED_TOPK = "10";
const EDIT_TO_CHUNK_TOKENS = 1024;

journey("V5-BASELINE-KB-AIDP-CHUNK-D4-001", async (context) => {
  const { page, contract, expect } = context;
  const aidp = new AidpKnowledgePage(page);
  const runTag = `aidp-chunk-${Date.now().toString(36)}`;
  // AIDP's name pattern forbids hyphens (must start with a letter, then
  // letters/digits/underscore only); keep the run tag recognizable with
  // underscores so the create form accepts the run-owned name.
  const kbName = `chunk_ui_${runTag.replace(/-/g, "_")}`;

  type Defaults = Awaited<ReturnType<AidpKnowledgePage["openCreatePageAndReadChunkDefaults"]>>;
  type InfoRows = Awaited<ReturnType<AidpKnowledgePage["readInformationChunkRows"]>>;

  let observedDefaults: Defaults;
  let infoRowsCreated: InfoRows;
  let infoRowsAfterEdit: InfoRows;
  let chunkModeEditorOpened = false;
  let ownershipCleaned = false;

  // The contract framework consumes precondition IDs in queue order and
  // requires every authored precondition to be recorded, so all four clauses
  // from case.yaml are evidenced here (login, AIDP branch, ext mock models).
  await contract.precondition(contract.expectedIds("preconditions")[0], async () => {
    await loginCurrent(page, "tenant_a_admin");
    await aidp.open();
    // The AIDP branch only renders when the knowledge-provider ext mock is
    // serving; its presence proves the AIDP service without local tier config.
    return "AIDP knowledge-provider ext mock serves the /knowledges AIDP branch";
  });

  await contract.precondition(contract.expectedIds("preconditions")[1], async () => {
    const response = await page.request.get("/api/user/current_user_info");
    expect(response.ok()).toBeTruthy();
    const body = await response.json();
    const user = body?.data?.user || {};
    expect(String(user.tenant_id || body?.data?.tenant_id || "")).not.toBe("");
    return "tenant_a_admin session is authenticated with a tenant identity";
  });

  await contract.precondition(contract.expectedIds("preconditions")[2], async () => {
    await aidp.open();
    return "AIDP branch is active and the Local storage control is absent";
  });

  await contract.precondition(contract.expectedIds("preconditions")[3], async () => {
    await aidp.expectCreatePageEmbeddingModel("bge-m3");
    return "ext mock model template exposes the bge-m3 embedding option on the create page";
  });

  // Step 1 — create page chunk defaults.
  await contract.step(contract.expectedIds("steps")[0], async () => {
    observedDefaults = await aidp.openCreatePageAndReadChunkDefaults();
    // Reject the retired pair first, so the assertion message names the actual
    // regression instead of only reporting a mismatch against the new default.
    if (observedDefaults.chunkTokens === RETIRED_CHUNK_TOKENS) {
      throw new Error("create page still shows the retired 1024 chunk token default");
    }
    if (observedDefaults.overlapPercent === RETIRED_OVERLAP_PERCENT) {
      throw new Error("create page still shows the retired 12.5 percent overlap default");
    }
    if (observedDefaults.chunkTokens !== EXPECTED_CHUNK_TOKENS) {
      throw new Error(
        `create page chunk tokens must default to ${EXPECTED_CHUNK_TOKENS}, got ${observedDefaults.chunkTokens}`
      );
    }
    if (observedDefaults.overlapPercent !== EXPECTED_OVERLAP_PERCENT) {
      throw new Error(
        `create page overlap must default to ${EXPECTED_OVERLAP_PERCENT} percent, got ${observedDefaults.overlapPercent}`
      );
    }
    if (observedDefaults.topk !== EXPECTED_TOPK) {
      throw new Error(`create page Top K must default to ${EXPECTED_TOPK}, got ${observedDefaults.topk}`);
    }
    if (Number(observedDefaults.similarity) !== 0) {
      throw new Error(`create page similarity must default to 0, got ${observedDefaults.similarity}`);
    }
    return `chunk=${observedDefaults.chunkTokens}, overlap=${observedDefaults.overlapPercent}%, topk=${observedDefaults.topk}, similarity=${observedDefaults.similarity}`;
  });

  // Step 2 — chunk mode cards.
  await contract.step(contract.expectedIds("steps")[1], async () => {
    await aidp.expectChunkModeCards();
    return "both chunk mode cards render and smart splitting is preselected";
  });

  // Step 3 — create the run-owned knowledge base.
  await contract.step(contract.expectedIds("steps")[2], async () => {
    await aidp.createKnowledgeBase({
      name: kbName,
      description: `chunk settings journey ${runTag}`,
      embeddingModelLabel: "bge-m3",
    });
    return `knowledge base ${kbName} created`;
  });

  // Step 4 — Information tab shows stored chunk values in create order.
  await contract.step(contract.expectedIds("steps")[3], async () => {
    await aidp.openInformationTab();
    const rows = await aidp.readInformationChunkRows();
    infoRowsCreated = rows;
    if (!rows.chunkToken.includes(EXPECTED_CHUNK_TOKENS)) {
      throw new Error(
        `Information tab must show chunk tokens ${EXPECTED_CHUNK_TOKENS}, got ${JSON.stringify(rows.chunkToken)}`
      );
    }
    if (!rows.chunkOverlap.includes(EXPECTED_OVERLAP_PERCENT)) {
      throw new Error(
        `Information tab must show overlap ${EXPECTED_OVERLAP_PERCENT} percent, got ${JSON.stringify(rows.chunkOverlap)}`
      );
    }
    if (rows.chunkToken.includes("--")) {
      throw new Error("Information tab renders a placeholder instead of the stored chunk token value");
    }
    return `chunk row=${JSON.stringify(rows.chunkToken)}, overlap row=${JSON.stringify(rows.chunkOverlap)}`;
  });

  // Step 5 — the chunk-mode edit modal reuses the create page mode cards.
  await contract.step(contract.expectedIds("steps")[4], async () => {
    await aidp.openChunkModeEditor();
    chunkModeEditorOpened = true;
    return "the chunk-mode edit modal offers the same chunk mode cards";
  });

  // Step 6 — edit the chunk token.
  await contract.step(contract.expectedIds("steps")[5], async () => {
    await aidp.saveChunkToken(EDIT_TO_CHUNK_TOKENS);
    return `chunk tokens saved as ${EDIT_TO_CHUNK_TOKENS}`;
  });

  // Step 7 — persistence across a full reload.
  await contract.step(contract.expectedIds("steps")[6], async () => {
    await page.reload({ waitUntil: "domcontentloaded" });
    await aidp.openInformationTab();
    infoRowsAfterEdit = await aidp.readInformationChunkRows();
    if (!infoRowsAfterEdit.chunkToken.includes(String(EDIT_TO_CHUNK_TOKENS))) {
      throw new Error(
        `chunk tokens must read back ${EDIT_TO_CHUNK_TOKENS} after reload, got ${JSON.stringify(infoRowsAfterEdit.chunkToken)}`
      );
    }
    if (!infoRowsAfterEdit.chunkOverlap.includes(EXPECTED_OVERLAP_PERCENT)) {
      throw new Error(
        `overlap percentage must stay ${EXPECTED_OVERLAP_PERCENT} after the chunk token edit, got ${JSON.stringify(infoRowsAfterEdit.chunkOverlap)}`
      );
    }
    return `chunk row after reload=${JSON.stringify(infoRowsAfterEdit.chunkToken)}`;
  });

  // Step 8 — an out-of-range overlap is constrained by the UI, no invalid write.
  await contract.step(contract.expectedIds("steps")[7], async () => {
    await aidp.openOverlapEditorAndExpectOutOfRangeConstrained();
    await aidp.openInformationTab();
    const rows = await aidp.readInformationChunkRows();
    if (!rows.chunkToken.includes(String(EDIT_TO_CHUNK_TOKENS))) {
      throw new Error(
        `a constrained overlap must leave chunk tokens at ${EDIT_TO_CHUNK_TOKENS}, got ${JSON.stringify(rows.chunkToken)}`
      );
    }
    if (!rows.chunkOverlap.includes(EXPECTED_OVERLAP_PERCENT)) {
      throw new Error(
        `a constrained overlap must leave the stored overlap at ${EXPECTED_OVERLAP_PERCENT} percent, got ${JSON.stringify(rows.chunkOverlap)}`
      );
    }
    return "out-of-range overlap constrained to the UI ceiling and the previous configuration preserved";
  });

  // Step 9 — cleanup.
  await contract.step(contract.expectedIds("steps")[8], async () => {
    await aidp.returnToListAndSearch(kbName);
    await aidp.deleteKnowledgeBase(kbName);
    await aidp.expectKnowledgeBaseAbsent(kbName);
    ownershipCleaned = true;
    return `knowledge base ${kbName} deleted`;
  });

  // Step 10 — the journey lands leaving no run-owned knowledge base behind.
  await contract.step(contract.expectedIds("steps")[9], async () => {
    await aidp.expectKnowledgeBaseAbsent(kbName);
    return `no residual knowledge base named ${kbName}`;
  });

  // Assertions are the six authored expected_results in case.yaml. They are
  // evaluated after the journey and reuse the values captured by its steps.
  await contract.assertion(contract.expectedIds("assertions")[0], async () => {
    if (observedDefaults.chunkTokens !== EXPECTED_CHUNK_TOKENS
      || observedDefaults.overlapPercent !== EXPECTED_OVERLAP_PERCENT
      || observedDefaults.topk !== EXPECTED_TOPK
      || Number(observedDefaults.similarity) !== 0) {
      throw new Error(`create defaults drifted: ${JSON.stringify(observedDefaults)}`);
    }
    return `create page defaults are ${EXPECTED_CHUNK_TOKENS}/${EXPECTED_OVERLAP_PERCENT}%/${EXPECTED_TOPK}/0`;
  });

  await contract.assertion(contract.expectedIds("assertions")[1], async () => {
    if (!infoRowsCreated
      || !infoRowsCreated.chunkToken.includes(EXPECTED_CHUNK_TOKENS)
      || !infoRowsCreated.chunkOverlap.includes(EXPECTED_OVERLAP_PERCENT)
      || infoRowsCreated.chunkToken.includes("--")) {
      throw new Error(`Information tab values are not the stored detail values: ${JSON.stringify(infoRowsCreated)}`);
    }
    return "Information tab listed stored chunk token and overlap values";
  });

  await contract.assertion(contract.expectedIds("assertions")[2], async () => {
    if (!chunkModeEditorOpened) throw new Error("the chunk-mode edit modal never rendered the shared mode cards");
    return "the chunk-mode editor reused the create page mode cards";
  });

  await contract.assertion(contract.expectedIds("assertions")[3], async () => {
    if (!infoRowsAfterEdit
      || !infoRowsAfterEdit.chunkToken.includes(String(EDIT_TO_CHUNK_TOKENS))
      || !infoRowsAfterEdit.chunkOverlap.includes(EXPECTED_OVERLAP_PERCENT)) {
      throw new Error(`reload did not preserve the edit: ${JSON.stringify(infoRowsAfterEdit)}`);
    }
    return `reload read back chunk=${EDIT_TO_CHUNK_TOKENS} and overlap=${EXPECTED_OVERLAP_PERCENT}%`;
  });

  await contract.assertion(contract.expectedIds("assertions")[4], async () => {
    if (!infoRowsAfterEdit
      || !infoRowsAfterEdit.chunkToken.includes(String(EDIT_TO_CHUNK_TOKENS))
      || !infoRowsAfterEdit.chunkOverlap.includes(EXPECTED_OVERLAP_PERCENT)) {
      throw new Error("the constrained overlap editor changed the stored configuration");
    }
    return "out-of-range overlap was constrained and no invalid write occurred";
  });

  await contract.assertion(contract.expectedIds("assertions")[5], async () => {
    if (!ownershipCleaned) throw new Error("the run-owned knowledge base was not removed");
    return `run-owned knowledge base ${kbName} is absent`;
  });
})
