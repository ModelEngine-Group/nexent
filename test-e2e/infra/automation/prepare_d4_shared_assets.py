# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Prepare stable, non-secret D4 assets through current Nexent APIs.

This is an asset bootstrap, not a test executor.  It creates the external state
that fixed Playwright journeys need and writes only display names/version names
to a local shell environment file.  Product credentials remain in secrets.env.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shlex
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

from d3.assets import configured_model, model_id, model_request
from shared.asset_registry import register_asset, resolve_asset, mark_asset_state
from shared.auth import sign_in
from shared.config import test_root
from shared.http import assert_status, client
from shared.model_catalog import load_model_catalog


def _data(response):
    body = response.json()
    return body.get("data") if isinstance(body, dict) else body


def _runtime_agent_name(display_name: str) -> str:
    return display_name.lower().replace(" ", "_")


def _voice_display_name(rows, preferred, expected_name, model_type, payload):
    """Keep matching records; never overwrite an occupied model display name."""
    def compatible(row):
        return (str(row.get("model_type") or "").lower() == model_type
                and str(row.get("model_name") or row.get("name") or "") == expected_name)

    occupied = [row for row in rows if str(row.get("display_name") or "") == preferred]
    if not occupied or (len(occupied) == 1 and compatible(occupied[0])):
        return preferred
    # A stable, non-secret namespace permits reuse across runs after a model
    # configuration change, without deleting another model or editing config.
    identity = json.dumps([model_type, expected_name, payload.get("model_factory"),
                           payload.get("base_url")], ensure_ascii=True)
    suffix = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:10]
    alternate = f"{preferred}-{suffix}"
    collisions = [row for row in rows if str(row.get("display_name") or "") == alternate]
    if collisions and (len(collisions) != 1 or not compatible(collisions[0])):
        raise AssertionError("voice fixture namespace is occupied by an incompatible model")
    return alternate


async def _create_agent(
    identity,
    *,
    prefix: str,
    model_type: str,
    enabled_tool_ids: list[int] | None = None,
    related_agent_ids: list[int] | None = None,
    allow_chat_metadata: bool = False,
    prompt: str | None = None,
    model_id_override: int | None = None,
    max_steps: int = 5,
) -> tuple[int, str, str]:
    token = uuid4().hex[:10]
    display_name = f"{prefix} {token}"
    variable_name = _runtime_agent_name(display_name)
    payload = {
        "name": variable_name,
        "display_name": display_name,
        "description": "Daily fixed Playwright shared asset",
        "author": "Nexent Test Suite",
        "business_description": "Prepared by the local D1-D5 asset bootstrap",
        "max_steps": max_steps,
        "provide_run_summary": False,
        "model_ids": [model_id_override or await model_id(model_type, identity)],
        "enabled_tool_ids": enabled_tool_ids or [],
        "enabled_skill_ids": [],
        "enabled": True,
        "version_no": 0,
        "allow_chat_metadata": allow_chat_metadata,
        "is_a2a": False,
        "related_agent_ids": related_agent_ids or [],
        "prompt": prompt or "Complete the assigned task accurately and preserve requested markers.",
    }
    # Current Nexent creates the draft through POST /agent/update when
    # agent_id is absent and returns the allocated ID in that response.
    # Register cleanup only after creation succeeds; the old GET-ID endpoint
    # no longer exists and cannot reserve an Agent for us.
    agent_id = None
    try:
        async with client("config", token=identity.access_token) as api:
            created = await api.post("/agent/update", json=payload)
            assert_status(created, 200)
            body = created.json()
            agent_id = int(body["agent_id"])
            register_asset('d4_owned_agents',str(agent_id),agent_id,owner_case_id='D4-PREP',cleanup={
                'service':'config','identity':identity.id,'method':'DELETE','path':'/agent',
                'json':{'agent_id':agent_id},'allowed_statuses':[200,404]})
            released = await api.put(f"/agent/clear_new/{agent_id}")
            assert_status(released, 200)
            published = await api.post(
                f"/agent/{agent_id}/publish",
                json={"version_name": "daily-baseline", "release_note": "D4 shared test asset"},
            )
            assert_status(published, 200)
            read_back = await api.post(
                "/agent/search_info", json={"agent_id": agent_id, "version_no": 0}
            )
            assert_status(read_back, 200)
            persisted = read_back.json().get("data") or read_back.json()
            if not str(persisted.get("author") or "").strip():
                raise AssertionError(
                    f"D4 shared Agent {agent_id} has no persisted author; Debug form validation would block"
                )
    except BaseException:
        if agent_id is not None:
            try:
                async with client("config", token=identity.access_token) as api:
                    removed=await api.request("DELETE", "/agent", json={"agent_id": agent_id})
                if removed.status_code in (200,404):
                    mark_asset_state('d4_owned_agents',str(agent_id),'DELETED')
            except Exception:
                # Preserve the original creation/publish failure. The
                # registered cleanup action remains available at case exit.
                pass
        raise
    return agent_id, display_name, "daily-baseline"


async def _ensure_controlled_mcp_service(identity) -> tuple[int, str]:
    """Create the batch-local MCP service when D4 runs without D2/D3.

    A complete Daily normally registers this service while exercising CTR-028.
    A D4-only run must not depend on a previous stage result, so the D4 asset
    bootstrap owns an equivalent run-scoped service and cleanup record.
    """
    existing_id = resolve_asset("mcp", "service_id", required=False)
    existing_name = resolve_asset("mcp", "service_name", required=False)
    if existing_id is not None and existing_name:
        return int(existing_id), str(existing_name)

    server_url = os.getenv("NEXENT_TEST_MCP_URL", "").strip()
    if not server_url:
        raise RuntimeError("NEXENT_TEST_MCP_URL is required for D4 controlled MCP preparation")
    service_name = f"d4-prep-mcp-{uuid4().hex[:10]}"
    async with client("config", token=identity.access_token) as api:
        created = await api.post("/mcp/add", json={
            "name": service_name,
            "server_url": server_url,
            "description": "D4 controlled MCP shared asset",
            "source": "local",
            "tags": ["automation", "d4"],
            "enabled": True,
            "ingroup_permission": "PRIVATE",
            "shared_fields": {"server_url": False, "authorization_token": False},
            "skip_health_check": False,
        })
        assert_status(created, 200)
        service_id = created.json().get("mcp_id")
        if type(service_id) is not int or service_id <= 0:
            raise AssertionError("MCP creation returned no valid mcp_id")
        # Keep cleanup independent of the shared alias: retrying preparation
        # must not overwrite the previous attempt's deletion record.
        register_asset("d4_owned_mcp", str(service_id), service_id, owner_case_id="D4-PREP", cleanup={
            "service": "config", "identity": identity.id, "method": "DELETE",
            "path": f"/mcp/{service_id}", "allowed_statuses": [200, 404],
        })
        listed = await api.get("/mcp/list")
        assert_status(listed, 200)
        records = listed.json().get("remote_mcp_server_list") or []
        record = next(
            (item for item in records
             if (item.get("remote_mcp_server_name") or item.get("name")) == service_name),
            None,
        )
        if not record:
            raise AssertionError(f"created D4 MCP service {service_name!r} was not returned by /mcp/list")
        if record.get("mcp_id") != service_id:
            raise AssertionError("MCP list does not match the created service ID")
        refreshed = await api.post("/mcp/refresh-tools", params={"mcp_id": service_id})
        assert_status(refreshed, 200)
        scanned = await api.get("/tool/scan_tool")
        assert_status(scanned, 200)
        register_asset("mcp", "service_name", service_name, owner_case_id="D4-PREP")
        register_asset("mcp", "service_id", service_id, owner_case_id="D4-PREP")

    return service_id, service_name


async def _controlled_tool_id(identity, origin_name: str) -> int:
    """Resolve one tool exposed by the batch-local controlled MCP service."""
    service_id, service_name = await _ensure_controlled_mcp_service(identity)
    async with client("config", token=identity.access_token) as api:
        response = await api.get("/tool/list")
    assert_status(response, 200)
    body = response.json()
    rows = body if isinstance(body, list) else body.get("data") or body.get("tools") or []
    matches = [
        row for row in rows
        if row.get("source") == "mcp"
        and row.get("origin_name") == origin_name
        and row.get("usage") == service_name
    ]
    if len(matches) != 1:
        raise AssertionError(
            f"expected exactly one controlled MCP tool {origin_name!r} "
            f"for service {service_name!r} (id={service_id}), found {len(matches)}"
        )
    return int(matches[0].get("tool_id") or matches[0]["id"])


def _register_agent(role: str, agent_id: int, display_name: str) -> None:
    owner = "D4-PREP"
    register_asset(
        "agents", f"{role}_id", agent_id, owner_case_id=owner,
    )
    register_asset("agents", f"{role}_display_name", display_name, owner_case_id=owner)


async def _resolve_multimodal_chat_model(identity) -> tuple[int, str]:
    """Resolve the configured VLM name to the real chat-model record.

    Nexent Agents execute chat models from the LLM registry.  Creating a
    second VLM-typed record with a prefixed display name makes the runtime try
    to load that prefix as a model identifier.  The configured model name must
    therefore remain exact (for example, qwen3.7-plus).
    """
    configured = configured_model("vlm")
    expected_name = str(
        configured.get("preferred_model")
        or configured.get("model")
        or configured.get("model_name")
        or ""
    ).split(",")[0].strip()
    async with client("config", token=identity.access_token) as api:
        listed = await api.get("/model/list")
        assert_status(listed, 200)
        rows = listed.json().get("data") or []
        # Remove only the exact legacy record created by the old D4 bootstrap.
        legacy_display = f"d4-vlm-{expected_name}"
        legacy = [
            row for row in rows
            if str(row.get("model_type") or "").lower() == "vlm"
            and str(row.get("model_name") or row.get("name") or "") == expected_name
            and str(row.get("display_name") or "") == legacy_display
        ]
        for _ in legacy:
            deleted = await api.post(f"/model/delete?display_name={legacy_display}")
            assert_status(deleted, 200)
        if legacy:
            listed = await api.get("/model/list")
            assert_status(listed, 200)
            rows = listed.json().get("data") or []
        matches = [
            row for row in rows
            if str(row.get("model_type") or "").lower() == "llm"
            and str(row.get("model_name") or row.get("name") or "") == expected_name
            and str(row.get("display_name") or "") == expected_name
        ]
        created_here = not matches
        if created_here:
            # The configured VLM is consumed by Agent chat as an LLM record.
            # Bootstrap it through the public API instead of treating an empty
            # database lookup as a dependency failure.
            payload = model_request("vlm", display_name=expected_name)
            payload["model_name"] = expected_name
            payload["model_type"] = "llm"
            created = await api.post("/model/create", json=payload)
            assert_status(created, 200)
            listed = await api.get("/model/list")
            assert_status(listed, 200)
            rows = listed.json().get("data") or []
            matches = [
                row for row in rows
                if str(row.get("model_type") or "").lower() == "llm"
                and str(row.get("model_name") or row.get("name") or "") == expected_name
                and str(row.get("display_name") or "") == expected_name
            ]
        if len(matches) != 1:
            raise AssertionError(f"expected one exact API-managed chat model {expected_name!r}, found {len(matches)}")
        if created_here:
            from shared.model_health import ensure_model_health
            await ensure_model_health(identity, configured, matches[0], force=True)
        return int(matches[0].get("model_id") or matches[0]["id"]), expected_name


async def _ensure_voice_config(identity, model_type: str) -> None:
    """Create and select the exact voice model declared in models.yaml."""
    configured = configured_model(model_type)
    expected_name = str(configured.get("model") or configured.get("model_name") or "").split(",")[0].strip()
    display_name = expected_name if model_type == "stt" else str(configured.get("id") or "daily-tts")
    payload = model_request(model_type, display_name=display_name)
    async with client("config", token=identity.access_token) as api:
        listed = await api.get("/model/list")
        assert_status(listed, 200)
        rows = listed.json().get("data") or []
        display_name = _voice_display_name(rows, display_name, expected_name, model_type, payload)
        payload["display_name"] = display_name
        matches = [
            row for row in rows
            if str(row.get("model_type") or "").lower() == model_type
            and str(row.get("model_name") or row.get("name") or "") == expected_name
            and str(row.get("display_name") or "") == display_name
        ]
        created_here = not matches
        if created_here:
            created = await api.post("/model/create", json=payload)
            assert_status(created, 200)
            listed = await api.get("/model/list")
            assert_status(listed, 200)
            rows = listed.json().get("data") or []
            matches = [
                row for row in rows
                if str(row.get("model_type") or "").lower() == model_type
                and str(row.get("model_name") or row.get("name") or "") == expected_name
                and str(row.get("display_name") or "") == display_name
            ]
        if len(matches) != 1:
            raise AssertionError(f"expected one exact {model_type} model {expected_name!r}, found {len(matches)}")
        model_row = matches[0]
        # Rotate credentials only for the exact configured voice record. Never
        # overwrite a conflicting display name or another model capability.
        updated = await api.post('/model/update', params={'display_name': display_name}, json={
            'api_key': payload['api_key'], 'base_url': payload['base_url'],
            'model_appid': payload.get('model_appid'), 'access_token': payload.get('access_token')})
        assert_status(updated, 200)
        if created_here:
            # This is initial asset activation, not a repeated Provider gate.
            activated = await api.post('/model/healthcheck', params={
                'display_name': display_name, 'model_type': model_type})
            assert_status(activated, 200)
            assert (activated.json().get('data') or {}).get('connectivity') is True, 'New voice model activation failed'
        loaded = await api.get("/config/load_config")
        assert_status(loaded, 200)
        backend_config = loaded.json().get("config") or {}
        raw_app = backend_config.get("app") or {}
        raw_icon = raw_app.get("icon") or {}
        product_config = {
            "app": {
                "appName": raw_app.get("name") or "",
                "appDescription": raw_app.get("description") or "",
                "iconType": raw_icon.get("type") or "preset",
                "iconKey": raw_icon.get("iconKey") or "search",
                "customIconUrl": raw_icon.get("customUrl"),
                "avatarUri": raw_icon.get("avatarUri"),
                "modelEngineEnabled": raw_app.get("modelEngineEnabled", False),
                "datamateUrl": raw_app.get("datamateUrl"),
            },
            "models": {},
        }
        raw_models = backend_config.get("models") or {}
        for key in ("llm", "embedding", "multiEmbedding", "rerank", "vlm", "vlm2", "vlm3", "vlm4", "stt", "tts"):
            raw = raw_models.get(key) or {}
            entry = {
                "id": raw.get("id") or 0,
                "modelName": raw.get("name") or "",
                "displayName": raw.get("displayName") or "",
                "apiConfig": raw.get("apiConfig") or {"apiKey": "", "modelUrl": ""},
            }
            if key in {"embedding", "multiEmbedding"}:
                entry["dimension"] = raw.get("dimension") or 0
            if key in {"stt", "tts"}:
                entry.update({
                    "modelFactory": raw.get("modelFactory") or "",
                    "modelAppid": raw.get("modelAppid") or "",
                    "accessToken": raw.get("accessToken") or "",
                })
            product_config["models"][key] = entry
        product_config["models"][model_type] = {
            "id": int(model_row.get("model_id") or model_row.get("id") or 0),
            "modelName": expected_name,
            "displayName": display_name,
            "apiConfig": {
                "apiKey": payload["api_key"],
                "modelUrl": payload["base_url"],
            },
            "modelFactory": payload["model_factory"],
            "modelAppid": payload.get("model_appid") or "",
            "accessToken": payload.get("access_token") or "",
        }
        saved = await api.post("/config/save_config", json=product_config)
        assert_status(saved, 200)
        from shared.case_evidence import write_case_evidence
        write_case_evidence(f'voice-{model_type}-configured-health', {
            'model_type': model_type, 'model_name': expected_name,
            'display_name': display_name, 'provider': payload['model_factory'],
            'base_url': payload['base_url'], 'temporary_health_connected': True,
            'saved_health_connected': True, 'selection_saved': True,
        })


async def _ensure_stt_config(identity) -> None:
    await _ensure_voice_config(identity, "stt")


async def _ensure_tts_config(identity) -> None:
    await _ensure_voice_config(identity, "tts")



async def prepare_vlm(identity) -> dict:
    multimodal_model_id, multimodal_model_name = await _resolve_multimodal_chat_model(identity)
    vlm_agent_id, vlm_agent, _ = await _create_agent(
        identity, prefix="D4 VLM Agent", model_type="llm",
        model_id_override=multimodal_model_id,
    )
    _register_agent("d4_vlm", vlm_agent_id, vlm_agent)
    return {"NEXENT_TEST_VLM_AGENT": vlm_agent, "NEXENT_TEST_VLM_MODEL": multimodal_model_name}


async def prepare_stt(identity) -> dict:
    wav = Path(os.environ.get("NEXENT_TEST_STT_WAV") or test_root() / "assets/audio/stt_zh_number.wav").resolve()
    if not wav.is_file() or wav.stat().st_size == 0:
        raise ValueError("STT preparation requires the configured non-empty WAV fixture")
    browser_audio = os.environ.get("NEXENT_TEST_BROWSER_FAKE_AUDIO")
    if browser_audio and Path(browser_audio).resolve() != wav:
        raise ValueError("Browser fake audio must match the configured STT WAV fixture")
    stt_ready = True
    stt_failure = ""
    try:
        await _ensure_stt_config(identity)
    except Exception as exc:
        stt_ready = False
        stt_failure = f"{type(exc).__name__}: {exc}"
    return {
        "NEXENT_TEST_STT_READY": "1" if stt_ready else "0",
        "NEXENT_TEST_STT_FAILURE": stt_failure,
        "NEXENT_TEST_STT_WAV": wav.as_posix(),
        "NEXENT_TEST_BROWSER_FAKE_AUDIO": wav.as_posix(),
    }


async def _prepare_llm_name(identity, role: str) -> int:
    model = await model_id("llm", identity)
    rows, _, _ = await load_model_catalog(identity)
    name = next((row.get("display_name") for row in rows
                 if str(row.get("model_id") or row.get("id")) == str(model)), None)
    if not name:
        raise AssertionError(f"The configured {role} model has no visible catalog name")
    register_asset("models", f"{role}_model_display_name", name, owner_case_id="D4-PREP")
    return model


async def prepare_chat(identity) -> dict:
    model = await _prepare_llm_name(identity, "d4_chat")
    chat_agent_id, chat_agent, _ = await _create_agent(
        identity, prefix="D4 Chat Agent", model_type="llm", model_id_override=model,
    )
    _register_agent("d4_chat", chat_agent_id, chat_agent)

    return {"NEXENT_TEST_CHAT_AGENT": chat_agent}


async def prepare_planning_chat(identity) -> dict:
    """Publish a disposable Agent with enough turns for the full Planning journey."""
    model = await _prepare_llm_name(identity, "d4_chat")
    checkpoint = await _controlled_tool_id(identity, "planning_stop_checkpoint")
    agent_id, display_name, _ = await _create_agent(
        identity, prefix="D4 Planning Agent", model_type="llm", model_id_override=model,
        enabled_tool_ids=[checkpoint], max_steps=20,
        prompt=(
            "Complete the assigned task accurately and preserve requested markers. "
            "When expressing a plan creation or structural revision as a Python action, use one "
            "direct create_plan or update_plan call with literal arguments in its own code block. "
            "Do not assign the result, print it, or combine it with another action. "
            "Run each progress update and checkpoint in a separate action."
        ),
    )
    async with client("config", token=identity.access_token) as api:
        response = await api.post("/agent/search_info", json={"agent_id": agent_id, "version_no": 0})
    assert_status(response, 200)
    saved = response.json().get("data") or response.json()
    if int(saved.get("agent_id") or saved.get("id") or 0) != agent_id or saved.get("max_steps") != 20:
        raise AssertionError("Owned Planning Agent did not retain its execution budget")
    _register_agent("d4_chat", agent_id, display_name)
    return {"NEXENT_TEST_CHAT_AGENT": display_name}


async def prepare_tool_chat(identity) -> dict:
    get_test_code_id = await _controlled_tool_id(identity, "get_test_code")
    model = await _prepare_llm_name(identity, "d4_tool_chat")
    tool_chat_id, tool_chat_name, _ = await _create_agent(
        identity, prefix="D4 Tool Chat Agent", model_type="llm",
        model_id_override=model,
        enabled_tool_ids=[get_test_code_id],
        prompt=(
            "When the user explicitly requests get_test_code, call that exact tool and "
            "return its result verbatim. Do not substitute another tool."
        ),
    )
    _register_agent("d4_tool_chat", tool_chat_id, tool_chat_name)
    return {"NEXENT_TEST_TOOL_CHAT_AGENT": tool_chat_name}


async def prepare_file_chat(identity) -> dict:
    """Own an attachment-capable Agent without changing the plain chat anchor."""
    async with client('config', token=identity.access_token) as api:
        response = await api.get('/tool/list')
    assert_status(response, 200)
    body = response.json()
    rows = body if isinstance(body, list) else body.get('data') or body.get('tools') or []
    matches = [row for row in rows if row.get('source') == 'local'
               and row.get('origin_name') == 'analyze_text_file']
    if len(matches) != 1:
        raise AssertionError('attachment test requires exactly one local analyze_text_file tool')
    tool_id = int(matches[0].get('tool_id') or matches[0]['id'])
    agent_id, name, _ = await _create_agent(
        identity, prefix='D4 File Agent', model_type='llm', enabled_tool_ids=[tool_id],
        prompt='Use analyze_text_file to read attached documents before answering. Preserve requested markers.',
    )
    _register_agent('d4_file', agent_id, name)
    return {'NEXENT_TEST_FILE_AGENT': name}


async def prepare_multi(identity) -> dict:
    always_fail_id = await _controlled_tool_id(identity, "always_fail")
    parent_model_id = await _prepare_llm_name(identity, "d4_multi")
    child_a_id, child_a_name, _ = await _create_agent(
        identity, prefix="D4 Multi Child A", model_type="llm",
        prompt="Complete every delegated task and include CHILD_A_OK in the result.",
    )
    _register_agent("d4_multi_child_a", child_a_id, child_a_name)
    register_asset("agents", "d4_multi_child_a_runtime_name", _runtime_agent_name(child_a_name), owner_case_id="D4-PREP")
    child_b_id, child_b_name, _ = await _create_agent(
        identity, prefix="D4 Multi Child B", model_type="llm",
        enabled_tool_ids=[always_fail_id],
        prompt=(
            "Complete delegated tasks and include CHILD_B_OK. When the task explicitly "
            "requests a controlled failure, call always_fail and report its error verbatim."
        ),
    )
    _register_agent("d4_multi_child_b", child_b_id, child_b_name)
    register_asset("agents", "d4_multi_child_b_runtime_name", _runtime_agent_name(child_b_name), owner_case_id="D4-PREP")
    multi_id, multi_name, _ = await _create_agent(
        identity, prefix="D4 Multi Parent", model_type="llm",
        model_id_override=parent_model_id,
        related_agent_ids=[child_a_id, child_b_id],
        prompt=(
            "For every request, delegate one concrete subtask to each of the two configured "
            "related agents, wait for both, then summarize both results and preserve the "
            "exact marker requested by the user."
        ),
    )
    _register_agent("d4_multi", multi_id, multi_name)
    return {"NEXENT_TEST_MULTI_AGENT": multi_name, "NEXENT_TEST_MULTI_CHILD_A": child_a_name, "NEXENT_TEST_MULTI_CHILD_B": child_b_name}


async def prepare_scope(identity) -> dict:
    require_metadata_id = await _controlled_tool_id(identity, "require_metadata")
    model = await _prepare_llm_name(identity, "d4_scope")
    async with client("config", token=identity.access_token) as api:
        response = await api.get("/tool/list")
    assert_status(response, 200)
    rows = response.json()
    matches = [row for row in rows
               if row.get("origin_name") == "knowledge_base_search" and row.get("source") != "mcp"]
    if len(matches) != 1:
        raise AssertionError("scope Agent requires exactly one built-in knowledge_base_search tool")
    retrieval_id = int(matches[0].get("tool_id") or matches[0]["id"])
    scope_id, scope_name, _ = await _create_agent(
        identity, prefix="D4 Scope Agent", model_type="llm",
        model_id_override=model,
        enabled_tool_ids=[require_metadata_id, retrieval_id], allow_chat_metadata=True,
    )
    async with client("config", token=identity.access_token) as api:
        read_back = await api.post("/agent/search_info", json={"agent_id": scope_id, "version_no": 0})
    assert_status(read_back, 200)
    body = read_back.json().get("data") or read_back.json()
    persisted = {int(tool["tool_id"]) for tool in body.get("tools", [])}
    if not {require_metadata_id, retrieval_id}.issubset(persisted):
        raise AssertionError("scope Agent did not persist both metadata and retrieval tool bindings")
    _register_agent("d4_scope", scope_id, scope_name)

    return {"NEXENT_TEST_SCOPE_AGENT": scope_name}


async def prepare_evaluation(identity) -> dict:
    eval_agent_id, eval_agent, eval_version = await _create_agent(
        identity, prefix="D4 Eval Agent", model_type="llm"
    )
    _register_agent("d4_eval", eval_agent_id, eval_agent)
    set_name = f"D4 Eval Set {uuid4().hex[:10]}"
    evaluator_name = f"D4 Deterministic Evaluator {uuid4().hex[:10]}"
    async with client("config", token=identity.access_token) as api:
        created_set = await api.post(
            "/evaluation-sets", json={"name": set_name, "description": "D4 shared one-case set"}
        )
        assert_status(created_set, 200)
        set_body = _data(created_set) or {}
        set_id = int(set_body.get("evaluation_set_id") or set_body.get("id"))
        register_asset(
            "evaluation", "d4_set_id", set_id, owner_case_id="D4-PREP",
            cleanup={
                "service": "config", "identity": "tenant_a_admin", "method": "DELETE",
                "path": f"/evaluation-sets/{set_id}", "allowed_statuses": [200, 404],
            },
        )
        seeded = await api.post(
            f"/evaluation-sets/{set_id}/cases",
            json={
                "inputs": {"query": "Only reply NX-EVAL-92831"},
                "label": {"answer": "NX-EVAL-92831"},
                "session_id": "d4-shared",
                "turn_order": 1,
            },
        )
        assert_status(seeded, 200)
        evaluator = await api.post(
            "/evaluators",
            json={
                "name": evaluator_name,
                "description": "Deterministic D4 shared evaluator",
                "evaluator_type": "code",
                "code": "def evaluate(query, expected, actual, runtime_events, **kwargs):\n    return {'score': 1.0 if expected in actual else 0.0, 'reason': 'marker comparison'}",
                "score_range_min": 0,
                "score_range_max": 1,
                "pass_threshold": 0.8,
                "input_fields": [
                    {"name": "query", "required": True},
                    {"name": "expected", "required": True},
                    {"name": "actual", "required": True},
                ],
            },
        )
        assert_status(evaluator, 200)
        evaluator_body = _data(evaluator) or {}
        evaluator_id = int(evaluator_body.get("evaluator_id") or evaluator_body.get("id"))
        register_asset(
            "evaluation", "d4_evaluator_id", evaluator_id, owner_case_id="D4-PREP",
            cleanup={
                "service": "config", "identity": "tenant_a_admin", "method": "DELETE",
                "path": f"/evaluators/{evaluator_id}", "allowed_statuses": [200, 404],
            },
        )
        published = await api.post(
            f"/evaluators/{evaluator_id}/publish",
            json={"version_name": "daily-baseline", "release_note": "D4 deterministic fixture"},
        )
        assert_status(published, 200)
        read_back = await api.get(f"/evaluators/{evaluator_id}")
        assert_status(read_back, 200)
        if (_data(read_back) or {}).get("status") != "PUBLISHED":
            raise AssertionError("prepared evaluation fixture must be PUBLISHED for UI selection")

    judge = configured_model("llm")
    judge_name = str(judge.get("preferred_model") or judge.get("display_name") or judge.get("model")).split(",")[0]
    return {"NEXENT_TEST_EVAL_AGENT": eval_agent, "NEXENT_TEST_EVAL_AGENT_VERSION": eval_version, "NEXENT_TEST_EVAL_JUDGE_MODEL": judge_name, "NEXENT_TEST_EVALUATOR": evaluator_name, "NEXENT_TEST_EVAL_SET": set_name}


async def prepare_basic_agent(identity) -> dict:
    agent,name,_=await _create_agent(identity,prefix='D4 Basic Prerequisite',model_type='llm')
    _register_agent('d4_basic',agent,name)
    return {'NEXENT_TEST_BASIC_AGENT':name}


async def prepare_llm_agent(identity) -> dict:
    model = await _prepare_llm_name(identity, "d4_llm_agent")
    agent, name, _ = await _create_agent(
        identity, prefix="D4 LLM Prerequisite", model_type="llm", model_id_override=model,
    )
    _register_agent('d4_llm_agent',agent,name)
    return {'NEXENT_TEST_LLM_AGENT':name}


async def _prepare_model_anchor(identity,kind,keys) -> dict:
    # Models are shared configured anchors, not disposable test resources.
    # Resolve real records; never invent a display name or copy credentials.
    async with client('config',token=identity.access_token) as api:
        response=await api.get('/model/list')
    assert_status(response,200)
    body=response.json()
    rows=body if isinstance(body,list) else body.get('data') or body.get('models') or []
    for kind,keys in [(kind,keys)]:
        numeric=await model_id(kind,identity)
        matches=[row for row in rows if str(row.get('model_id') or row.get('id'))==str(numeric)]
        if len(matches)!=1: raise AssertionError(f'configured {kind} model is not uniquely readable')
        name=matches[0].get('display_name') or matches[0].get('model_name')
        if not name: raise AssertionError('configured model has no display name')
        for key in keys:
            register_asset('models',key,name,owner_case_id='LOCAL-D4-ANCHOR',source='anchor')
    return {f'NEXENT_TEST_{kind.upper()}_MODEL':name}


async def prepare_llm_model(identity):
    return await _prepare_model_anchor(identity,'llm',['d4_llm_display_name','d4_basic_model_display_name'])


async def prepare_embedding_model(identity):
    await _ensure_embedding_anchor(identity)
    return await _prepare_model_anchor(identity,'embedding',['d4_embedding_display_name'])


async def _ensure_embedding_anchor(identity):
    """Create only a missing configured anchor; retain all existing models."""
    payload = model_request('embedding')
    expected_name = payload['model_name']
    # Use the provider name, not a potentially occupied machine-local alias.
    payload['display_name'] = expected_name
    async with client('config', token=identity.access_token) as api:
        listed = await api.get('/model/list')
        assert_status(listed, 200)
        body = listed.json()
        rows = body if isinstance(body, list) else body.get('data') or body.get('models') or []
        matches = [row for row in rows if str(row.get('model_type') or '').lower() == 'embedding'
                   and str(row.get('model_name') or row.get('name') or '').casefold() == expected_name.casefold()]
        if not matches:
            created = await api.post('/model/create', json=payload)
            assert_status(created, 200)
            activated = await api.post('/model/healthcheck', params={
                'display_name': payload['display_name'], 'model_type': 'embedding'})
            assert_status(activated, 200)
            assert (activated.json().get('data') or {}).get('connectivity') is True, 'New embedding model activation failed'
    # Keep exact tenant-scoped selection; real indexing/retrieval verifies
    # connectivity. Do not return a guessed ID or select a different model.
    return await model_id('embedding', identity)


async def prepare_mcp(identity) -> dict:
    service,name=await _ensure_controlled_mcp_service(identity)
    return {'NEXENT_TEST_MCP_SERVICE_NAME':name}


async def prepare_knowledge(identity) -> dict:
    from d3.assets import create_registered_knowledge_base
    from shared.factories.files import _upload_kb_file
    from shared.factories.readiness import wait_ready
    path=test_root()/'assets/knowledge/alpha-nx-92831.txt'
    content=path.read_text(encoding='utf-8-sig')
    if 'NX-92831' not in content: raise AssertionError('canonical alpha asset has no expected marker')
    await _ensure_embedding_anchor(identity)
    kb=await create_registered_knowledge_base(identity,owner_case_id='LOCAL-D4-KB',role='d4_local',prefix='d4-local-prerequisite')
    index=kb['index_name']
    register_asset('files','d4_alpha_source',str(path),owner_case_id='LOCAL-D4-KB',source='static')
    uploaded=await _upload_kb_file(identity,index,'d4_alpha_source')
    from shared.factories.knowledge import create_kb_chunk
    await create_kb_chunk(identity,index,content,title='alpha knowledge fixture',filename=path.name,
                          path_or_url=uploaded['object_name'])
    async def read():
        async with client('config',token=identity.access_token) as api:
            response=await api.post(f'/indices/{index}/chunks')
        assert_status(response,200)
        return ('READY' if 'NX-92831' in response.text else 'PENDING'),response
    await wait_ready(read,ready={'READY'},failed={'FAILED'},timeout=30,interval=1,section='knowledge',key='d4_local_name')
    register_asset('knowledge','d4_local_name',kb['display_name'],owner_case_id='LOCAL-D4-KB')
    return {'NEXENT_TEST_LOCAL_KB':kb['display_name']}


async def prepare_aidp_knowledge(identity) -> dict:
    """Create Nexent permissions through its public API, never grant a shared seed."""
    import httpx
    from shared.ext_knowledge import runner_url
    from shared.case_evidence import write_case_evidence
    name = "d4-aidp-" + uuid4().hex[:16]
    async with client("config", token=identity.access_token) as api:
        models = await api.get("/aidp-mgmt/models", params={"service": "embedding"})
        assert_status(models, 200)
        # Use the controlled provider's advertised embedding model, not a developer ID.
        body = models.json()
        rows = body if isinstance(body, list) else body.get("value") or body.get("data") or body.get("models") or []
        embeddings = [row for row in rows if row.get("model_type") == "embedding"]
        assert embeddings, "AIDP Mock did not advertise an embedding model"
        created = await api.post("/aidp-mgmt/knowledge-bases", json={
            "name": name, "description": "Owned D4 AIDP recall oracle",
            "embedding_model": embeddings[0]["model_name"], "ingroup_permission": "PRIVATE"})
        assert_status(created, 200)
        kb_id = str(created.json()["kds_id"])
        register_asset("knowledge", "d4_aidp_id", kb_id, owner_case_id="PW-KB-AIDP-01",
            cleanup={"service": "config", "identity": identity.id, "method": "DELETE",
                     "path": f"/aidp-mgmt/knowledge-bases/{quote(kb_id, safe='')}", "allowed_statuses": [200, 404]})
        async with httpx.AsyncClient(timeout=15, trust_env=False) as control:
            populated = await control.post(runner_url("/_mock/owned-aidp-oracle"), json={"kb_id": kb_id, "name": name})
        assert_status(populated, 200)
        detail = await api.get(f"/aidp-mgmt/knowledge-bases/{quote(kb_id, safe='')}")
        assert_status(detail, 200)
        visible = await api.get("/aidp-mgmt/knowledge-bases", params={"page_size": 100})
        assert_status(visible, 200)
        assert any(str(row.get("kds_id")) == kb_id for row in visible.json()["value"]), "Owned AIDP KB is not visible"
    register_asset("knowledge", "d4_aidp_name", name, owner_case_id="PW-KB-AIDP-01")
    write_case_evidence("aidp-owned-preparation", {"kb_id": kb_id, "name": name,
        "permission_created_via_product_api": True, "detail_access": True, "list_visible": True,
        "oracle_chunk_count": populated.json()["chunk_count"]})
    return {}


DEFAULT_GROUP_NAMES = ("vlm", "stt", "chat", "tool_chat", "multi", "scope", "evaluation")
GROUP_NAMES = DEFAULT_GROUP_NAMES + ('basic_agent','llm_agent','llm_model','embedding_model','knowledge','mcp','file_chat','aidp_knowledge','planning_chat')


def full_suite_groups() -> list[str]:
    """Require reviewed groups instead of reading the retired central manifest."""
    raise RuntimeError("Pass explicit --group values from the case prerequisite review")


async def prepare_selected(identity, groups):
    # Validate the entire selection before any side effect.
    unknown = set(groups) - set(GROUP_NAMES)
    if unknown:
        raise ValueError(f"unknown D4 asset groups: {sorted(unknown)}")
    values, errors = {}, {}
    for name in dict.fromkeys(groups):
        try:
            values.update(await globals()[f"prepare_{name}"](identity))
        except Exception as exc:
            # No raw HTTP payloads/credentials in summary files.
            errors[name] = type(exc).__name__
    return values, errors


async def main() -> None:
    import argparse
    import json
    from pathlib import Path
    parser = argparse.ArgumentParser()
    parser.add_argument("--group", action="append", choices=GROUP_NAMES)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output is None:
        parser.error("--output must be a case-local runtime file")
    target = args.output
    target.parent.mkdir(parents=True, exist_ok=True)
    target.unlink(missing_ok=True)
    identity = await sign_in("tenant_a_admin")
    groups = args.group if args.group is not None else full_suite_groups()
    values, errors = await prepare_selected(identity, groups)
    target.write_text("".join(f"export {key}={shlex.quote(str(value))}\n" for key, value in values.items()), encoding="utf-8")
    target.chmod(0o600)
    target.with_suffix(".status.json").write_text(json.dumps({"groups": groups, "errors": errors}, indent=2), encoding="utf-8")
    if errors:
        raise RuntimeError(f"D4 asset groups failed: {errors}; successful group assets remain registered")
    print(f"environment={target}")


if __name__ == "__main__":
    asyncio.run(main())
