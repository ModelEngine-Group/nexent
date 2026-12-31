# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Bootstrap an owned real UI source on an E2E deployment. Never change a shared assistant."""
import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from urllib.parse import quote

here = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("operation", choices=["setup", "cleanup"])
parser.add_argument("--repo", type=Path, required=True)
parser.add_argument("--home", type=Path, required=True)
parser.add_argument("--output", type=Path, required=True)
args = parser.parse_args()
repo, home, output = (p.resolve() for p in (args.repo, args.home, args.output))
os.environ.update(NEXENT_REPO=str(repo), NEXENT_TEST_HOME=str(home), RESULT_DIR=str(output))
sys.path.insert(0, str(repo / "test-e2e/infra/automation"))
from shared.auth import sign_in
from shared.asset_registry import mark_asset_state
from shared.asset_cleanup import cleanup_registered_assets
from shared.factories.conversation import _create_conversation, delete_owned_conversation
from shared.factories.files import upload_attachment_bytes
from shared.http import assert_status, client
from prepare_d4_shared_assets import _create_agent

state = output / "files.json"


async def run():
    identity = await sign_in("tenant_a_admin")
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    data = json.loads(state.read_text(encoding="utf-8")) if state.is_file() else {}
    if data and data["user_id"] != identity.user_id:
        raise RuntimeError("Wrong fixture owner")

    def save(**fields):
        data.update(fields)
        temporary = state.with_suffix(".tmp")
        temporary.write_text(json.dumps(data), encoding="utf-8")
        temporary.replace(state)

    async with client("config", token=identity.access_token) as api:
        if args.operation == "cleanup":
            if data.get("cid"):
                await delete_owned_conversation(identity, data["cid"])
                mark_asset_state("owned_conversations", str(data["cid"]), "DELETED")
                save(cid=None)
            for field in ("source_agent_id", "child"):
                if data.get(field):
                    result = await api.request("DELETE", "/agent", json={"agent_id": data[field]})
                    assert_status(result, (200, 404))
                    mark_asset_state("d4_owned_agents", str(data[field]), "DELETED")
                    save(**{field: None})
            if data.get("object"):
                key = quote(data["object"], safe="/")
                assert_status(await api.delete("/file/storage/" + key), (200, 404))
                assert_status(await api.get("/file/download/" + key, params={"download": "stream"}), 404)
                mark_asset_state("owned_attachments", data["object"], "DELETED")
                save(object=None)
            # Factories journal IDs before returning them. Also reclaim a partial
            # creation interrupted between the API response and save().
            remaining = await cleanup_registered_assets()
            if any(row["result"] != "DELETED" for row in remaining):
                raise RuntimeError("Incomplete file assistant cleanup; keep the campaign journal")
            state.unlink(missing_ok=True)
            return

        if not data:
            picture = (here / "portrait.jpg").read_bytes()
            response = await api.get("/tool/list")
            assert_status(response, 200)
            tools = response.json()
            tools = tools if isinstance(tools, list) else tools["data"]
            image, = [int(t["tool_id"]) for t in tools
                      if t["source"] == "local" and t["origin_name"] == "analyze_image"]
            child, _, _ = await _create_agent(
                identity, prefix="D4 Document Generator", model_type="llm", max_steps=10,
                prompt="你是文件生成子智能体。根据任务要求使用 Python 在工作区创建真实的 Word 文件，调用 upload_to_s3 上传生成的文件，并原样返回上传工具给出的文件链接。",
            )
            save(user_id=identity.user_id, child=child)
            parent, _, _ = await _create_agent(
                identity, prefix="D4 File Analyst", model_type="llm", max_steps=12,
                enabled_tool_ids=[image], related_agent_ids=[child],
                prompt="你是文件分析助手。按用户的要求使用 analyze_image 分析图片，已有分析结果可直接引用。将文档生成需求完整转交给文件生成子智能体，保留其返回的真实文件链接。",
            )
            save(source_agent_id=parent, expected_fact="红")
            assert_status(await api.post("/agent/update", json={"agent_id": parent, "enable_context_manager": False}), 200)
            assert_status(await api.post(f"/agent/{parent}/publish", json={
                "version_name": "D4-file-source", "release_note": "Start with context management disabled",
            }), 200)
            save(object=await upload_attachment_bytes(identity, "portrait.jpg", picture, "image/jpeg"))
            save(cid=await _create_conversation(identity, "D4 file owned reference"))
            async with client("runtime", token=identity.access_token, timeout=180) as runtime:
                response = await runtime.post("/agent/run", json={
                    "query": "请确认已收到这张图片。", "agent_id": parent, "conversation_id": data["cid"],
                    "history": [], "is_debug": False,
                    "minio_files": [{"object_name": data["object"], "name": "portrait.jpg",
                                     "type": "image/jpeg", "size": len(picture)}],
                })
                assert_status(response, 200)
                history = await runtime.get(f"/conversation/{data['cid']}")
                assert_status(history, 200)
                user = next(m for m in history.json()["data"][0]["message"] if m["role"] == "user")
                if not user.get("minio_files"):
                    raise RuntimeError("Reference upload not persisted")
                save(source_message_id=user["message_id"])
        if not all(data.get(k) for k in ("source_message_id", "source_agent_id", "child", "object")):
            raise RuntimeError("Partial setup. Run cleanup first.")
        print("Owned file assistant and image history ready")


if __name__ == "__main__":
    asyncio.run(run())
