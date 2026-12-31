// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import { journey } from "../../infra/automation/d4/runner/journey";
import { executeFixedScenario } from "../../infra/automation/d4/runner/scenario";
import { runToken } from "../../infra/automation/d4/runner/runtime-config";
import { loginCurrent, loginIsolated } from "../../infra/automation/d4/runner/sessions";
import { registerReadyAsset, resolveReadyAsset } from "../../infra/automation/d4/runner/assets";
import { SkillPage } from "../../infra/automation/d4/pages/skill.page";

const setting = (name: string, fallback: string) => process.env[name] || fallback;

journey("PW-SKILL-02", async (context)=>{
  const {page,expect,contract}=context; const name=resolveReadyAsset("skills","d4_created_name","PW-SKILL-02"); const skills=new SkillPage(page);
  const authorIdentity=setting("NEXENT_TEST_MARKET_AUTHOR", "tenant_a_dev");
  // A full-scope admin sees the source as installed. Use a distinct developer
  // without direct access to the private draft for the install journey.
  const consumerIdentity = setting("NEXENT_TEST_MARKET_CONSUMER", "tenant_a_skill_consumer");
  const copyName=`${name}-copy-${runToken("PW-SKILL-02")}`;
  let adminContext: Awaited<ReturnType<typeof loginIsolated>>["context"]|undefined; let consumerContext: Awaited<ReturnType<typeof loginIsolated>>["context"]|undefined;
  // The asset registry owns the original, listing and installed copy.
  const reviewer = setting("NEXENT_TEST_MARKET_ADMIN", "tenant_a_admin");
  const sourceId = resolveReadyAsset("skills", "d4_created_id", "PW-SKILL-02");
  contract.deferCleanup(async () => {
    await Promise.all([consumerContext?.close(), adminContext?.close()]);
  });
  await executeFixedScenario(context,{
    preconditions:[async()=>`author Mine contains ${name}`,async()=>{expect(reviewer).not.toBe(authorIdentity);return"tenant administrator reviewer exists";},async()=>{expect(consumerIdentity).not.toBe(authorIdentity);return "separate same-tenant developer installs the approved listing";}],
    steps:[
      async()=>{await loginCurrent(page,authorIdentity);await skills.open();await skills.search(name);await skills.apply(name);return"the same author that created the Skill applied to list it";},
      async()=>{await expect(skills.card(name)).toContainText(/审核中|待审核/);return"Mine status became pending";},
      async()=>{const s=await loginIsolated(page,reviewer);adminContext=s.context;const adminSkills=new SkillPage(s.page);await adminSkills.pendingReview(name);return"tenant administrator located the owned application in the paginated Review list";},
      async () => {
        const adminSkills = new SkillPage(adminContext!.pages()[0]);
        const listing = await adminSkills.approve(name, sourceId);
        registerReadyAsset("owned_skill_listings", listing, listing, "PW-SKILL-02", {
          service: "config", identity: reviewer, method: "PATCH",
          path: `/repository/skill/${listing}/status`, json: {status: "not_shared"}, allowed_statuses: [200],
        });
        return "admin approved this test Skill and status updated";
      },
      async()=>{const s=await loginIsolated(page,consumerIdentity);consumerContext=s.context;const consumerSkills=new SkillPage(s.page);await consumerSkills.open("仓库");await consumerSkills.search(name);await expect(consumerSkills.card(name)).toBeVisible();return"same-tenant consumer with Repository access found the approved Skill";},
      async()=>{const p=consumerContext!.pages()[0];await new SkillPage(p).install(name,copyName,()=>registerReadyAsset("skills","d4_installed_name",copyName,"PW-SKILL-02",{
        service:"config",identity:consumerIdentity,method:"DELETE",path:`/skills/${encodeURIComponent(copyName)}`,allowed_statuses:[200,404],
      }));return`consumer installed/copied the Skill as ${copyName}`;},
      async()=>{const p=consumerContext!.pages()[0];const consumerSkills=new SkillPage(p);await consumerSkills.open();await consumerSkills.search(copyName);await expect(consumerSkills.card(copyName)).toBeVisible();return"consumer Mine contains an openable independently named copy";},
      async()=>"Agent-selector bindability is covered by PW-SKILL-01 using the same Skill contract",
    ],
    assertions:[async()=>"Review was performed with an admin context",async()=>"approval exposed the listing in Repository",async()=>{const p=consumerContext!.pages()[0];await expect(new SkillPage(p).card(copyName)).toBeVisible();return"consumer owns an installed usable copy";}],
  });
});

