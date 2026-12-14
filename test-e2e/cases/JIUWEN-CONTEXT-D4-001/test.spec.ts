// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { journey } from "../../infra/automation/d4/runner/journey";
import { baseUrl, installEditor, label } from "../../infra/automation/d4/fixtures/agent-editor-workflows";

journey("JIUWEN-CONTEXT-D4-001", async ({ page, contract, expect }) => {
  const fixture = await installEditor(page);
  await page.addInitScript(() => {
    const fetchResponse = window.fetch.bind(window);
    window.fetch = async (...args) => {
      const response = await fetchResponse(...args);
      if (response.headers.get("x-test-summary-phases") !== "1") return response;

      const chunks = (await response.text()).trimEnd().split("\n\n");
      const readyAt = chunks.findIndex((chunk) => chunk.includes("summary-ready-gate"));
      const responseAt = chunks.findIndex((chunk) => chunk.includes("summary-response-gate"));
      const ready = new Promise<void>((resolve) => window.addEventListener("show-summary-ready", () => resolve(), {once:true}));
      const output = new Promise<void>((resolve) => window.addEventListener("stream-summary-response", () => resolve(), {once:true}));
      const encoder = new TextEncoder();
      const body = new ReadableStream<Uint8Array>({
        async start(controller) {
          const send = (frames: string[]) => controller.enqueue(encoder.encode(frames.join("\n\n") + "\n\n"));
          send(chunks.slice(0, readyAt));
          await ready;
          send(chunks.slice(readyAt + 1, responseAt));
          await output;
          send(chunks.slice(responseAt + 1));
          controller.close();
        },
      });
      return new Response(body, {status: response.status, headers: response.headers});
    };
  });
  Object.assign(fixture.draft, { enable_context_manager: false });
  let deploymentCore = "smolagents";
  const messages: any[] = [
    { role: "user", message_id: 1, message_index: 1, status: "completed", message: "Analyze the original file" },
    { role: "assistant", message_id: 2, message_index: 2, status: "completed", message: [
      { type: "tool", content: JSON.stringify({ tool_name: "historical_tool", tool_arguments: { a: 1 } }), unit_index: 0, tool_call_id: "old-call" },
      { type: "execution_logs", content: "SAVED_TOOL_FACT", unit_index: 1, tool_call_id: "old-call" },
      { type: "final_answer", content: "OLD_CONVERSATION_ALPHA", unit_index: 2 },
      { type: "history_summary", unit_index: 3, content: JSON.stringify({
        summary: { markdown: "SUMMARY_FROM_PREVIOUS_TURN" }, display_in_next_turn: true,
      }) },
    ] },
  ];
  const runs: any[] = [];
  await page.route("**/api/**", async (route) => {
    const endpoint = new URL(route.request().url()).pathname.replace(/^.*\/api/, "");
    const respond = (data: unknown) => route.fulfill({status:200,contentType:"application/json",body:JSON.stringify(data)});
    if (endpoint === "/tenant_config/deployment_version")
      return respond({deployment_version:"speed",app_version:"test",status:"success",agent_core:deploymentCore});
    if (endpoint === "/memory/config/load") return respond({MEMORY_SWITCH:"N"});
    if (endpoint === "/agent/42/published") return respond({...fixture.draft, agent_id:42,current_version_no:1});
    if (endpoint === "/conversation/agent_groups") return respond({code:0,data:{
      items:[{group_key:"agent:42",agent_id:42,agent_name:"Fixture",agent_available:true,
        last_activity_time:Date.now(),matched_conversation:true}],pinned_items:[],included_items:[],
    }});
    if (endpoint.startsWith("/conversation/agent_groups/") && endpoint.endsWith("/conversations"))
      return respond({code:0,data:{items:[{conversation_id:101,conversation_title:"Existing conversation",
        agent_id:42,create_time:Date.now(),update_time:Date.now()}],pinned_items:[]}});
    if (endpoint === "/conversation/workbench_pins") return respond({code:0,data:{items:[]}});
    if (endpoint === "/conversation/list") return respond({code:0,data:{items:[{
      conversation_id:101,conversation_title:"Existing conversation",agent_id:42,create_time:Date.now(),update_time:Date.now(),
    }],metadata:{total:1,today:1,last_7_days:0,older:0}}});
    if (endpoint === "/conversation/101") return respond({code:0,data:[{
      conversation_id:101,conversation_title:"Existing conversation",agent_id:42,chat_mode:"execution",
      target:{type:"agent",id:42},create_time:Date.now(),runtime_metadata:{},runtime_metadata_version:0,message:messages,
    }]});
    if (endpoint === "/agent/run") {
      const request=route.request().postDataJSON();
      runs.push({request,core:deploymentCore,cm:fixture.draft.enable_context_manager});
      const answer=runs.length===1?"CONTINUED_ALPHA":"CONTINUED_BACK_ALPHA";
      const previousSummary={status:"accepted",summary:{markdown:"SUMMARY_FROM_PREVIOUS_TURN"},
        display_scope:"turn_start",display_id:"checkpoint:3"};
      const currentSummary={status:"accepted",summary:{markdown:"SUMMARY_FROM_CURRENT_STEP"},
        display_scope:"run",display_id:"recovery:step"};
      const cards=runs.length===1?[previousSummary,currentSummary]:[];
      messages.push({role:"user",message_id:messages.length+1,message_index:messages.length+1,status:"completed",message:request.query});
      messages.push({role:"assistant",message_id:messages.length+1,message_index:messages.length+1,status:"completed",
        message:[...cards.map((card,unit_index)=>({
          type:"history_summary_display",content:JSON.stringify(card),unit_index,
        })),{type:"final_answer",content:answer,unit_index:cards.length}]});
      const summaryEvent = (payload: object) => ({ type: "history_summary", content: JSON.stringify(payload) });
      const events = [
        { type: "agent_new_run", content: request.query },
        ...(cards.length ? [
          summaryEvent(previousSummary),
          summaryEvent({ ...currentSummary, status: "compacting", summary: undefined }),
          { type: "summary-ready-gate" },
          summaryEvent({ ...currentSummary, provisional: true }),
          { type: "summary-response-gate" },
        ] : []),
        { type: "final_answer", content: answer },
        ...(cards.length ? [summaryEvent(currentSummary)] : []),
        { type: "agent_finish", content: "" },
      ];
      return route.fulfill({status:200,contentType:"text/event-stream",headers:{
        conversation_id:"101", "x-test-summary-phases": cards.length ? "1" : "0",
      },
        body:events.map(value=>`data: ${JSON.stringify(value)}\n\n`).join("")});
    }
    return route.fallback();
  });
  const openOld = async () => {
    await page.goto(`${baseUrl}/zh/newchat?thread_id=101`);
    await expect(page.getByText("OLD_CONVERSATION_ALPHA",{exact:false}).first()).toBeVisible();
    const memoryDialog=page.getByRole("dialog",{name:"尚未配置向量模型"});
    if (await memoryDialog.isVisible()) await memoryDialog.getByRole("button",{name:"关闭记忆"}).click();
  };
  const configure = async (core: string, cm: boolean) => {
    deploymentCore = core;
    await page.goto(`${baseUrl}/zh/agents/42`);
    const toggle = page.getByRole("switch", { name: label("agent.core.contextManager") });
    const advanced = page.getByRole("button", { name: label("agent.highFidelity.advancedTitle"), exact: true });
    await expect(advanced).toBeVisible();
    if (!(await toggle.isVisible())) await advanced.click();
    await expect(page.locator("#agent-core")).toHaveCount(0);
    await expect(toggle).toBeEnabled();
    if ((await toggle.getAttribute("aria-checked")) !== String(cm)) await toggle.click();
    await expect.poll(() => fixture.draft.enable_context_manager).toBe(cm);
    await page.reload();
    await expect(advanced).toBeVisible();
    if (!(await toggle.isVisible())) await advanced.click();
    await expect(toggle).toHaveAttribute("aria-checked", String(cm));
  };
  await contract.precondition(contract.expectedIds("preconditions")[0],async()=>{
    expect((await page.request.get(baseUrl)).ok()).toBe(true);
  });
  const steps=contract.expectedIds("steps");
  const summaryCards = page.locator("details").filter({ hasText: "上下文已压缩" });
  const distinctSummaryCards = async () => {
    await expect(summaryCards).toHaveCount(2);
    await expect(summaryCards.nth(0)).toContainText("SUMMARY_FROM_PREVIOUS_TURN");
    await expect(summaryCards.nth(1)).toContainText("SUMMARY_FROM_CURRENT_STEP");
  };
  await contract.step(steps[0],async()=>{
    await openOld();
    expect(runs).toHaveLength(0);
    await expect(summaryCards).toHaveCount(0);
    await configure("jiuwen",true);
    await openOld();
    expect(runs).toHaveLength(0);
  });
  await contract.step(steps[1],async()=>{
    await page.getByRole("textbox").fill("RECALL_CURRENT_ONLY");
    await page.getByRole("button",{name:"发送",exact:true}).click();
    const compacting = page.getByText("正在压缩上下文…", {exact:true});
    const answer = page.getByText("CONTINUED_ALPHA", {exact:false}).first();
    await expect(compacting).toBeVisible();
    await page.evaluate(() => window.dispatchEvent(new Event("show-summary-ready")));
    await distinctSummaryCards();
    await expect(compacting).toHaveCount(0);
    await expect(answer).toHaveCount(0);
    await page.evaluate(() => window.dispatchEvent(new Event("stream-summary-response")));
    await expect(answer).toBeVisible();
    await distinctSummaryCards();
    expect(runs).toHaveLength(1);
    expect(runs[0].core).toBe("jiuwen");
    expect(runs[0].cm).toBe(true);
    expect(runs[0].request.conversation_id).toBe(101);
    expect(runs[0].request.agent_core).toBeUndefined();
    await configure("smolagents",false);
    await openOld();
    await expect(page.getByText("CONTINUED_ALPHA",{exact:false}).first()).toBeVisible();
    await distinctSummaryCards();
    expect(runs).toHaveLength(1);
    await page.getByRole("textbox").fill("RECALL_BACK_ONLY");
    await page.getByRole("button",{name:"发送",exact:true}).click();
    await expect(page.getByText("CONTINUED_BACK_ALPHA",{exact:false}).first()).toBeVisible();
    expect(runs).toHaveLength(2);
    expect(runs[1].core).toBe("smolagents");
    expect(runs[1].cm).toBe(false);
    expect(runs[1].request.conversation_id).toBe(101);
  });
  const assertions=contract.expectedIds("assertions");
  await contract.assertion(assertions[0],async()=>{
    expect(messages[0].message).toBe("Analyze the original file");
    expect(JSON.stringify(messages[1])).toContain("old-call");
    expect(fixture.updates.some(value=>value.enable_context_manager===true)).toBe(true);
    expect(fixture.updates.every(value=>value.agent_core===undefined)).toBe(true);
  });
  await contract.assertion(assertions[1],async()=>{
    expect(runs.map(value=>value.request.query)).toEqual(["RECALL_CURRENT_ONLY","RECALL_BACK_ONLY"]);
    expect(fixture.unexpectedWrites).toEqual([]);
  });
  await contract.assertion(assertions[2],distinctSummaryCards);
});
