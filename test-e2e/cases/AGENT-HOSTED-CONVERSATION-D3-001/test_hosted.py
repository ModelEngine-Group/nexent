# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""AGENT-HOSTED-CONVERSATION-D3-001: exercise the real hosted runtime and reference ACP image."""

import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import secrets
import subprocess
import time
from uuid import uuid4

import httpx
import pytest

from runtime.hosted.protocol import HostedClient, Instance, follow_task
from shared.auth import sign_in
from shared.http import client as product_client


pytestmark = [pytest.mark.case_id("AGENT-HOSTED-CONVERSATION-D3-001"), pytest.mark.stage("D3")]


def docker(*args):
    return subprocess.run(["docker", *args], check=True, capture_output=True, text=True, timeout=120).stdout.strip()


@asynccontextmanager
async def reference_instance():
    image = os.environ["NEXENT_HOSTED_FIXTURE_IMAGE"]
    name = "nexent-hosted-d3-" + uuid4().hex
    token = secrets.token_hex(24)
    volumes = []
    created = False
    try:
        for suffix in ("work", "home"):
            volumes.append(docker("volume", "create", name + "-" + suffix))
        docker("run", "-d", "--name", name, "--pull=never", "--read-only", "--cap-drop=ALL",
               "--security-opt", "no-new-privileges", "--tmpfs", "/tmp:rw,nosuid,nodev,size=64m",
               "-v", volumes[0] + ":/workspace", "-v", volumes[1] + ":/dsh-home",
               "-p", "127.0.0.1::8080", "-e", "NEXENT_HOSTED_INSTANCE_TOKEN=" + token, image)
        created = True
        async def connect():
            port = docker("port", name, "8080/tcp").splitlines()[0].rsplit(":", 1)[1]
            end = time.monotonic() + 60
            while time.monotonic() < end:
                instance = Instance("http://127.0.0.1:" + port, token)
                try:
                    async with HostedClient(instance) as probe:
                        await probe.ready()
                    return instance
                except httpx.HTTPError:
                    await asyncio.sleep(0.25)
            pytest.fail("Reference image failed its real ACP readiness handshake")
        yield name, connect
    finally:
        if created:
            docker("rm", "-fv", name)
        for volume in volumes:
            docker("volume", "rm", volume)


async def output(client, task_id, stopping=None):
    events = []

    async def emit(event):
        events.append(event)

    async def keep_running():
        return False

    status = await follow_task(client, task_id, emit, stopping or keep_running, timeout=60)
    return status, "".join(e.text or "" for e in events if e.kind == "answer"), events


@pytest.mark.asyncio
async def test_recover_acceptance_and_cancel_one_session():
    async with reference_instance() as (name, connect), HostedClient(await connect()) as client:
        context = uuid4().hex
        message = uuid4().hex
        # Lose only the first accepted response. The real HTTP call has reached the reference service.
        send_rpc = client._rpc
        async def drop_acceptance(method, params, **kwargs):
            response = await send_rpc(method, params, **kwargs)
            if method == "SendStreamingMessage":
                raise httpx.ReadError("Injected loss after durable receipt")
            return response
        client._rpc = drop_acceptance
        a = await client.submit(context, message, "wait-for-stop")
        assert await client.submit(context, message, "wait-for-stop") == a
        other_context, other_message = uuid4().hex, uuid4().hex
        witness = "read-" + uuid4().hex
        question = witness + " 读取工作区的 release.txt"
        b = await client.submit(other_context, other_message, question)
        assert await client.submit(other_context, other_message, question) == b
        await client.cancel(a)
        first, other = await asyncio.gather(output(client, a), output(client, b))
        assert first[0] == "stopped"
        assert other[0] == "completed" and "HOSTED_D4_V1" in other[1]
        assert any(e.kind == "tool" for e in other[2])
        first_page = await client._rpc("nexent.hosted.readEvents", {"taskId": b, "afterSeq": 0, "limit": 1})
        rest = await client.page(b, first_page["nextSeq"])
        assert rest.events[0].seq == first_page["nextSeq"] + 1 and rest.terminal
        assert await client.terminal_status(b) == "completed"
        # Inspect DSH's own durable inbox after flushing it, independently of the A2A receipts.
        docker("stop", name)
        count_inputs = """
          import {globSync,readFileSync} from 'node:fs';
          import {zstdDecompressSync} from 'node:zlib';
          const needle = process.argv[1];
          let count = 0;
          for (const path of globSync('/dsh-home/sessions/*/*/session.v4.jsonl.zstd')) {
            const rows = zstdDecompressSync(readFileSync(path)).toString().trim().split('\\n').map(JSON.parse);
            count += rows.filter(row => row.type === 'agent/inbox/spliced' &&
              JSON.stringify(row.data.inserted).includes(needle)).length;
          }
          console.log(count);
        """
        assert docker("run", "--rm", "--pull=never", "--network=none", "--volumes-from", name + ":ro",
                      "--entrypoint", "node", os.environ["NEXENT_HOSTED_FIXTURE_IMAGE"],
                      "--input-type=module", "-e", count_inputs, witness) == "1"


@pytest.mark.asyncio
async def test_container_restart_restores_saved_workspace_and_session():
    async with reference_instance() as (name, connect):
        context = uuid4().hex
        marker = "memo-" + uuid4().hex
        first_id = uuid4().hex
        async with HostedClient(await connect()) as first:
            task = await first.submit(context, first_id, f"记住口令 {marker}。读取工作区的 release.txt")
            status, answer, events = await output(first, task)
            assert status == "completed" and "HOSTED_D4_V1" in answer and any(e.kind == "tool" for e in events)
        docker("restart", name)
        async with HostedClient(await connect()) as second:
            assert await second.lookup(context, first_id) == task
            follow = await second.submit(context, uuid4().hex, "仅回复上一轮用户给出的口令。")
            status, answer, _ = await output(second, follow)
            assert status == "completed" and marker in answer
            file_task = await second.submit(context, uuid4().hex, "读取工作区的 release.txt")
            assert "HOSTED_D4_V1" in (await output(second, file_task))[1]


async def wait_operation(api, base, action, revision, **fields):
    receipt = await api.post(base + "/hosted_operations", headers={"Idempotency-Key": uuid4().hex},
                             json={"action": action, "draft_revision": revision, **fields})
    receipt.raise_for_status()
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        result = await api.get(base + "/hosted_operations/" + receipt.json()["operation_id"])
        result.raise_for_status()
        value = result.json()
        if value["status"] == "succeeded":
            return value
        assert value["status"] not in {"failed", "conflict", "stopped"}, value.get("error")
        await asyncio.sleep(0.5)
    pytest.fail("Timed out waiting for the hosted operation")


@pytest.mark.asyncio
async def test_main_chat_pins_ready_release_across_publication():
    image_dir = Path(os.environ["NEXENT_TEST_HOME"]) / "assets/d4/hosted-agents"
    for version in (1, 2):
        assert (image_dir / f"v{version}.tar").is_file(), f"Missing hosted release v{version}"
    identity = await sign_in("tenant_a_admin")
    conversations = set()
    async with product_client("config", identity.access_token, timeout=180) as api:
        capability = await api.get("/tenant_config/hosted_capability")
        capability.raise_for_status()
        assert capability.json()["hosted_agents_enabled"] is True
        created = await api.post("/agent/hosted_drafts", json={"name": "Hosted D3 " + uuid4().hex[:10]})
        created.raise_for_status()
        agent_id = created.json()["agent_id"]
        base = f"/agent/{agent_id}"

        async def release(version):
            path = Path(os.environ["NEXENT_TEST_HOME"]) / "assets/d4/hosted-agents" / f"v{version}.tar"
            reserve = await api.post(base + "/image_uploads", json={"filename": path.name, "size_bytes": path.stat().st_size})
            reserve.raise_for_status()
            upload_id = reserve.json()["upload_id"]
            async def chunks():
                with path.open("rb") as file:
                    while block := file.read(1024 * 1024):
                        yield block
            sealed = await api.put(base + f"/image_uploads/{upload_id}/content", content=chunks())
            sealed.raise_for_status()
            current = (await api.get(base + "/hosted_config")).json()
            config = await api.put(base + "/hosted_config", json={
                "draft_revision": current["draft_revision"], "artifact_id": sealed.json()["artifact_id"]})
            config.raise_for_status()
            op = await wait_operation(api, base, "publish", config.json()["draft_revision"])
            assert op["version_no"] == version

        async def talk(query, expected, conversation=None):
            body = {"agent_id": agent_id, "query": query}
            if conversation:
                body["conversation_id"] = conversation
            response = await api.post("/agent/run", json=body)
            response.raise_for_status()
            cid = int(response.headers["conversation_id"])
            conversations.add(cid)
            frames = [json.loads(line[6:]) for line in response.text.splitlines()
                      if line.startswith("data: {")]
            assert any(expected in str(frame.get("content", "")) for frame in frames), frames[-2:]
            cursors = [line[3:].strip() for line in response.text.splitlines() if line.startswith("id:")]
            assert cursors, "Main chat must expose journal cursors"
            resume = await api.post("/agent/run", params={"resume": "true", "run_id": response.headers["run_id"],
                                    "after_event_id": cursors[-1]}, json={**body, "conversation_id": cid})
            resume.raise_for_status()
            # Reconnecting beyond the last committed event cannot dispatch or replay the answer.
            assert expected not in resume.text
            return cid

        try:
            await release(1)
            original = await talk("读取工作区的 release.txt", "HOSTED_D4_V1")
            await release(2)
            assert await talk("再次读取工作区的 release.txt", "HOSTED_D4_V1", original) == original
            assert await talk("读取工作区的 release.txt", "HOSTED_D4_V2") != original
        finally:
            versions = (await api.get(base + "/hosted_deployments")).json()["items"]
            for version in versions:
                current = (await api.get(base + "/hosted_config")).json()
                await wait_operation(api, base, "stop", current["draft_revision"], target_version_no=version["version_no"])
            for conversation in conversations:
                (await api.delete(f"/conversation/{conversation}")).raise_for_status()
            (await api.request("DELETE", "/agent", json={"agent_id": agent_id})).raise_for_status()
