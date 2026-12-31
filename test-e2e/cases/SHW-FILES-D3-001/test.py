# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Exercise the Runtime, SDK transfer tools and filesystem without a live provider."""

import json
from pathlib import Path
from threading import Event
from types import SimpleNamespace as Record
from unittest.mock import patch

import pytest
from contracts.constants import environment
from nexent.core.agents.resources.provider import AgentResources
from nexent.core.agents.resources.workspace import cleanup_run_workspace
from nexent.core.agents.sandbox_contracts import SandboxOwner
from nexent.core.tools.upload_to_s3_tool import UploadToS3Tool
from nexent.core.utils.observer import MessageObserver
from runtime.agentos.shell_files import plan_inputs, stage_inputs
from runtime.agentos.shell_session import grant_for
from runtime.sandbox.workspace import KubernetesWorkspace

from web.server import agent_attachments
from agentos.identity import ServicePrincipal


class Storage:
    default_bucket = "test"

    def __init__(self, objects):
        self.objects = objects
        self.checked = []

    def get_file_size_strict(self, key, bucket):
        assert bucket == self.default_bucket
        self.checked.append(key)
        return len(self.objects[key])

    get_file_size = get_file_size_strict

    def download_file(self, key, path, bucket):
        assert bucket == self.default_bucket
        Path(path).write_bytes(self.objects[key])
        return True, ""

    def upload_fileobj(self, stream, key):
        assert key not in self.objects
        self.objects[key] = stream.read()
        return True, key


@pytest.mark.case_id("SHW-FILES-D3-001")
@pytest.mark.stage("D3")
@pytest.mark.p1
def test_SHW_FILES_D3_001(tmp_path, monkeypatch):
    for module in (environment, agent_attachments):
        monkeypatch.setattr(module, "MINIO_DEFAULT_BUCKET", Storage.default_bucket)
    actor = ServicePrincipal("alice", "team")
    source = "attachments/alice/item.txt"
    store = Storage({source: b"original"})
    request = Record(input=Record(attachment_refs=[]), historical_context=None, conversation_id=1)
    first, second = "a" * 32, "b" * 32
    root = tmp_path.resolve()
    one, two = (root / actor.user_id / run for run in (first, second))
    for path in (one, two):
        (path / "inputs").mkdir(parents=True)
        (path / "outputs").mkdir()

    with patch("runtime.agentos.shell_files.conversation_files", return_value=[]) as history:
        assert plan_inputs(request, actor, store) == ([], 0)
        request.input.attachment_refs = [Record(name="item.txt", url="s3://test/" + source)]
        stage_inputs(one, actor, store, *plan_inputs(request, actor, store))
        assert (one / "inputs/000_item.txt").read_bytes() == b"original"
        (one / "outputs/item.txt").write_bytes(b"edited")
        tool = UploadToS3Tool(workspace_path=str(one), minio_client=store, run_id=first,
                              user_id=actor.user_id, tenant_id=actor.tenant_id)
        result = json.loads(tool.forward("outputs/item.txt"))
        (one / "outputs/blank.txt").touch()
        resources = AgentResources(MessageObserver(), [], Event(), workspace_path=str(one))
        resources.core_run_info = Record(_sandbox_commands=object())
        resources.agent = Record(tools={"upload_to_s3": tool})
        resources._finalize_file_workspace()
        (blank,) = resources._workspace_uploads
        assert blank["size"] == 0
        assert store.objects == {source: b"original", result["object_name"]: b"edited", blank["object_name"]: b""}
        (one / "inputs/000_item.txt").chmod(0o600)
        assert cleanup_run_workspace(str(one), first)
        assert not one.exists() and two.is_dir()

        request.input.attachment_refs = []
        request.historical_context = Record(conversation_turns=[Record(user_message_id=1, assistant_message_id=2)])
        history.return_value = [(True, result), (False, {"object_name": source, "name": "item.txt"}), (True, blank)]
        stage_inputs(two, actor, store, *plan_inputs(request, actor, store))
        assert (two / "inputs/000_item.txt").read_bytes() == b"edited"
        assert (two / "inputs/001_item.txt").read_bytes() == b"original"
        assert (two / "inputs/002_blank.txt").read_bytes() == b""
        assert not list((two / "outputs").iterdir())
        request.input.attachment_refs = [Record(name="other", url=f"s3://test/workspace/alice/{second}/outputs/x")]
        store.checked.clear()
        with pytest.raises(PermissionError):
            plan_inputs(request, actor, store)
        assert not store.checked
        for item in (two / "inputs").iterdir():
            item.chmod(0o600)
        assert cleanup_run_workspace(str(two), second)
        assert not list(root.iterdir())

    request.automation_proposal_only = False
    request.workbench_config_version = None
    request.resource = Record(agent_id=12, version_no=4)
    grant = {"tenant_id": actor.tenant_id, "agent_id": 12, "version_no": 4, "access": "read"}
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_SHELL_GRANTS", json.dumps([grant]))
    assert grant_for(request, actor).access == "read"
    request.resource.version_no += 1
    assert grant_for(request, actor) is None
    owner = SandboxOwner("fixture", "test", "runtime", "uid", "127.0.0.1", "epoch")
    shared = KubernetesWorkspace(tmp_path.resolve(), owner, execution_gid=1000)
    a, b = (shared.run_path(actor.tenant_id, actor.user_id, run) for run in (first, second))
    assert a.parent == b.parent and a.parent.is_relative_to(shared.owner_root)
    assert a.name == first and b.name == second
