// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { journey } from "../../infra/automation/d4/runner/journey";
import { baseUrl, installEditor, label } from "../../infra/automation/d4/fixtures/agent-editor-workflows";

const endpoint = "https://knowledge.invalid";
type Fields = Record<string, unknown>;
const skillId = 81;
const toolId = 82;

journey("SKILL-PROVIDER-EDIT-D4-001", async ({ page, contract, expect }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  const editor = await installEditor(page);
  const options: Fields[] = [];
  const writes: Fields[] = [];
  const selections: Fields[] = [];
  let provider = "dify";
  let values: Fields = { server_url: endpoint, index_names: ["old"] };
  const mail = () => provider === "email";
  const toolName = () => provider + "_search";
  const skillName = () => mail() ? "email-utils" : "search-" + provider;
  const schemas = () => mail() ? ["receive", "send"].flatMap((operation) => {
    const prefix = "email_" + operation;
    const flag = prefix + "_enabled";
    return [
      { name: flag, type: "boolean", value: true, description_zh: operation === "send" ? "发信" : "收信" },
      { name: prefix + "__timeout", type: "number", value: 5, depends_on: flag },
      { name: prefix + "__password", type: "string", sensitive: true, configured: true, depends_on: flag },
    ];
  }) : [
    ...Object.entries(values).map(([name, value]) => ({ name, value, type: name === "index_names" ? "array" : "string" })),
    { name: "api_key", type: "string", sensitive: true, required: true, configured: true },
  ];
  const skill = () => ({
    name: skillName(), skill_id: skillId, source: "official", permission: "EDIT",
    description: skillName(), enabled: true, config_source: "tool", config_values: values,
    config_schemas: schemas(), ...(mail() ? {} : { tool_id: toolId, tool_name: toolName(), configured_fields: ["api_key"] }),
  });
  const tool = () => ({
    name: toolName(), tool_id: toolId, description: toolName(), source: "local", is_available: true,
    config_source: "tool", is_skill_dependency_only: false, configured_fields: ["api_key"], inputs: {},
    params: Object.entries({ ...values, api_key: "" }).map(([name, value]) => ({
      name, type: name === "index_names" ? "array" : "string", optional: false, description: name, default: value,
    })),
  });

  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace(/^.*\/api/, "");
    const json = (data: unknown) => route.fulfill({ json: data });
    if (path === "/agent/search_info") {
      return json({ ...editor.draft, permission: "EDIT", skills: [skill()], tools: mail() ? [] : [tool()] });
    }
    if (path === "/skills" || path === "/skills/instance/list") return json([skill()]);
    if (path === "/skills/instance") return json(skill());
    if (path === "/tool/list") return json(mail() ? [] : [tool()]);
    if (path === "/tool/search") {
      return json({ enabled: true, params: values, config_source: "tool", configured_fields: ["api_key"] });
    }
    if (path === "/tool/knowledge-options") {
      const body = request.postDataJSON();
      options.push(body);
      if (body.kind === "spaces") return json([{ id: "a", name: "Team A" }, { id: "b", name: "Team B" }]);
      if (body.provider === "idata_search" && body.knowledge_space_id === "b") {
        return json([
          { id: "private", name: "Team B documents", doc_count: 2 },
          { id: "shared", name: "Team B reports", doc_count: 1 },
        ]);
      }
      return json([
        { id: "old", name: "Original documents", doc_count: 2 },
        { id: "new", name: "Updated documents", doc_count: 3 },
        { id: "empty", name: "Empty dataset", doc_count: 0 },
      ]);
    }
    if (path === "/skills/instance/update" || path === "/tool/update") {
      const body = request.postDataJSON();
      const fields = body.config_values ?? body.params;
      writes.push(body);
      expect(Array.isArray(fields.index_names)).toBe(true);
      values = { ...values, ...fields };
      return path === "/tool/update" ? json({
        tool_instance: { tool_id: toolId, agent_id: 42, enabled: true, params: values },
        configured_fields: ["api_key"], config_source: "tool",
      }) : json({ instance: skill() });
    }
    if (path === "/agent/update") {
      const body = request.postDataJSON();
      selections.push(body);
      return json({ agent_id: 42 });
    }
    return route.fallback();
  });
  contract.deferCleanup(async () => { await page.close(); });
  const steps = contract.expectedIds("steps");
  const checks = contract.expectedIds("assertions");
  const skillForm = page.locator('[data-config-variant="skill"]');
  const toolForm = page.locator('[data-config-variant="tool"]');
  const openSkill = async () => {
    await page.getByTestId(`agent-selected-skill-${skillId}`).getByRole("button", {
      name: `${label("skillPool.configure")} ${skillName()}`,
    }).click();
    await expect(skillForm.locator('input[type="password"]')).toHaveValue("");
  };
  const saveSkill = async () => {
    await skillForm.getByRole("button", { name: label("common.save"), exact: true }).click();
    await expect(skillForm).toHaveCount(0);
  };
  const choose = async (name: string) => {
    const drawer = page.getByRole("dialog", { name: label("toolConfig.knowledgeBaseSelector.title." + provider) });
    const option = drawer.getByRole("option", { name, exact: true });
    await expect(option).toBeEnabled();
    await option.click();
    await drawer.getByRole("button", { name: label("resourcePicker.confirm"), exact: true }).click();
    await expect(drawer).toHaveCount(0);
  };
  const editTool = async (current: string, toggle: string) => {
    await page.getByTestId(`agent-selected-tool-${toolId}`).getByRole("button", {
      name: `${label("toolPool.configure")} ${toolName()}`,
    }).click();
    await expect(toolForm.locator('input[type="password"]')).toHaveValue("");
    await toolForm.locator('[data-config-part="tool-fields"]').getByText(current, { exact: true }).click();
    await choose(toggle);
    await toolForm.getByRole("button", { name: label("workbench.controls.saveConfig"), exact: true }).click();
    await expect(toolForm).toHaveCount(0);
  };
  const selectDataset = (selected?: string) => {
    const empty = skillForm.getByText(
      label("toolConfig.input.knowledgeBaseSelector.placeholder").replace("{{name}}", "index_names"),
    );
    return selected ? empty.or(skillForm.getByText(selected, { exact: true })) : empty;
  };
  await contract.precondition(contract.expectedIds("preconditions")[0], async () => {
    await page.goto(`${baseUrl}/zh/agents/42`);
    await expect(page.getByTestId("agent-config-header")).toBeVisible();
  });
  await contract.step(steps[0], async () => {
    await openSkill();
    await selectDataset("Original documents").click();
    await expect(page.getByRole("option", { name: "Empty dataset" })).toBeDisabled();
    await expect(page.getByRole("option", { name: "Original documents" })).toBeEnabled();
    await expect(page.getByRole("option", { name: "Original documents" })).toHaveAttribute("aria-selected", "true");
    await choose("Updated documents");
    await saveSkill();
    expect(writes[0]).toMatchObject({ agent_id: 42, skill_id: skillId, config_values: { index_names: ["old", "new"] } });
    await editTool("Updated documents", "Original documents");
    expect(writes[1]).toMatchObject({ agent_id: 42, tool_id: toolId });
    expect(values.index_names).toEqual(["new"]);
    await openSkill();
    await selectDataset("Updated documents").click();
    await expect(page.getByRole("option", { name: "Updated documents" })).toHaveAttribute("aria-selected", "true");
    await expect(page.getByRole("option", { name: "Original documents" })).toHaveAttribute("aria-selected", "false");
  });
  await contract.step(steps[1], async () => {
    provider = "idata";
    values = { server_url: endpoint, user_id: "editor", knowledge_space_id: "a", index_names: ["old"] };
    await page.reload();
    await openSkill();
    await skillForm.getByRole("combobox").click();
    await page.locator(".ant-select-item-option-content").filter({ hasText: "Team B" }).click();
    await selectDataset().click();
    await choose("Team B documents");
    await saveSkill();
    expect(writes[2]).toMatchObject({ agent_id: 42, skill_id: skillId,
      config_values: { knowledge_space_id: "b", index_names: ["private"] } });
    await editTool("Team B documents", "Team B reports");
    expect(writes[3]).toMatchObject({ agent_id: 42, tool_id: toolId });
    expect(values.index_names).toEqual(["private", "shared"]);
    await openSkill();
    await selectDataset("Team B reports").click();
    await expect(page.getByRole("option", { name: "Team B reports" })).toHaveAttribute("aria-selected", "true");
    await expect(page.getByRole("option", { name: "Team B documents" })).toHaveAttribute("aria-selected", "true");
  });
  await contract.step(steps[2], async () => {
    provider = "email";
    values = { email_receive_enabled: true, email_send_enabled: true, email_receive__timeout: 5, email_send__timeout: 5 };
    const drawer = page.getByRole("dialog", { name: label("resourcePicker.addSkill") });
    const configure = drawer.getByRole("button", { name: label("skillPool.configure"), exact: true });
    for (const disabled of [1, 0]) {
      await page.reload();
      await page.getByTestId("agent-skill-add-entry").click();
      await configure.click();
      const timeouts = skillForm.getByRole("spinbutton");
      await timeouts.nth(0).fill("9");
      await timeouts.nth(1).fill("17");
      await saveSkill();
      await configure.click();
      await expect(timeouts.nth(1)).toHaveValue("17");
      await skillForm.getByRole("switch").nth(disabled).click();
      await expect(timeouts).toHaveCount(1);
      await expect(timeouts).toHaveValue(disabled === 1 ? "9" : "17");
      await saveSkill();
      await drawer.getByRole("button", { name: label("resourcePicker.confirm"), exact: true }).click();
      await expect(drawer).toHaveCount(0);
    }
  });
  await contract.assertion(checks[0], async () => {
    const draft = { agent_id: 42, tool_id: toolId, server_url: endpoint };
    const idata = { ...draft, provider: "idata_search", provider_user: "editor" };
    expect(options).toEqual(expect.arrayContaining([
      { ...draft, provider: "dify_search", kind: "datasets" },
      { ...idata, kind: "spaces" },
      { ...idata, kind: "datasets", knowledge_space_id: "b" },
    ]));
    expect(writes).toHaveLength(4);
    expect(JSON.stringify([...writes, ...options])).not.toContain("api_key");
    expect(JSON.stringify(selections)).not.toContain("password");
    expect(editor.unexpectedWrites).toEqual([]);
  });
  await contract.assertion(checks[1], async () => {
    expect(selections.map((body) => body.skill_instances)).toEqual([
      [{ skill_id: skillId, enabled: true, config_values: { email_send_enabled: false, email_receive__timeout: 9 } }],
      [{ skill_id: skillId, enabled: true, config_values: { email_receive_enabled: false, email_send__timeout: 17 } }],
    ]);
  });
});
