// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { journey } from "../../infra/automation/d4/runner/journey";
import { baseUrl, installEditor, label } from "../../infra/automation/d4/fixtures/agent-editor-workflows";
import { delimiter, join } from "node:path";
import { spawnSync } from "node:child_process";

function project(events: unknown[], history = false, status = "completed") {
  const script = `import json,sys
from nexent.core.agents.output.stream_adapter import NexentOutputAdapter
from management.services.conversation.history_projection import normalize_nexent_history
from web.server.message_stream import AssistantMessageProjection, canonicalize_assistant_units
d=json.load(sys.stdin)
if d["history"]:
    if any(event.get("runtime_mode")=="native_agent" for event in d["events"]):
        projection=AssistantMessageProjection(persist_units=True)
        originals=[]
        for event in d["events"]:
            raw=json.loads(event["content"]) if event.get("runtime_mode")=="native_agent" else event
            originals.append(raw)
            projection.project(json.dumps(raw))
        answer,_=canonicalize_assistant_units(projection.units)
        terminals=[event for event in originals if event.get("type")=="run_terminal" and not event.get("invocation_id")]
        if terminals and terminals[-1].get("status")=="completed" and terminals[-1].get("end_reason")!="awaiting_input":
            assert answer==terminals[-1]["final_content"],"Canonical answer leaked a native envelope"
        d["events"]=[{"type":unit["type"],"content":unit["unit_content"],"unit_index":unit["unit_index"],
            "invocation_id":unit.get("invocation_id")} for unit in projection.units]
    output=normalize_nexent_history(d["events"],d["status"])[0]
else:
    adapter=NexentOutputAdapter()
    output=[item for event in d["events"] for item in adapter.push(event)]
    output.extend(adapter.close())
print(json.dumps(output,ensure_ascii=False))`;
  const result = spawnSync(process.env.FIXED_TEST_PYTHON!, ["-c", script], {
    input: JSON.stringify({events,history,status}), encoding: "utf8", timeout: 30000,
    env: {...process.env, PYTHONIOENCODING: "utf-8", PYTHONPATH: [
      process.env.NEXENT_REPO!, join(process.env.NEXENT_REPO!, "backend"), join(process.env.NEXENT_REPO!, "sdk"),
    ].join(delimiter)},
  });
  if (result.status !== 0) throw new Error("Backend fixture projection failed: " + result.stderr);
  return JSON.parse(result.stdout);
}

journey("JIUWEN-OUTPUT-D4-001", async ({page,contract,expect})=>{
  contract.deferCleanup(() => page.close());
  await page.context().addCookies([{
    name:"nexent_token_expires_at",value:String(Math.floor(Date.now()/1000)+3600),url:new URL(baseUrl).origin,
  }]);
  await page.addInitScript(()=>localStorage.setItem("user_info",JSON.stringify({
    id:"output-fixture",tenantId:"output-tenant",email:"fixture@nexent.test",role:"SPEED",
  })));
  const fixture=await installEditor(page);
  Object.assign(fixture.draft,{agent_core:"jiuwen",enable_context_manager:true});
  const messages:any[]=[{role:"user",message_id:1,message_index:1,status:"completed",message:"Old task"},
    {role:"assistant",message_id:2,message_index:2,status:"completed",message:[{type:"model_output_thinking",content:"LEGACY_PROCESS",unit_index:0},{type:"tool",content:"",tool_name:"legacy_tool",tool_arguments:{value:1},tool_call_id:"legacy-call",unit_index:1},{type:"execution_logs",content:"LEGACY_RESULT",tool_call_id:"legacy-call",unit_index:2},{type:"final_answer",content:"LEGACY_ANSWER",unit_index:3}]}];
  const events:any[]=[];
  const unknownUsage = (runId: string) => ({
    schema_version: 1,
    run_id: runId,
    usage: { coverage: { total: "unknown", input: "unknown", output: "unknown", cache: "unknown" } },
  });
  const seq:Record<string,number>={};
  const add=(type:string,content:string,extra:Record<string,unknown>={})=>{
    const turn=String(extra.turn_id || "root");
    const event={schema_version:1,runtime_mode:"native_agent",agent_core:"jiuwen",type,content,turn_id:turn,sequence:seq[turn]=(seq[turn]||0)+1,...extra};
    events.push(event);return event;
  };
  add("model_output","INTERMEDIATE_ONE",{block_id:"one",phase:"partial"});
  add("model_output_deep_thinking","EXPLICIT_REASONING",{block_id:"one",phase:"partial"});
  add("model_output","INTERMEDIATE_TWO",{block_id:"two",phase:"partial"});
  add("step_observation","",{block_id:"one",step_number:1,duration:.2,usage:{origin:"unknown",input_tokens:null,output_tokens:null}});
  for(const [name,result] of [["local_tool","LOCAL_RESULT"],["mcp_tool","MCP_RESULT"],["run_skill_script","SKILL_RESULT"]]){
    add("tool","",{tool_name:name,tool_arguments:{value:1},local_call_id:name,provider_call_id:"provider_"+name});
    add("tool_result",result,{local_call_id:name,provider_call_id:"provider_"+name,result,is_error:false});
  }
  add("tool","",{tool_name:"failing_tool",tool_arguments:{},local_call_id:"error-call"});
  add("tool_result","RECOVERABLE_ERROR",{local_call_id:"error-call",result:"RECOVERABLE_ERROR",is_error:true});
  for(const [id,name,result] of [["child","Child agent","CHILD_ANSWER"],["remote","A2A agent","A2A_RESULT"]]){
    events.push({type:"subagent_start",invocation_id:id,content:JSON.stringify({invocation_id:id,agent_name:name,task:"Subtask"})});
    if(id==="child"){
      add("model_output",result,{turn_id:id,invocation_id:id,block_id:id});
      add("run_terminal","",{turn_id:id,invocation_id:id,status:"completed",end_reason:"runner_answer",final_content:result,final_block_ids:[id]});
    }else {
      const preview = {turn_id:id,invocation_id:id,step_id:id,answer_phase:"delta",answer_preview:true};
      add("final_answer","A2A_",preview);
      add("final_answer","RESULT",preview);
      add("run_terminal","",{turn_id:id,invocation_id:id,status:"completed",end_reason:"runner_answer",
        final_content:result,final_block_ids:[]});
    }
    events.push({type:"subagent_end",invocation_id:id,content:JSON.stringify({invocation_id:id})});
  }
  add("model_output","FINAL_ONCE",{block_id:"final"});
  add("final_answer","FINAL_ONCE",{step_id:"final",answer_phase:"delta",answer_preview:true});
  add("run_terminal","",{status:"completed",end_reason:"runner_answer",final_content:"FINAL_ONCE",final_block_ids:["final"]});
  const addFault=(status:string)=>{
    messages.push({role:"user",message_id:messages.length+1,message_index:messages.length+1,status:"completed",message:"Fault "+status});
    const turn="fault-"+status;
    messages.push({role:"assistant",message_id:messages.length+1,message_index:messages.length+1,status,message:[
      {type:"model_output",content:JSON.stringify({schema_version:1,runtime_mode:"native_agent",agent_core:"jiuwen",turn_id:turn,sequence:1,type:"model_output",block_id:turn,content:"PARTIAL_"+status})},
      {type:"run_terminal",content:JSON.stringify({schema_version:1,runtime_mode:"native_agent",agent_core:"jiuwen",turn_id:turn,sequence:2,type:"run_terminal",status,end_reason:status,content:"",final_content:"",final_block_ids:[]})},
    ]});
  };
  const diagnosticFailures = [
    ["NEXENT_TERMINAL_MISSING", "运行已结束，服务没有收到最终结果。"],
    ["JIUWEN_INVALID_CLARIFICATION", "模型同时请求澄清和其他操作。澄清必须单独发起。"],
    ["INVALID_TOOL_ARGUMENTS", "模型调用工具时缺少必填参数。"],
    ["JIUWEN_EXECUTION_FAILED", "智能体达到执行轮数上限，未能完成任务。"],
  ].map(([code, reason], index) => {
    const reference = `diagnostic-reference-${index + 1}`;
    const envelope = { schema_version: 1, runtime_mode: "native_agent", agent_core: "jiuwen", turn_id: reference };
    const frames: Record<string, unknown>[] = [{ ...envelope, type: "model_output", sequence: 1, content: "Partial diagnostic turn" }];
    if (code !== "NEXENT_TERMINAL_MISSING") {
      frames.push({ ...envelope, type: "run_terminal", sequence: 2, status: "failed", end_reason: code,
        content: "", final_content: "", final_block_ids: [],
        error: { category: code, scope: "protocol", safe_message: reason, request_id: reference, retryable: false } });
    }
    return { code, reason, reference, frames };
  });
  let runs=0;
  await page.route("**/api/**",async route=>{
    const path=new URL(route.request().url()).pathname.replace(/^.*\/api/,"");
    const respond=(data:unknown)=>route.fulfill({status:200,contentType:"application/json",body:JSON.stringify(data)});
    if(path==="/user/current_user_info")return respond({data:{user:{
      user_id:"output-fixture",tenant_id:"output-tenant",user_email:"fixture@nexent.test",user_role:"SPEED",
      auth_provider:"local",group_ids:[],permissions:["agent:create"],accessiblePages:["/","/agents","/newchat","/workbench"],
    }}});
    if(path==="/memory/config/load")return respond({MEMORY_SWITCH:"N"});
    if(path==="/agent/42/published")return respond({...fixture.draft,current_version_no:1});
    if(path==="/conversation/agent_groups")return respond({code:0,data:{items:[],pinned_items:[],included_items:[],next_cursor:null}});
    if(path==="/conversation/workbench_pins")return respond({code:0,data:{items:[],total:0}});
    if(path==="/conversation/generate_title")return respond({code:0,data:"Output contract"});
    if(path==="/conversation/list")return respond({code:0,data:{items:[{conversation_id:101,conversation_title:"Output contract",agent_id:42,create_time:Date.now(),update_time:Date.now()}],metadata:{total:1,today:1,last_7_days:0,older:0}}});
    if(path==="/conversation/101")return respond({code:0,data:[{conversation_id:101,conversation_title:"Output contract",agent_id:42,chat_mode:"execution",create_time:Date.now(),runtime_metadata:{},runtime_metadata_version:0,message:messages.map(message=>message.role==="assistant"?{...message,message:project(message.message,true,message.status)}:message)}]});
    if(path==="/agent/run"){
      runs++;
      const failure = diagnosticFailures[runs - 2];
      const frames = failure?.frames ?? events;
      const status = failure ? "failed" : "completed";
      const index = messages.length + 1;
      messages.push({role:"user",message_id:index,message_index:index,status:"completed",message:failure ? `Test ${failure.reference}` : "Current task"});
      const turnMetrics = failure ? undefined : unknownUsage("main-run");
      messages.push({role:"assistant",message_id:index + 1,message_index:index + 1,status,turn_metrics:turnMetrics,message:frames.map((event,index)=>({...event,unit_index:index,content:event.runtime_mode?JSON.stringify(event):event.content}))});
      const output = project(frames);
      if (turnMetrics) output.push({
        type: "turn_metrics", content: { assistant_message_id: index + 1, turn_metrics: turnMetrics },
      });
      return route.fulfill({status:200,contentType:"text/event-stream",headers:{conversation_id:"101"},body:output.map((event:unknown)=>`data: ${JSON.stringify(event)}\n\n`).join("")});
    }
    return route.fallback();
  });
  await contract.precondition(contract.expectedIds("preconditions")[0],async()=>{expect((await page.request.get(baseUrl)).ok()).toBe(true);});
  const openGroups=async(container:any)=>{
    for(const button of await container.getByRole("button",{name:/^\d+ (tool|subagent) calls?$/}).all())
      if(await button.getAttribute("data-state")==="closed")await button.click();
    for(const group of await container.locator("[data-subagent-run-id]").all()){
      const trigger=group.getByRole("button").first();
      if(await trigger.getAttribute("data-state")==="closed")await trigger.click();
    }
    const closed=container.locator('.aui-reasoning-root button[data-state="closed"]');
    for(let remaining=await closed.count();remaining>0;remaining--)await closed.first().click();
  };
  const messageFor=(text:string)=>page.locator('[data-slot="aui_assistant-message-root"]').filter({has:page.getByText(text,{exact:true})}).first();
  const verify=async()=>{
    const runtime=messageFor("FINAL_ONCE");
    await expect(page.locator("[data-runtime-output]")).toHaveCount(0);
    await expect(runtime.getByText("FINAL_ONCE",{exact:true})).toHaveCount(1);
    await openGroups(runtime);
    await expect(runtime.getByText(/INTERMEDIATE_ONE/).first()).toBeVisible();
    await expect(runtime.getByText(/EXPLICIT_REASONING/).first()).toBeVisible();
    await expect(runtime.getByText(/INTERMEDIATE_TWO/).first()).toBeVisible();
    await expect(runtime.getByText("CHILD_ANSWER",{exact:true})).toBeVisible();
    const remote=runtime.locator("[data-subagent-run-id]").filter({
      has: page.getByRole("button",{name:/A2A agent/}),
    });
    await expect(remote.getByText("A2A_RESULT",{exact:true})).toBeVisible();
    await expect(runtime.getByText("A2A_RESULT",{exact:true})).toHaveCount(1);
    await expect(runtime.getByTestId("turn-metrics")).toContainText(label("chat.tokenUsage.unknown"));
    for(const [name,result] of [["local_tool","LOCAL_RESULT"],["mcp_tool","MCP_RESULT"],["run_skill_script","SKILL_RESULT"]]){
      const button=runtime.getByRole("button",{name:`Used tool: ${name}`,exact:true});
      if(await button.getAttribute("data-state")==="closed")await button.click();
      await expect(runtime.getByText(result,{exact:true})).toBeVisible();
    }
    const errorButton=runtime.getByRole("button",{name:"Used tool: failing_tool",exact:true});
    if(await errorButton.getAttribute("data-state")==="closed")await errorButton.click();
    const errorTool=errorButton.locator("..");
    await expect(errorTool.getByText("Error:",{exact:true})).toBeVisible();
    await expect(errorTool.getByText("RECOVERABLE_ERROR",{exact:true})).toHaveCount(1);
    await expect(errorTool.getByText("Result:",{exact:true})).toHaveCount(0);
    const first=await runtime.getByText(/INTERMEDIATE_ONE/).first().boundingBox();
    const last=await runtime.getByText(/INTERMEDIATE_TWO/).first().boundingBox();
    expect(first!.y).toBeLessThan(last!.y);
    await expect(runtime.locator('.aui-reasoning-root').filter({hasText:"FINAL_ONCE"}),
      "The confirmed answer must not remain in the execution process").toHaveCount(0);
    const legacy=messageFor("LEGACY_ANSWER");
    await openGroups(legacy);
    await expect(legacy.locator('.aui-reasoning-root')).toHaveCount(1);
    await expect(legacy.getByRole("button",{name:"Used tool: legacy_tool",exact:true})).toBeVisible();
    await expect(runtime.locator('.aui-reasoning-root').first()).toBeVisible();
    return runtime;
  };
  const steps=contract.expectedIds("steps");
  await contract.step(steps[0],async()=>{
    await page.goto(`${baseUrl}/zh/newchat?thread_id=101`);
    await expect(page.getByText("LEGACY_ANSWER",{exact:true})).toBeVisible();
    await page.getByRole("textbox").fill("Current task");
    await page.getByRole("button",{name:"发送",exact:true}).click();
    await verify();
  });
  await contract.step(steps[1],async()=>{
    addFault("failed");addFault("stopped");
    messages.push({role:"user",message_id:messages.length+1,message_index:messages.length+1,status:"completed",message:"Simple task"});
    const simple={schema_version:1,runtime_mode:"native_agent",agent_core:"jiuwen",turn_id:"simple"};
    messages.push({role:"assistant",message_id:messages.length+1,message_index:messages.length+1,status:"completed",turn_metrics:unknownUsage("simple"),message:[
      {type:"model_output",content:JSON.stringify({...simple,type:"model_output",sequence:1,block_id:"simple",content:"SIMPLE_FINAL"})},
      {type:"step_observation",content:JSON.stringify({...simple,type:"step_observation",sequence:2,block_id:"simple",content:"",step_number:1,duration:.1})},
      {type:"run_terminal",content:JSON.stringify({...simple,type:"run_terminal",sequence:3,status:"completed",end_reason:"runner_answer",final_content:"SIMPLE_FINAL",final_block_ids:["simple"],content:""})},
    ]});
    messages.push({role:"user",message_id:messages.length+1,message_index:messages.length+1,status:"completed",message:"No usage task"});
    const noUsage={schema_version:1,runtime_mode:"native_agent",agent_core:"jiuwen",turn_id:"no-usage"};
    messages.push({role:"assistant",message_id:messages.length+1,message_index:messages.length+1,status:"completed",message:[
      {type:"model_output",content:JSON.stringify({...noUsage,type:"model_output",sequence:1,block_id:"no-usage",content:"NO_USAGE_FINAL"})},
      {type:"run_terminal",content:JSON.stringify({...noUsage,type:"run_terminal",sequence:2,status:"completed",end_reason:"runner_answer",final_content:"NO_USAGE_FINAL",final_block_ids:["no-usage"],content:""})},
    ]});
    messages.push({role:"user",message_id:messages.length+1,message_index:messages.length+1,status:"completed",message:"Mixed Core task"});
    const childEnvelope={schema_version:1,runtime_mode:"native_agent",agent_core:"jiuwen",turn_id:"mixed-child",invocation_id:"mixed-child"};
    messages.push({role:"assistant",message_id:messages.length+1,message_index:messages.length+1,status:"completed",message:[
      {type:"model_output_thinking",content:"LEGACY_BEFORE_CHILD"},
      {type:"subagent_start",invocation_id:"mixed-child",content:JSON.stringify({invocation_id:"mixed-child",agent_name:"Native failing child",agent_id:99,task:"Child task"})},
      {type:"model_output",invocation_id:"mixed-child",content:JSON.stringify({...childEnvelope,type:"model_output",sequence:1,block_id:"mixed-partial",content:"CHILD_PARTIAL_FAILED"})},
      {type:"run_terminal",invocation_id:"mixed-child",content:JSON.stringify({...childEnvelope,type:"run_terminal",sequence:2,status:"failed",end_reason:"MODEL_STREAM_INCOMPLETE",final_content:"",final_block_ids:[],content:""})},
      {type:"subagent_end",invocation_id:"mixed-child",content:JSON.stringify({invocation_id:"mixed-child"})},
      {type:"final_answer",content:"CODE_PARENT_FINAL"},
    ]});
    fixture.draft.agent_core="smolagents";
    await page.reload();await verify();
    await openGroups(page.locator('[data-slot="aui_assistant-message-root"]'));
    for(const [partial,status] of [["PARTIAL_failed",label("chat.thread.failed")],
                                  ["PARTIAL_stopped",label("chat.thread.stopped")]]){
      const process=page.locator('[data-slot="aui_assistant-message-root"]').filter({hasText:partial}).first();
      await openGroups(process);
      await expect(process.getByText(partial,{exact:true})).toBeVisible();
      await expect(process.locator('[data-slot="aui_assistant-message-completion-indicator"]')).toHaveText(status);
    }
    await expect(page.getByText("LEGACY_ANSWER",{exact:true})).toBeVisible();
    const simpleMessage=messageFor("SIMPLE_FINAL");
    await expect(simpleMessage.locator(".aui-reasoning-root")).toHaveCount(0);
    await expect(simpleMessage.getByTestId("turn-metrics")).toContainText(label("chat.tokenUsage.unknown"));
    await expect(simpleMessage.getByText("SIMPLE_FINAL",{exact:true})).toHaveCount(1);
    const noUsageMessage=messageFor("NO_USAGE_FINAL");
    await expect(noUsageMessage.getByTestId("turn-metrics")).toHaveCount(0);
    await expect(noUsageMessage.locator(".aui-reasoning-root")).toHaveCount(0);
    await expect(page.getByText("CODE_PARENT_FINAL",{exact:true})).toBeVisible();
    const mixedTrigger=page.getByRole("button",{name:"1 subagent call",exact:true});
    if(await mixedTrigger.getAttribute("data-state")==="closed")await mixedTrigger.click();
    const childGroup=page.locator("[data-subagent-run-id]").filter({hasText:"Native failing child"});
    if(await childGroup.getByRole("button").first().getAttribute("data-state")==="closed")await childGroup.getByRole("button").first().click();
    await openGroups(childGroup);
    await expect(childGroup.getByText("CHILD_PARTIAL_FAILED",{exact:true})).toBeVisible();
    await expect(childGroup.getByText("执行失败",{exact:true}).first()).toBeVisible();
    await expect(childGroup.getByText("Completed",{exact:true})).toHaveCount(0);
    await page.screenshot({path:join(contract.caseDir,"runtime-output.png"),fullPage:true});
  });
  await contract.step(steps[2], async () => {
    const verifyFailure = async ({ code, reason, reference }: typeof diagnosticFailures[number]) => {
      const failureMessage = messageFor(reason);
      await expect(failureMessage.getByText(reason, { exact: true })).toBeVisible();
      await expect(failureMessage.getByText(`排查编号：${reference}`, { exact: true })).toBeVisible();
      await expect(failureMessage.getByText(code, { exact: true })).toHaveCount(0);
    };
    const send = page.getByRole("button", { name: "发送", exact: true });
    for (const failure of diagnosticFailures) {
      await page.getByRole("textbox").fill(`Test ${failure.reference}`);
      await send.click();
      await verifyFailure(failure);
    }
    await page.reload();
    for (const failure of diagnosticFailures) await verifyFailure(failure);
  });
  const assertions=contract.expectedIds("assertions");
  await contract.assertion(assertions[0],async()=>{expect(runs).toBe(1 + diagnosticFailures.length);expect(fixture.unexpectedWrites).toEqual([]);});
  await contract.assertion(assertions[1],async()=>{await expect(page.getByText("FINAL_ONCE",{exact:true})).toHaveCount(1);});
  await contract.assertion(assertions[2], async () => {
    for (const { reference } of diagnosticFailures) {
      await expect(page.getByText(`排查编号：${reference}`, { exact: true })).toHaveCount(1);
    }
  });
});
