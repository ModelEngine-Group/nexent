# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Owned deployment fixtures; private state and credentials never enter test output."""

import hashlib
import json
import re
import sys
import time
import zipfile
from graphlib import TopologicalSorter
from pathlib import Path

import httpx
from infrastructure.object_storage.client import minio_client
from infrastructure.rdb.client import get_db_session
from management.db.models import AgentInfo, AgentRelation, ConversationMessage, ConversationRecord
from permission.authentication.session import generate_session_jwt


def digest(value):
    return hashlib.sha256(json.dumps(value, default=str, sort_keys=True).encode()).hexdigest()


def rows(session, model, **filters):
    return [
        {c.name: getattr(row, c.name) for c in model.__table__.columns}
        for row in session.query(model).filter_by(**filters).order_by(*model.__table__.primary_key.columns)
    ]


def checked(response):
    assert response.status_code == 200, f"API status {response.status_code} at {response.request.url.path}"
    return response.json()


def main(*, require_image=True):
    mode, state_path = sys.argv[1:3]
    path = Path(state_path)
    if mode in {"setup", "setup-with-child"}:
        source, user, message = int(sys.argv[3]), sys.argv[4], int(sys.argv[5])
        child_min_steps = int(sys.argv[6]) if len(sys.argv) > 6 else None
        file_child_id = None
        with get_db_session() as session:
            source_message = session.query(ConversationMessage).filter_by(message_id=message, message_role="user").one()
            owner = session.query(ConversationRecord).filter_by(conversation_id=source_message.conversation_id).one()
            assert owner.created_by == user, "Source conversation ownership mismatch"
            reference_object = None
            if require_image:
                files = source_message.minio_files
                files = json.loads(files) if isinstance(files, str) else files
                reference = next((f for f in files or [] if f.get("type", "").startswith("image/")), None)
                assert reference and reference.get("object_name"), "Reference image attachment is missing"
                reference_object = reference["object_name"]
            draft = session.query(AgentInfo).filter_by(agent_id=source, version_no=0, delete_flag="N").one()
            assert draft.created_by == user, "Source Agent ownership mismatch"
            published = session.query(AgentInfo).filter_by(agent_id=source, version_no=draft.current_version_no).one()
            if mode == "setup-with-child":
                child = session.query(AgentRelation).filter_by(
                    parent_agent_id=source, version_no=published.version_no, delete_flag="N",
                ).first()
                assert child is not None, "Published source assistant has no configured file-generation child"
                file_child_id = child.selected_agent_id
            keys = ["business_logic_model_id", "model_ids", "prompt",
                    "enable_context_manager", "context_policy", "max_steps", "requested_output_tokens",
                    "provide_run_summary", "enable_protocol_repair_retry", "verification_config", "model_params_override"]
            values = {k: getattr(published, k) for k in keys}
            assert values == {k: getattr(draft, k) for k in keys}, "Draft and published source differ"
            if require_image:
                assert values["enable_context_manager"] is False, "Image fixture must start in passthrough mode"
                verification = values["verification_config"]
                if verification is None or verification.get("guardrail_config") is None:
                    from nexent.core.agents.contracts.config import AgentVerificationConfig, GuardrailConfig

                    # The editor saves its disabled guardrail defaults when publishing.
                    # Give the owned clone that same representation before the first run.
                    values["verification_config"] = AgentVerificationConfig.model_validate({
                        **(verification or {}), "guardrail_config": GuardrailConfig(),
                    }).model_dump(mode="json")
            from management.services.agent.preparation.reasoning import snapshot_agent_reasoning_config

            # Match the management API's effective reasoning snapshot without writing the source.
            values["model_params_override"] = snapshot_agent_reasoning_config(
                model_ids=values["model_ids"],
                requested_overrides=values["model_params_override"],
                existing_overrides=values["model_params_override"],
                tenant_id=published.tenant_id,
            )
            state = {"source": source, "user": user, "source_conversation": source_message.conversation_id,
                     "source_agent_hash": digest(rows(session, AgentInfo, agent_id=source)),
                     "source_history_hash": digest(rows(session, ConversationMessage, conversation_id=source_message.conversation_id)),
                     "reference_object": reference_object,
                     "model": published.model_ids[0] if published.model_ids else published.business_logic_model_id,
                     "source_version": published.version_no, "copied_fields": values,
                     "file_child_id": file_child_id, "child_min_steps": child_min_steps,
                     "access_token": generate_session_jwt(user, expires_in=3600), "expires_at": int(time.time()) + 3600}
        path.write_text(json.dumps(state, default=str))
    elif mode == "cleanup" and not path.exists():
        print(json.dumps({"cleanup": True, "source_unchanged": True, "owned_conversations": 0, "uploads": 0}))
        return
    else:
        state = json.loads(path.read_text())
    if mode == "refresh-session":
        if len(sys.argv) > 3 and sys.argv[3] == "restore-image" and not path.with_suffix(".jpg").exists():
            success, _ = minio_client.download_file(state["reference_object"], str(path.with_suffix(".jpg")))
            assert success, "Reference image restore failed"
        state["access_token"] = generate_session_jwt(state["user"], expires_in=3600)
        state["expires_at"] = int(time.time()) + 3600
        path.write_text(json.dumps(state, default=str))
        print(json.dumps({"session_refreshed": True}))
        return
    headers = {"Authorization": "Bearer " + state["access_token"]}
    with httpx.Client(base_url="http://nexent-gateway:5013/api", headers=headers, trust_env=False, timeout=90) as config, \
            httpx.Client(base_url="http://nexent-gateway:5013/api", headers=headers, trust_env=False, timeout=90) as runtime:
        if mode in {"setup", "setup-with-child"}:
            exported = checked(config.post("/agent/export", json={"agent_id": state["source"]}))["data"]
            state["source_export_hash"] = digest(exported)
            info = exported["agent_info"][str(state["source"])]
            assert not any(v.get("skill_names") for v in exported["agent_info"].values()), "Unexpected source skills need an explicit fixture policy"
            suffix = path.stem[-12:]
            for key, entry in exported["agent_info"].items():
                entry["name"] = "real_ui_" + suffix + "_" + key
                entry["display_name"] = "文件解析助手-真实验收-" + suffix + "-" + key
            child_budget = None
            if state['file_child_id'] is not None and state['child_min_steps'] is not None:
                child_entry = exported['agent_info'][str(state['file_child_id'])]
                child_budget = max(child_entry['max_steps'], state['child_min_steps'])
                child_entry['max_steps'] = child_budget
            assert all("agent_core" not in entry for entry in exported["agent_info"].values())
            result = checked(config.post("/agent/import", json={"agent_info": exported}))
            state["agent_id"] = result["agent_id"]
            state["owned_agents"] = list(result["agent_id_mapping"].values())
            path.write_text(json.dumps(state, default=str))
            checked(config.post("/agent/update", json={"agent_id": state["agent_id"], **state["copied_fields"]}))
            checked(config.post(f"/agent/{state['agent_id']}/publish", json={"version_name": "Real-UI-smol",
                                                                          "release_note": "Owned real UI validation"}))
            cloned = checked(config.post("/agent/export", json={"agent_id": state["agent_id"]}))["data"]
            clone_info = cloned["agent_info"][str(state["agent_id"])]
            if child_budget is not None:
                owned_child = result['agent_id_mapping'][str(state['file_child_id'])]
                assert cloned['agent_info'][str(owned_child)]['max_steps'] == child_budget
            for key in ["tools", "model_ids", "business_logic_model_id", "prompt"]:
                left, right = info.get(key), clone_info.get(key)
                if key == "tools":
                    left = sorted([{k: v for k, v in t.items() if k != "agent_id"} for t in left], key=lambda t: t["name"])
                    right = sorted([{k: v for k, v in t.items() if k != "agent_id"} for t in right], key=lambda t: t["name"])
                assert left == right, "Clone configuration mismatch: " + key
            if require_image:
                state["image_path"] = str(path.with_suffix(".jpg"))
                success, _ = minio_client.download_file(state["reference_object"], state["image_path"])
                assert success, "Reference image download failed"
            path.write_text(json.dumps(state, default=str))
            print(json.dumps({"setup": True, "source_version": state["source_version"], "same_model_and_tools": True,
                              "owned_document_child_max_steps": child_budget}))
        elif mode == "expect-cm":
            assert sys.argv[3] in {"true", "false"}
            state["copied_fields"]["enable_context_manager"] = sys.argv[3] == "true"
            path.write_text(json.dumps(state, default=str))
            print(json.dumps({"cm_expectation_updated": True}))
        elif mode == "check":
            conversation = int(sys.argv[3])
            core = checked(config.get("/tenant_config/deployment_version"))["agent_core"]
            with get_db_session() as session:
                owner = session.query(ConversationRecord).filter_by(conversation_id=conversation).one()
                assert owner.created_by == state["user"] and owner.agent_id == state["agent_id"]
                messages = session.query(ConversationMessage).filter_by(conversation_id=conversation).order_by(
                    ConversationMessage.message_index, ConversationMessage.message_id).all()
                draft = session.query(AgentInfo).filter_by(agent_id=state["agent_id"], version_no=0).one()
                published = session.query(AgentInfo).filter_by(agent_id=state["agent_id"], version_no=draft.current_version_no).one()
                changed = [key for key, value in state["copied_fields"].items() if getattr(published, key) != value]
                assert not changed, "Configuration changed during deployment switch: " + ", ".join(changed)
                print(json.dumps({"core": core, "version": published.version_no,
                                  "messages": [{"id": m.message_id, "index": m.message_index, "role": m.message_role,
                                                "status": m.status, "hash": digest(m.message_content)} for m in messages]}))
        elif mode == "verify-docx":
            conversation, marker = int(sys.argv[3]), sys.argv[4]
            with get_db_session() as session:
                owner = session.query(ConversationRecord).filter_by(conversation_id=conversation).one()
                assert owner.agent_id == state["agent_id"] and owner.created_by == state["user"]
                latest = session.query(ConversationMessage).filter_by(
                    conversation_id=conversation, message_role="assistant").order_by(
                        ConversationMessage.message_id.desc()).first()
                refs = re.findall(r"s3://[^\s)\]<>\"']+\.docx", latest.message_content)
                assert refs, "Generated docx link is missing"
            bucket, key = refs[-1][5:].split("/", 1)
            artifact = path.with_suffix(".docx")
            try:
                success, _ = minio_client.download_file(key, str(artifact), bucket=bucket)
                assert success, "Generated docx download failed"
                with zipfile.ZipFile(artifact) as document:
                    assert marker in document.read("word/document.xml").decode(), "Document marker mismatch"
            finally:
                artifact.unlink(missing_ok=True)
            print(json.dumps({"downloaded_docx_verified": True}))
        elif mode == "cleanup":
            owned_agents = state.get("owned_agents", [state["agent_id"]] if state.get("agent_id") else [])
            deletion = TopologicalSorter({agent: () for agent in owned_agents})
            with get_db_session() as session:
                assert digest(rows(session, AgentInfo, agent_id=state["source"])) == state["source_agent_hash"], "Source assistant changed"
                assert digest(rows(session, ConversationMessage, conversation_id=state["source_conversation"])) == state["source_history_hash"], "Source history changed"
                relations = session.query(AgentRelation).filter(
                    AgentRelation.parent_agent_id.in_(owned_agents),
                    AgentRelation.selected_agent_id.in_(owned_agents),
                    AgentRelation.delete_flag == "N",
                )
                for relation in relations:
                    deletion.add(relation.selected_agent_id, relation.parent_agent_id)
                deletion_order = tuple(deletion.static_order())
                owned = session.query(ConversationRecord).filter_by(
                    agent_id=state.get("agent_id"), created_by=state["user"], delete_flag="N",
                ).all() if state.get("agent_id") else []
                ids = [c.conversation_id for c in owned]
                objects = set()
                for c in ids:
                    for m in session.query(ConversationMessage).filter_by(conversation_id=c):
                        files = json.loads(m.minio_files) if isinstance(m.minio_files, str) else m.minio_files
                        for f in files or []:
                            if f.get("object_name") != state["reference_object"]:
                                objects.add(f["object_name"])
            for obj in objects:
                checked(config.delete("/file/storage/" + obj))
            for c in ids:
                checked(runtime.delete(f"/conversation/{c}"))
            if state.get("source_export_hash"):
                assert digest(checked(config.post("/agent/export", json={"agent_id": state["source"]}))["data"]) == state["source_export_hash"], "Source tree configuration changed"
            for agent in deletion_order:
                checked(config.request("DELETE", "/agent", json={"agent_id": agent}))
            Path(state.get("image_path", str(path.with_suffix(".jpg")))).unlink(missing_ok=True)
            path.unlink(missing_ok=True)
            print(json.dumps({"cleanup": True, "source_unchanged": True, "owned_conversations": len(ids), "uploads": len(objects)}))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("FIXTURE_FAILURE=" + type(error).__name__ + ": " + str(error)[:180])
        raise SystemExit(1)
