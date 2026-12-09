# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Post-response context maintenance over the real HTTP/SSE model pipeline."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace

import pytest
from shared.model_service_profiles import resolved_profile_for_test
from smolagents.memory import ActionStep, TaskStep
from smolagents.monitoring import Timing

from nexent.core.agents.context import ContextItemInput, ContextManager, ContextManagerConfig
from nexent.core.agents.cores.smolagents.context import ManagedContextRuntime
from nexent.core.model_service.compatibility.legacy_chat_model import LegacyChatModel
from nexent.core.model_service.profiles.resolved_profile import ResolvedModelProfile
from nexent.core.models.capacity_budget import CapacityReservePolicy, ContextBudgetCalculator
from nexent.core.models.capacity_resolver import resolve_capacity


pytestmark = [pytest.mark.case_id("CONTEXT-POST-RESPONSE-D3-001"), pytest.mark.stage("D3")]


@pytest.mark.parametrize("old_input,old_reserve", [(2000, 1024), (9000, 512)])
@pytest.mark.parametrize("entrypoint", ["runtime", "agent", "agent_tools", "agent_deferred"])
def test_usage_calibrates_post_response_maintenance(old_input, old_reserve, entrypoint):
    requests, main_requests, summaries = [], [], []
    window = 100000 if entrypoint.startswith("agent") else 10000
    actual_input = window - 1000

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            is_summary = "Conversation content to summarize:" in json.dumps(requests[-1])
            (summaries if is_summary else main_requests).append(requests[-1])
            returned_text = "<final_answer>HELLO</final_answer>" if entrypoint.startswith("agent") else "HELLO"
            if entrypoint == "agent_tools" and len(main_requests) == 1 and not is_summary:
                returned_text = '<code>print("</code>")\nprint("TOOL_OK")</code>'
            if is_summary:
                returned_text = "COMPACT_VIEW"
            request_input = 20000 if entrypoint == "agent_tools" and len(main_requests) > 1 else actual_input
            chunk = {"id": "context-controlled", "model": "qwen3.5-plus", "choices": [
                {"index": 0, "delta": {"role": "assistant", "content": returned_text}, "finish_reason": "stop"}]}
            usage = {"id": "context-controlled", "choices": [], "usage": {
                "prompt_tokens": request_input, "completion_tokens": 5, "total_tokens": request_input + 5,
                "prompt_tokens_details": {"cached_tokens": 8000}}}
            body = ("data: " + json.dumps(chunk) + "\n\ndata: " + json.dumps(usage)
                    + "\n\ndata: [DONE]\n\n").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        data = resolved_profile_for_test(f"http://127.0.0.1:{server.server_port}/v1").model_dump(mode="json")
        data["capabilities"]["context"] = {"combined_window": window, "input_limit": old_input, "output_limit": 2048}
        data["context_configuration"]["output_reserve_tokens"] = old_reserve
        data["parameter_values"]["max_output_tokens"] = 4096
        model = LegacyChatModel.from_profile(ResolvedModelProfile.model_validate(data), "controlled-key")
        capacity = resolve_capacity(model_id="qwen3.5-plus", provider="alibaba", capability_profiles={},
            operator_overrides={"context_window_tokens": window, "max_output_tokens": 2048,
                                "max_input_tokens": old_input, "default_output_reserve_tokens": old_reserve})
        budget = ContextBudgetCalculator().calculate_context_budget(
            capacity_snapshot=capacity, reserve_policy=CapacityReservePolicy())
        assert budget.compaction_trigger_threshold_tokens == window * 9 // 10
        assert budget.compaction_target_tokens == window - 2 * min(window // 5, 20000)
        model.context_budget_snapshot = budget
        runtime = ManagedContextRuntime(ContextManager(ContextManagerConfig(
            context_window_tokens=window, effective_input_limit_tokens=window,
            compaction_trigger_threshold_tokens=budget.compaction_trigger_threshold_tokens,
            compaction_target_tokens=budget.compaction_target_tokens,
            policy_layers={"platform": {"processing_mode": "adaptive_compact"}})), items=[
                ContextItemInput(id="old-turn", type="conversation_turn", content={
                    "user_message": "evidence " * (10000 if entrypoint.startswith("agent") else 1000),
                    "assistant_final_answer": "OLD_ANSWER", "user_message_id": 1, "assistant_message_id": 2})])
        if entrypoint == "agent_deferred":
            from nexent.core.agents.cores.smolagents.core_agent import CoreAgent

            config = runtime.context_manager.config
            config.defer_completed_turn_compaction = True
            agent = CoreAgent(observer=model.observer, model=model, tools=[], name="context_policy",
                enable_protocol_repair_retry=True, max_steps=2, context_runtime=runtime)
            assert str(agent.run("Respond briefly")) == "HELLO"
            assert len(requests) == 1 and not summaries
            events = [json.loads(value) for value in model.observer.message_query]
            assert [json.loads(event["content"]) for event in events if event["type"] == "history_summary"] == [
                {"status": "deferred"},
            ]

            config.pending_history_summary_message_id = 2
            model.observer.message_query.clear()
            assert str(agent.run("NEXT_TURN_REQUEST")) == "HELLO"
            assert len(requests) == 3 and len(summaries) == 1
            assert requests[1] == summaries[0]
            assert "OLD_ANSWER" in json.dumps(summaries[0])
            assert "NEXT_TURN_REQUEST" not in json.dumps(summaries[0])
            assert "NEXT_TURN_REQUEST" in json.dumps(main_requests[-1])
            assert "COMPACT_VIEW" in json.dumps(main_requests[-1])
            events = [json.loads(value) for value in model.observer.message_query]
            cards = [json.loads(event["content"]) for event in events if event["type"] == "history_summary"]
            assert [card["status"] for card in cards] == ["compacting", "accepted", "deferred"]
            assert cards[0]["display_scope"] == cards[1]["display_scope"] == "turn_start"
            assert cards[1]["covered_through_message_id"] == 2
            return

        if entrypoint.startswith("agent"):
            from nexent.core.agents.cores.smolagents.core_agent import CoreAgent
            agent = CoreAgent(observer=model.observer, model=model, tools=[], name="context_policy",
                enable_protocol_repair_retry=True, max_steps=2, context_runtime=runtime)
            assert str(agent.run("Respond briefly")) == "HELLO"
            memory = agent.memory
            first_size = len(str(requests[0]["messages"]))
            after = runtime.context_manager.assemble_final_context(model=model, memory=memory,
                current_run_start_idx=0, run_context=runtime._run_context)
        else:
            memory = SimpleNamespace(steps=[TaskStep(task="Respond briefly")])
            first = runtime.prepare_step(model=model, memory=memory, current_run_start_idx=0)
            assert not runtime.context_manager._agent_history and not summaries
            first_size = len(str(first.messages))
            response = model.generate(first.messages)
            assert response.content == "HELLO" and response.token_usage.input_tokens == actual_input
            memory.steps.append(ActionStep(step_number=1, model_output="HELLO", model_output_message=response,
                timing=Timing(start_time=0)))
            response.nexent_context_accepted = True
            runtime.complete_step(model=model, memory=memory, current_run_start_idx=0, response=response)
            after = runtime.prepare_step(model=model, memory=memory, current_run_start_idx=0)
        assert runtime.context_manager._agent_triggered
        assert runtime.context_manager._agent_history.content["summary"]["markdown"] == "COMPACT_VIEW"
        assert len(summaries) == (2 if entrypoint.startswith("agent") else 1)
        assert runtime.usage_baseline.actual_input_tokens == (20000 if entrypoint == "agent_tools" else None)
        assert len(str(after.messages)) < first_size
        model.generate(after.messages)
        if entrypoint == "runtime":
            checkpoint = runtime.finish_run(model=model, memory=memory, current_run_start_idx=0, final_output="HELLO")
        else:
            events = [json.loads(value) for value in model.observer.message_query]
            checkpoint = next(json.loads(value["content"]) for value in events
                              if value.get("type") == "history_summary"
                              and "current_completed_turn" in value.get("content", ""))
        assert checkpoint["coverage_scope"] == "current_completed_turn"
        assert checkpoint["history_tail_message_id"] == 2
        assert "covered_through_message_id" not in checkpoint
        assert len(requests) == (5 if entrypoint == "agent_tools" else 4)
        assert len(summaries) == 2
        completion_material = str(summaries[-1]["messages"])
        assert "completed_turn_tail" not in completion_material
        assert "HELLO" in completion_material
        assert summaries[-1]["messages"][-1]["role"] == "user"
        assert "<completed_action_history" not in completion_material
        if entrypoint == "agent_tools":
            assert [request["stop"] for request in main_requests[:2]] == [["<RESULT>"]] * 2
            results = [message for message in main_requests[1]["messages"]
                       if message["role"] == "user" and "<RESULT>" in str(message["content"])]
            assert results and "&lt;/code&gt;\nTOOL_OK" in str(results[-1]["content"]).replace("\\n", "\n")
            assert "TOOL_OK" in completion_material and "<RESULT>" in completion_material
            assert len(str(main_requests[1]["messages"])) < len(str(main_requests[0]["messages"]))
        for body in requests:
            assert not {"max_tokens", "max_completion_tokens", "max_output_tokens"}.intersection(body)
        wire_text = "\n".join(
            message["content"] if isinstance(message.get("content"), str)
            else "".join(part.get("text", "") for part in message.get("content", []) if isinstance(part, dict))
            for message in requests[0]["messages"])
        assert memory.steps[0].task.startswith("Respond briefly")
        assert memory.steps[0].task in wire_text
        assert "HELLO" in memory.steps[-1].model_output
        assert runtime.finalize_evidence(status="success").model_call_count == (2 if entrypoint == "agent_tools" else 1 if entrypoint == "agent" else 2)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        assert not thread.is_alive()


@pytest.mark.parametrize("overflow_error", [
    None,
    {"code": "InvalidParameter",
     "message": "Input exceeds the context limit (1048568 tokens). Please shorten the input."},
    {"message": "number of input tokens (41291) has exceeded max_seq_len (32768) limit."},
], ids=["stream-length", "context-limit", "max-seq-len"])
def test_provider_overflow_splits_the_summary_and_resends_once(overflow_error):
    bodies = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            bodies.append(body)
            count = len(bodies)
            if count == 1 and overflow_error is None:
                stop = {"id": "controlled", "choices": [{"index": 0, "delta": {}, "finish_reason": "length",
                         "finish_details": {"code": "context_length_exceeded"}}]}
                response = "data: " + json.dumps(stop) + "\n\ndata: [DONE]\n\n"
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
            elif count < 3:
                response = json.dumps({"error": overflow_error or {"code": "context_length_exceeded"}})
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
            else:
                text = {3: "first", 4: "second", 5: "MERGED_SUMMARY", 6: "FINAL_ANSWER", 7: "NEXT_ANSWER"}[count]
                chunk = {"id": "controlled", "choices": [{"index": 0, "delta": {"content": text},
                                                           "finish_reason": "stop"}]}
                response = "data: " + json.dumps(chunk) + "\n\ndata: [DONE]\n\n"
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
            payload = response.encode()
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        profile = resolved_profile_for_test(f"http://127.0.0.1:{server.server_port}/v1")
        model = LegacyChatModel.from_profile(profile, "controlled-key")
        statuses = []
        manager = ContextManager(ContextManagerConfig(
            defer_completed_turn_compaction=True, history_summary_status_sink=statuses.append,
            policy_layers={"platform": {"processing_mode": "adaptive_compact"}}))
        runtime = ManagedContextRuntime(manager, items=[ContextItemInput(
            id="old-turn", type="conversation_turn", content={
                "user_message": "OLD_USER " * 500, "assistant_final_answer": "OLD_ANSWER",
                "user_message_id": 1, "assistant_message_id": 2,
            },
        )])
        memory = SimpleNamespace(steps=[TaskStep(task="CURRENT_TASK")])
        runtime.prepare_run(memory=memory, fallback_system_prompt="FIXED_POLICY")
        prepared = runtime.prepare_step(model=model, memory=memory, current_run_start_idx=0)
        response = model.generate(prepared.messages)

        assert response.content == "FINAL_ANSWER" and len(bodies) == 6
        assert [event["status"] for event in statuses] == ["compacting", "ready"]
        assert "OLD_USER" in json.dumps(bodies[2]) and "OLD_ANSWER" in json.dumps(bodies[3])
        assert "first" in str(bodies[4]["messages"][1]["content"])
        assert "second" in str(bodies[4]["messages"][1:-1])
        for body in bodies[1:5]:
            assert body["messages"][-1]["role"] == "user"
            assert "completed_action_history" not in json.dumps(body)
        final = json.dumps(bodies[-1])
        assert all(value in final for value in ("MERGED_SUMMARY", "CURRENT_TASK", "FIXED_POLICY"))
        assert "OLD_USER" not in final and manager._agent_history is None
        response.nexent_context_accepted = True
        runtime.complete_step(model=model, memory=memory, current_run_start_idx=0, response=response)
        assert manager._agent_history.content["summary"]["markdown"] == "MERGED_SUMMARY"
        assert [event["status"] for event in statuses] == ["compacting", "ready", "accepted"]
        candidate = statuses[-1]
        assert candidate["covered_through_message_id"] == 2
        assert candidate["persist_status"] == "not_configured"
        assert candidate["trigger"] == "provider_overflow_recovery"

        # Management's separate projection test saves this checkpoint. Exercise
        # the actual model request made after the saved prefix has been restored.
        next_turn = ManagedContextRuntime(ContextManager(manager.config), items=[
            ContextItemInput(id="persisted:1", type="history_summary",
                content={"unit_id": 1, "summary": candidate["summary"], "covered_through_message_id": 2}),
            ContextItemInput(id="prior-turn", type="conversation_turn", content={
                "user_message": "CURRENT_TASK", "assistant_final_answer": "FINAL_ANSWER",
                "user_message_id": 3, "assistant_message_id": 4,
            }),
        ])
        followup = SimpleNamespace(steps=[TaskStep(task="FOLLOWUP_ONLY")])
        next_turn.prepare_run(memory=followup, fallback_system_prompt="FIXED_POLICY")
        prepared = next_turn.prepare_step(model=model, memory=followup, current_run_start_idx=0)
        assert model.generate(prepared.messages).content == "NEXT_ANSWER"
        assert len(bodies) == 7
        next_request = json.dumps(bodies[-1])
        assert all(value in next_request for value in ("MERGED_SUMMARY", "CURRENT_TASK", "FINAL_ANSWER", "FOLLOWUP_ONLY"))
        assert "OLD_USER" not in next_request
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        assert not thread.is_alive()


@pytest.mark.parametrize("unexpected_call", [False, True])
def test_jiuwen_native_summary_sends_only_paired_history_to_provider(unexpected_call):
    from nexent.core.agents.context.maintenance import summarize_history
    from nexent.core.agents.cores.jiuwen.context import SummaryModel
    from nexent.core.agents.cores.jiuwen.model import JiuwenServiceModel
    from nexent.core.concurrency import RunCancellationScope

    sent = []
    output = "native output αβ " * 60
    call = {"id": "prior-call", "type": "function", "function": {"name": "lookup", "arguments": '{"n":1}'}}
    messages = [
        {"role": "assistant", "content": None, "tool_calls": [call]},
        {"role": "tool", "tool_call_id": call["id"], "content": output},
    ]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            sent.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            reply = {"role": "assistant", "content": "summary"}
            reason = "stop"
            if unexpected_call:
                reply.update(content=None, tool_calls=[{**call, "id": "unexpected-new-call"}])
                reason = "tool_calls"
            if len(sent) == 1 and not unexpected_call:
                status = 400
                response = {"error": {"code": "context_length_exceeded"}}
            else:
                status = 200
                response = {"choices": [{"index": 0, "message": reply, "finish_reason": reason}]}
            payload = json.dumps(response).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        profile = resolved_profile_for_test(f"http://127.0.0.1:{server.server_port}/v1")
        client = LegacyChatModel.from_profile(profile, "controlled-key")
        model = SummaryModel(JiuwenServiceModel(client.service, profile, RunCancellationScope()))
        summary, attempts = summarize_history(ContextManager(), messages, model, lambda: False)
        assert summary == (None if unexpected_call else "summary")
        assert attempts == len(sent) == (1 if unexpected_call else 4)
        bodies = sent if unexpected_call else sent[:3]
        outcomes = []
        for body in bodies:
            assert not {"tools", "tool_choice", "parallel_tool_calls"}.intersection(body)
            request_messages = body["messages"]
            assert request_messages[1]["role"] == "assistant" and request_messages[1]["tool_calls"] == [call]
            assert request_messages[2]["role"] == "tool" and request_messages[2]["tool_call_id"] == call["id"]
            assert call["id"] not in request_messages[-1]["content"]
            assert request_messages[-1]["role"] == "user"
            assert "completed_action_history" not in json.dumps(request_messages)
            outcomes.append(request_messages[2]["content"])
        assert outcomes[0] == output
        if not unexpected_call:
            assert "".join(outcomes[1:]) == output
            assert all(message["role"] != "tool" for message in sent[-1]["messages"])
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        assert not thread.is_alive()
