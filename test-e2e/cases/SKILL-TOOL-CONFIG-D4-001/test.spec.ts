// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { journey } from "../../infra/automation/d4/runner/journey";
import { baseUrl, installEditor, label } from "../../infra/automation/d4/fixtures/agent-editor-workflows";

const skillName = "search-web-tavily";
const toolName = "tavily_search";
const skillId = 71;
const toolId = 72;

journey("SKILL-TOOL-CONFIG-D4-001", async ({ page, contract, expect }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  const editor = await installEditor(page);
  let permission = "EDIT";
  let rejectTool = false;
  let rejectSelection = false;
  let selected = true;
  let manualTool = true;
  let hasCredential = true;
  let saved = { max_results: 5, image_filter: true };
  const tests: Record<string, unknown>[] = [];
  const updates: { entry: string; fields: Record<string, unknown> }[] = [];
  const selectionAttempts: Record<string, unknown>[] = [];
  const toolSelections: { ids: number[]; fields: Record<string, unknown> }[] = [];
  const configuredFields = () => hasCredential ? ["tavily_api_key"] : [];
  const schemas = () => [
    { name: "tavily_api_key", type: "string", required: true, sensitive: true, configured: hasCredential },
    { name: "max_results", type: "number", required: false, value: saved.max_results },
    { name: "image_filter", type: "boolean", required: false, value: saved.image_filter },
  ];
  const skill = () => ({
    skill_id: skillId, name: skillName, source: "official", permission,
    description: "Tavily fixture Skill", config_schemas: schemas(), config_values: saved,
    config_source: "tool", configured_fields: configuredFields(), tool_id: toolId, enabled: selected,
  });
  const tool = () => ({
    tool_id: toolId, name: toolName, source: "local", params: schemas().map((field) => ({
      name: field.name, type: field.name === "max_results" ? "integer" : field.type,
      optional: !field.required, default: field.value, description: field.name,
    })),
    config_source: "tool", is_available: true, description: "Tavily fixture Tool", inputs: { query: { type: "string", description: "Search query", required: true } },
    configured_fields: configuredFields(), is_skill_dependency_only: selected && !manualTool,
  });

  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const { pathname, searchParams } = new URL(request.url());
    const endpoint = pathname.replace(/^.*\/api/, "");
    const json = (body: unknown, status = 200) => route.fulfill({
      status, contentType: "application/json", body: JSON.stringify(body),
    });
    if (endpoint === "/agent/search_info") {
      return json({ ...editor.draft, permission, skills: selected ? [skill()] : [],
        tools: selected || manualTool ? [tool()] : [] });
    }
    if (endpoint === "/skills") return json([skill()]);
    if (endpoint === "/skills/instance/list") return json(selected ? [skill()] : []);
    if (endpoint === "/tool/list") return json([tool()]);
    if (endpoint === "/skills/instance") {
      expect(searchParams.get("agent_id")).toBe("42");
      expect(searchParams.get("skill_id")).toBe(String(skillId));
      return json(skill());
    }
    if (endpoint === "/tool/search") {
      expect(request.postDataJSON()).toMatchObject({ tool_id: toolId, agent_id: 42 });
      return json({ config_source: "tool", configured_fields: configuredFields(), params: saved, enabled: selected || manualTool });
    }
    if (endpoint === "/tool/validate") {
      const body = request.postDataJSON();
      tests.push(body);
      return json({ result: `temporary limit ${body.params?.max_results}` });
    }
    if (endpoint === "/agent/update") {
      const body = request.postDataJSON();
      if ("enabled_tool_ids" in body) {
        const fields = body.shared_tool_params?.[toolId] ?? {};
        const { tavily_api_key: credential, ...values } = fields;
        hasCredential ||= Boolean(credential);
        saved = { ...saved, ...values };
        manualTool = body.enabled_tool_ids.includes(toolId);
        toolSelections.push({ ids: body.enabled_tool_ids, fields: { ...(credential ? { credentialSupplied: true } : {}), ...values } });
        return json({ agent_id: 42 });
      }
      expect(body).toEqual({ agent_id: 42, enabled_skill_ids: [skillId], skill_instances: [
        { skill_id: skillId, enabled: true, config_values: expect.any(Object) },
      ] });
      const { tavily_api_key: credential, ...fields } = body.skill_instances[0].config_values;
      selectionAttempts.push({ ...(credential ? { credentialSupplied: true } : {}), ...fields });
      if (rejectSelection) {
        rejectSelection = false;
        return json({ detail: "Controlled selection rejection" }, 409);
      }
      hasCredential ||= Boolean(credential);
      saved = { ...saved, ...fields };
      selected = true;
      return json({ agent_id: 42 });
    }
    if (endpoint === "/skills/instance/update" || endpoint === "/tool/update") {
      const body = request.postDataJSON();
      const entry = endpoint === "/tool/update" ? "tool" : "skill";
      const fields = entry === "tool" ? body.params : body.config_values;
      expect(body).toMatchObject({ agent_id: 42, enabled: true, [`${entry}_id`]: entry === "tool" ? toolId : skillId });
      updates.push({ entry, fields });
      if (entry === "tool" && rejectTool) {
        rejectTool = false;
        return json({ detail: "Controlled Tool save rejection" }, 409);
      }
      saved = { ...saved, ...fields };
      return entry === "tool" ? json({
        tool_instance: { tool_id: toolId, agent_id: 42, enabled: true, params: saved },
        config_source: "tool", configured_fields: configuredFields(),
      }) : json({ instance: skill() });
    }
    return route.fallback();
  });
  contract.deferCleanup(async () => { await page.close(); });

  const skillButton = page.getByTestId(`agent-selected-skill-${skillId}`).getByRole("button", {
    name: `${label("skillPool.configure")} ${skillName}`,
  });
  const toolButton = page.getByTestId(`agent-selected-tool-${toolId}`).getByRole("button", {
    name: `${label("toolPool.configure")} ${toolName}`,
  });
  const dialog = page.getByRole("dialog");
  const limit = dialog.getByRole("spinbutton");
  const images = dialog.getByRole("switch");
  const save = () => dialog.getByRole("button", {
    name: new RegExp(`^(${label("common.save")}|${label("workbench.controls.saveConfig")})$`),
  }).click();
  const close = () => dialog.getByRole("button", { name: label("common.cancel"), exact: true }).click();
  const openSkill = async () => {
    await skillButton.click();
    await expect(dialog.getByText(skillName, { exact: true })).toBeVisible();
  };
  const openTool = async () => {
    await toolButton.click();
    await expect(limit).toBeVisible();
  };
  const assertMasked = () => expect(dialog.locator('input[type="password"]')).toHaveValue("");
  const drawer = page.getByRole("dialog", { name: label("resourcePicker.addSkill") });
  const drawerConfig = page.locator('[data-config-variant="skill"]');
  const openDrawer = () => page.getByTestId("agent-skill-add-entry").click();
  const confirmSelection = () => drawer.getByRole("button", { name: label("resourcePicker.confirm"), exact: true }).click();
  const saveDrawerConfig = () => drawerConfig.getByRole("button", { name: label("common.save"), exact: true }).click();
  const toolDrawer = page.getByRole("dialog", { name: label("resourcePicker.addTool") });
  const toolDrawerConfig = page.locator('[data-config-variant="tool"]');
  const openToolDrawer = async () => {
    await page.getByTestId("agent-tool-add-entry").click();
    await toolDrawer.getByRole("option", { name: toolName, exact: true }).press("Enter");
    await expect(toolDrawerConfig.getByRole("spinbutton")).toBeVisible();
  };
  const saveToolSelection = async () => {
    await toolDrawerConfig.getByRole("button", { name: label("workbench.controls.saveConfig"), exact: true }).click();
    await toolDrawer.getByRole("button", { name: label("resourcePicker.confirm"), exact: true }).click();
    await expect(toolDrawer).toHaveCount(0);
    await expect(toolButton).toBeEnabled();
  };
  const steps = contract.expectedIds("steps");
  const assertions = contract.expectedIds("assertions");

  await contract.precondition(contract.expectedIds("preconditions")[0], async () => {
    await page.goto(`${baseUrl}/zh/agents/42`);
    await expect(page.getByTestId("agent-config-header")).toBeVisible();
    await expect(skillButton).toBeEnabled();
    await expect(toolButton).toBeEnabled();
  });
  await contract.step(steps[0], async () => {
    await openSkill();
    await assertMasked();
    await limit.fill("0");
    await save();
    await expect(dialog).toHaveCount(0);
    expect(updates.at(-1)).toEqual({ entry: "skill", fields: { max_results: 0 } });
    await openTool();
    await assertMasked();
    await expect(limit).toHaveValue("0");
  });
  await contract.step(steps[1], async () => {
    saved = { ...saved, max_results: 6 };
    await images.click();
    await save();
    await expect(dialog).toHaveCount(0);
    expect(updates.at(-1)).toEqual({ entry: "tool", fields: { image_filter: false } });
    await openSkill();
    await expect(limit).toHaveValue("6");
    await expect(images).toHaveAttribute("aria-checked", "false");
  });
  await contract.step(steps[2], async () => {
    await limit.fill("8");
    await save();
    await expect(dialog).toHaveCount(0);
    await openTool();
    await expect(limit).toHaveValue("8");
    rejectTool = true;
    await limit.fill("11");
    await save();
    await expect(page.getByText("Controlled Tool save rejection", { exact: true })).toBeVisible();
    await expect(limit).toHaveValue("11");
    expect(saved).toEqual({ max_results: 8, image_filter: false });
    await save();
    await expect(dialog).toHaveCount(0);
    await page.reload();
    await openSkill();
    await expect(limit).toHaveValue("11");
    await expect(images).toHaveAttribute("aria-checked", "false");
    await close();
    await openTool();
    await expect(limit).toHaveValue("11");
    await close();
  });
  await contract.step(steps[3], async () => {
    selected = false;
    manualTool = false;
    hasCredential = false;
    saved = { max_results: 5, image_filter: true };
    await page.reload();
    await openDrawer();
    await drawer.getByRole("option", { name: skillName, exact: true }).click();
    await drawerConfig.locator('input[type="password"]').fill("fixture-local-only");
    await drawerConfig.getByRole("spinbutton").fill("2");
    await saveDrawerConfig();
    await expect(drawerConfig).toHaveCount(0);
    rejectSelection = true;
    await confirmSelection();
    await expect(drawer.getByText("Controlled selection rejection", { exact: true })).toBeVisible();
    expect(selected).toBe(false);
    expect(saved).toEqual({ max_results: 5, image_filter: true });
    await confirmSelection();
    await expect(drawer).toHaveCount(0);
    await expect(skillButton).toBeEnabled();
    await expect(toolButton).toHaveCount(0);
    await openToolDrawer();
    await expect(toolDrawerConfig.getByRole("spinbutton")).toHaveValue("2");
    await expect(toolDrawerConfig.locator('input[type="password"]')).toHaveValue("");
    await toolDrawerConfig.getByRole("spinbutton").fill("4");
    await saveToolSelection();
    await openSkill();
    await expect(limit).toHaveValue("4");
    await close();
  });
  await contract.step(steps[4], async () => {
    await openDrawer();
    await drawer.getByRole("button", { name: label("skillPool.configure"), exact: true }).click();
    await expect(drawerConfig.getByRole("spinbutton")).toHaveValue("4");
    await expect(drawerConfig.locator('input[type="password"]')).toHaveValue("");
    await drawerConfig.getByRole("switch").click();
    await saveDrawerConfig();
    await expect(drawerConfig).toHaveCount(0);
    saved = { ...saved, max_results: 9 };
    await confirmSelection();
    await expect(drawer).toHaveCount(0);
    await openTool();
    await expect(limit).toHaveValue("9");
    await expect(images).toHaveAttribute("aria-checked", "false");
    await close();
  });
  await contract.step(steps[5], async () => {
    selected = false;
    manualTool = false;
    hasCredential = false;
    saved = { max_results: 5, image_filter: true };
    await page.reload();
    await openToolDrawer();
    await toolDrawerConfig.locator('input[type="password"]').fill("fixture-tool-first");
    await toolDrawerConfig.getByRole("spinbutton").fill("7");
    await saveToolSelection();
    await openDrawer();
    await drawer.getByRole("option", { name: skillName, exact: true }).press("Enter");
    await expect(drawerConfig.getByRole("spinbutton")).toHaveValue("7");
    await expect(drawerConfig.locator('input[type="password"]')).toHaveValue("");
    await drawerConfig.getByRole("spinbutton").fill("8");
    await saveDrawerConfig();
    await confirmSelection();
    await expect(drawer).toHaveCount(0);
    await openTool();
    await expect(limit).toHaveValue("8");
    await close();
    await page.getByTestId(`agent-selected-tool-${toolId}`).getByRole("button", { name: /移除/ }).click();
    await expect(toolButton).toHaveCount(0);
    await expect.poll(() => manualTool).toBe(false);
    await openSkill();
    await expect(limit).toHaveValue("8");
    await close();
    await openToolDrawer();
    await expect(toolDrawerConfig.getByRole("spinbutton")).toHaveValue("8");
    await saveToolSelection();
  });
  await contract.step(steps[6], async () => {
    await openTool();
    await assertMasked();
    await limit.fill("2");
    await dialog.getByRole("textbox", { name: /^query/ }).fill("query-one");
    await dialog.getByRole("button", { name: label("ui.localization.runTest"), exact: true }).click();
    await expect(dialog.getByText(/temporary limit 2/)).toBeVisible();
    await close();
    await openSkill();
    await expect(limit).toHaveValue("8");
    await close();
  });
  await contract.step(steps[7], async () => {
    permission = "READ_ONLY";
    await page.reload();
    await expect(skillButton).toBeDisabled();
    await expect(toolButton).toBeDisabled();
    await expect(page.getByTestId("agent-config-header").getByRole("button", {
      name: label("agent.config.button.publish"), exact: true,
    })).toBeDisabled();
  });
  await contract.assertion(assertions[0], async () => {
    expect(updates.map(({ entry }) => entry)).toEqual(["skill", "tool", "skill", "tool", "tool"]);
  });
  await contract.assertion(assertions[1], async () => {
    expect(updates.slice(-2)).toEqual([
      { entry: "tool", fields: { max_results: 11 } },
      { entry: "tool", fields: { max_results: 11 } },
    ]);
  });
  await contract.assertion(assertions[2], async () => {
    expect(editor.updates).toEqual([]);
    expect(editor.unexpectedWrites).toEqual([]);
  });
  await contract.assertion(assertions[3], async () => {
    expect(selectionAttempts).toEqual([
      { credentialSupplied: true, max_results: 2 },
      { credentialSupplied: true, max_results: 2 },
      { image_filter: false },
      { max_results: 8 },
    ]);
  });
  await contract.assertion(assertions[4], async () => {
    expect(saved).toEqual({ max_results: 8, image_filter: true });
    expect(toolSelections).toEqual([
      { ids: [toolId], fields: { max_results: 4 } },
      { ids: [toolId], fields: { credentialSupplied: true, max_results: 7 } },
      { ids: [], fields: {} },
      { ids: [toolId], fields: {} },
    ]);
  });
  await contract.assertion(assertions[5], async () => {
    expect(tests).toHaveLength(1);
    expect(tests[0]).toMatchObject({
      name: toolName, agent_id: 42, tool_id: toolId, source: "local", use_saved_config: true,
      inputs: { query: "query-one" }, params: { max_results: 2 },
    });
    expect(tests[0].params).not.toHaveProperty("tavily_api_key");
  });
});
