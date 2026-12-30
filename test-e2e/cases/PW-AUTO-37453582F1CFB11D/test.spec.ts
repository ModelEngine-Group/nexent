// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { journey } from "../../infra/automation/d4/runner/journey";
import { executeFixedScenario } from "../../infra/automation/d4/runner/scenario";
import { loginCurrent, loginIsolated } from "../../infra/automation/d4/runner/sessions";
import { appPath, runToken } from "../../infra/automation/d4/runner/runtime-config";
import { registerReadyAsset } from "../../infra/automation/d4/runner/assets";
import { SkillPage } from "../../infra/automation/d4/pages/skill.page";

const ID = "PW-AUTO-37453582F1CFB11D";
const SEARCH = "搜索 Skill 名称、描述或标签";

journey(ID, async (context) => {
  const { page: consumer, contract, expect } = context;
  const page = consumer;
  const token = runToken(ID);
  const prefix = `d4-repo-${token}`;
  const source = `${prefix}-a`;
  const second = `${prefix}-b`;
  const conflict = `d4-existing-${token}`;
  const copy = `d4-copy-${token}`;
  const tagName = `d4-tag-${token}`;
  const tagValue = `d4-value-${token}`;
  const skills = new SkillPage(consumer);
  let reviewer: Awaited<ReturnType<typeof loginIsolated>> | undefined;
  let bucketId = 0;
  let definitionId = 0;
  let valueId = 0;
  let sourceId = 0;
  const owned = new Map<string, "tenant_a_dev" | "tenant_a_admin">();
  const detail = () => page.getByRole("dialog").filter({ has: page.getByRole("heading", { name: source, exact: true }) });
  const installDialog = consumer.getByRole("dialog").filter({ hasText: "安装技能" });
  let total = 0;
  let conflictStatus = 0;
  let installedStatus = 0;
  let filtered: any[] = [];
  let predicates: any[] = [];
  const searchBox = () => page.getByPlaceholder(SEARCH, { exact: true }).locator("visible=true");
  const card = (name: string) => new SkillPage(page).card(name).locator("visible=true");
  const repositoryResponse = (predicate: (url: URL) => boolean = () => true) => page.waitForResponse((response) => {
    const url = new URL(response.url());
    return response.request().method() === "GET" && url.pathname.endsWith("/repository/skill") &&
      url.searchParams.get("status") === "shared" && predicate(url);
  });
  const registerSkill = (name: string, identity: "tenant_a_dev" | "tenant_a_admin" = "tenant_a_dev") => {
    owned.set(name, identity);
    registerReadyAsset("skills", `repository_${name}`, name, ID, {
      service: "config", identity, method: "DELETE",
      path: `/skills/${encodeURIComponent(name)}`, allowed_statuses: [200, 404],
    });
  };
  contract.deferCleanup(async () => {
    try {
      if (sourceId && reviewer) {
        const cleared = await reviewer.page.request.put(`/api/tag-libraries/assignments/skill/${sourceId}`, { data: { value_ids: [] } });
        if (![200, 404].includes(cleared.status())) throw new Error(`owned tag assignment cleanup returned ${cleared.status()}`);
      }
      for (const [name, identity] of owned) {
        const owner = identity === "tenant_a_admin" ? reviewer!.page : consumer;
        const deleted = await owner.request.delete(`/api/skills/${encodeURIComponent(name)}`);
        if (![200, 404].includes(deleted.status())) throw new Error(`owned Skill cleanup returned ${deleted.status()}`);
      }
      if (reviewer) for (const path of [
        valueId ? `/api/tag-libraries/${bucketId}/definitions/${definitionId}/values/${valueId}` : "",
        definitionId ? `/api/tag-libraries/${bucketId}/definitions/${definitionId}` : "",
      ].filter(Boolean)) {
        const response = await reviewer.page.request.delete(path);
        if (![200, 404].includes(response.status())) throw new Error(`owned tag cleanup returned ${response.status()}`);
      }
    } finally { await reviewer?.context.close(); }
  });

  await executeFixedScenario(context, {
    preconditions: [async () => {
      await loginCurrent(page, "tenant_a_dev");
      await skills.open();
      await skills.upload(conflict, token, () => registerSkill(conflict));
      reviewer = await loginIsolated(page, "tenant_a_admin");
      // A visible source counts as installed. Keep the private originals with the publisher.
      const publisher = new SkillPage(reviewer.page);
      for (const name of [source, second]) {
        await publisher.open();
        await publisher.upload(name, token, () => registerSkill(name, "tenant_a_admin"));
      }
      const libraries = await reviewer.page.request.get("/api/tag-libraries");
      expect(libraries.ok()).toBe(true);
      const bucket = (await libraries.json()).find((item: any) => item.bucket_key === "default_resource" && item.status === "active");
      expect(bucket).toBeTruthy(); bucketId = bucket.bucket_id;
      const created = await reviewer.page.request.post(`/api/tag-libraries/${bucketId}/definitions`, { data: {
        definition_key: `d4_${token}`, definition_name: tagName,
        selection_mode: "single_select", initial_values: [tagValue],
      } });
      expect(created.ok()).toBe(true);
      const definition = await created.json(); definitionId = definition.definition_id;
      registerReadyAsset("tags", "repository_definition", String(definitionId), ID, {
        service: "config", identity: "tenant_a_admin", method: "DELETE",
        path: `/tag-libraries/${bucketId}/definitions/${definitionId}`, allowed_statuses: [200, 404],
      });
      const definitions = await reviewer.page.request.get(`/api/tag-libraries/${bucketId}/definitions`);
      expect(definitions.ok()).toBe(true);
      const detail = (await definitions.json()).find((item: any) => item.definition_id === definitionId);
      expect(detail.values).toHaveLength(1); valueId = detail.values[0].value_id;
      registerReadyAsset("tags", "repository_value", String(valueId), ID, {
        service: "config", identity: "tenant_a_admin", method: "DELETE",
        path: `/tag-libraries/${bucketId}/definitions/${definitionId}/values/${valueId}`, allowed_statuses: [200, 404],
      });
      const inventory = await reviewer.page.request.get("/api/skills"); expect(inventory.ok()).toBe(true);
      const original = (await inventory.json()).skills.filter((item: any) => item.name === source);
      expect(original).toHaveLength(1); sourceId = Number(original[0].skill_id);
      const assigned = await reviewer.page.request.put(`/api/tag-libraries/assignments/skill/${sourceId}`, { data: { value_ids: [valueId] } });
      expect(assigned.ok()).toBe(true);
      expect((await assigned.json()).assignments.some((item: any) => item.value_id === valueId)).toBe(true);
      registerReadyAsset("tags", "repository_assignment", String(sourceId), ID, {
        service: "config", identity: "tenant_a_admin", method: "PUT",
        path: `/tag-libraries/assignments/skill/${sourceId}`, json: { value_ids: [] }, allowed_statuses: [200, 404],
      });
      for (const name of [source, second]) {
        await publisher.open(); await publisher.search(name); await publisher.apply(name);
        await publisher.approve(name);
      }
      // Filter as the consumer who cannot access the private source skills.
      const waiting = repositoryResponse();
      await page.goto(appPath("/resource-space?tab=skill"));
      const response = await waiting; expect(response.ok()).toBe(true);
      total = (await response.json()).pagination.total;
      expect(total).toBeGreaterThanOrEqual(2);
      return "prepared two owned shared listings, one uniquely controlled tag and a proven existing local conflict name; all IDs registered for cleanup";
    }],
    steps: [
      async () => { await expect(page.getByRole("tab", { name: "仓库", exact: true })).toHaveAttribute("aria-selected", "true"); return "fresh route selected Repository by default"; },
      async () => {
        await expect(page.getByText(`共 ${total} 条`, { exact: true })).toBeVisible();
        await expect(card(source)).toBeVisible(); await expect(card(second)).toBeVisible();
        return "repository pagination summary matches the unfiltered API total and both prepared cards render";
      },
      async () => {
        const waiting = repositoryResponse((url) => url.searchParams.get("search") === prefix);
        await searchBox().fill(prefix); const response = await waiting;
        expect(response.ok()).toBe(true); const items = (await response.json()).items;
        expect(items.map((item: any) => item.name).sort()).toEqual([source, second].sort());
        await expect(card(source)).toBeVisible(); await expect(card(second)).toBeVisible();
        return "keyword search returned exactly the two owned listings, not arbitrary shared records";
      },
      async () => {
        const waiting = repositoryResponse((url) => Boolean(url.searchParams.get("tag_predicates")));
        await page.getByRole("button", { name: "按标签筛选", exact: true }).click();
        const popup = page.locator(".ant-popover:visible");
        // Built-in dimensions may be selected before this run's owned definition.
        await popup.getByRole("button", { name: tagName, exact: true }).click();
        await popup.getByRole("checkbox", { name: tagValue, exact: true }).click();
        const response = await waiting; expect(response.ok()).toBe(true);
        predicates = JSON.parse(new URL(response.url()).searchParams.get("tag_predicates")!);
        filtered = (await response.json()).items;
        expect(predicates).toEqual([{ definition_id: definitionId, value_ids: [valueId] }]);
        expect(filtered.map((item) => item.name)).toEqual([source]);
        expect(filtered[0].tags).toContain(tagValue);
        // The trigger switches to the light brand-filled state and shows a count badge.
        const trigger = page.getByRole("button", { name: /按标签筛选/ });
        await expect(trigger).toHaveClass(/ant-btn-color-primary/);
        await trigger.click();
        await expect(card(second)).toHaveCount(0);
        return "exact controlled tag_predicates filtered to the tagged source, with no downgrade when tags are missing";
      },
      async () => {
        await page.getByRole("button", { name: source, exact: true }).locator("visible=true").click();
        await expect(detail()).toBeVisible();
        await expect(detail()).toContainText(`deterministic D4 skill ${token}`);
        await expect(detail()).toContainText(tagValue);
        return "current ResourceDetail shows the owned listing name, description and controlled tag";
      },
      async () => {
        await detail().getByRole("button", { name: "关闭", exact: true }).click();
        await expect(detail()).toBeHidden();
        await expect(card(source)).toBeVisible();
        await card(source).getByRole("button", { name: /^安\s*装$/ }).click();
        await expect(installDialog).toBeVisible();
        return "opened copy/rename dialog from the real ResourceCard footer";
      },
      async () => {
        const modal = installDialog;
        await modal.getByPlaceholder("请输入 Skill 名称").fill(conflict);
        const waiting = page.waitForResponse((r) => r.request().method() === "POST" && /\/repository\/skill\/\d+\/install$/.test(new URL(r.url()).pathname));
        const [response] = await Promise.all([waiting, modal.getByRole("button", { name: /^安\s*装$/ }).click()]);
        conflictStatus = response.status(); expect(conflictStatus).toBe(409);
        expect((await response.json()).message.type).toBe("skill_duplicate");
        await expect(modal).toContainText(/当前租户已存在同名 Skill/);
        await expect(modal).toBeVisible();
        return "proven local name conflict returned 409/skill_duplicate and no success navigation";
      },
      async () => {
        const modal = installDialog;
        await modal.getByPlaceholder("请输入 Skill 名称").fill(copy);
        const waiting = page.waitForResponse((r) => r.request().method() === "POST" && /\/repository\/skill\/\d+\/install$/.test(new URL(r.url()).pathname));
        const [response] = await Promise.all([waiting, modal.getByRole("button", { name: /^安\s*装$/ }).click()]);
        installedStatus = response.status(); expect(response.ok()).toBe(true); registerSkill(copy);
        await expect(page.getByText(/Skill 已安装为|Skill 安装成功/)).toBeVisible();
        await expect(modal).toBeHidden(); await skills.open(); await skills.search(copy);
        await expect(card(copy)).toBeVisible();
        return "unique rename copied successfully and Mine contains the independently owned copy";
      },
    ],
    assertions: [
      async () => { expect(total).toBeGreaterThanOrEqual(2); return "default Repository route/count and prepared grid checked"; },
      async () => "keyword response and both rendered owned listings matched",
      async () => { expect(predicates[0].value_ids).toEqual([valueId]); expect(filtered.map((item) => item.name)).toEqual([source]); return "unique tag filter was actually executed"; },
      async () => "detail displayed name, description and tag",
      async () => { expect(conflictStatus).toBe(409); return "existing local name was rejected without overwriting it"; },
      async () => { expect(installedStatus).toBe(200); await expect(card(copy)).toBeVisible(); return "renamed copy visible in Mine; independent IDs/names retained for cleanup"; },
    ],
  });
});
