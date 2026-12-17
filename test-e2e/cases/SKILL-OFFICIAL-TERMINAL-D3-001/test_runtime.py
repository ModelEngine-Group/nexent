# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify official Terminal credentials and fixed inputs with the actual SSH client."""

import json
import logging
from contextlib import contextmanager
from socketserver import BaseRequestHandler, ThreadingTCPServer
from threading import Event, Thread
from uuid import uuid4

import paramiko
import pytest
from sqlalchemy import select

from infrastructure.rdb.mcp_execution_records import ToolInstance
from infrastructure.rdb.skill_execution_records import SkillInstance
from management.api.skill import skill as skill_api
from model_controls.official_skill import (
    AUTH, install_official_skill, official_skill_runtime, publish_official_agent, run_official_tool,
    save_official_skill,
)

CASE_ID = "SKILL-OFFICIAL-TERMINAL-D3-001"
TOOL = "terminal"
HOST = "127.0.0.1"
COMMAND = "pwd"
ARGS = {"command": COMMAND, "session_name": "official-terminal-fixture", "timeout": 3}
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D3")]


@contextmanager
def fixed_ssh_endpoint(label):
    """Serve the expected two shell lines over SSH without spawning a process."""
    user = f"fixture-{label}"
    password = f"fixture-password-{uuid4().hex}"
    output = f"/fixture/{label}-working-directory"
    host_key = paramiko.RSAKey.generate(2048)
    stopping = Event()
    observations = []

    class Authenticator(paramiko.ServerInterface):
        def __init__(self):
            self.shell_ready = Event()

        def check_auth_password(self, username, candidate):
            allowed = (username, candidate) == (user, password)
            observations.append(("auth", username, allowed))
            return paramiko.AUTH_SUCCESSFUL if allowed else paramiko.AUTH_FAILED

        def check_channel_request(self, kind, channel_id):
            return paramiko.OPEN_SUCCEEDED if kind == "session" else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

        def check_channel_pty_request(self, channel, term, width, height, pixelwidth, pixelheight, modes):
            return True

        def check_channel_shell_request(self, channel):
            observations.append(("shell",))
            self.shell_ready.set()
            return True

    class Handler(BaseRequestHandler):
        def handle(self):
            auth = Authenticator()
            with paramiko.Transport(self.request) as transport:
                transport.add_server_key(host_key)
                transport.start_server(server=auth)
                while transport.is_active() and not stopping.is_set():
                    channel = transport.accept(timeout=0.2)
                    if channel is not None:
                        with channel:
                            if auth.shell_ready.wait(5):
                                self.respond(channel)
                        return

        def respond(self, channel):
            lines = b""
            channel.settimeout(0.2)
            while not stopping.is_set():
                try:
                    chunk = channel.recv(1024)
                except TimeoutError:
                    continue
                if not chunk:
                    return
                lines += chunk
                while b"\n" in lines:
                    line, lines = lines.split(b"\n", 1)
                    command = line.decode().rstrip("\r")
                    observations.append(("command", command))
                    replies = {"cd ~": "", COMMAND: f"{output}\r\n"}
                    channel.sendall((replies.get(command, "Unexpected fixture input\r\n") + "fixture@ssh:~$ ").encode())

    with ThreadingTCPServer((HOST, 0), Handler) as listener:
        thread = Thread(target=listener.serve_forever, kwargs={"poll_interval": 0.1})
        thread.start()
        try:
            yield {
                "ssh_host": HOST, "ssh_port": listener.server_address[1],
                "ssh_user": user, "password": password, "init_path": "~",
            }, observations, output
        finally:
            stopping.set()
            listener.shutdown()
            thread.join(timeout=5)
            assert not thread.is_alive()


def require_fixture_endpoints(monkeypatch, settings):
    allowed_ports = {config["ssh_port"] for config in settings}
    connect = paramiko.SSHClient.connect

    def owned_connect(client, *, hostname, port, **kwargs):
        assert hostname == HOST and port in allowed_ports
        return connect(client, hostname=hostname, port=port, **kwargs)

    monkeypatch.setattr(paramiko.SSHClient, "connect", owned_connect)


def workbench_mount(skill_id, config):
    return {"entrypoint": "workbench", "workbench": {"mode": "generic_chat", "skill_mounts": [
        {"skill_id": skill_id, "config_values": config},
    ]}}


@pytest.mark.parametrize("core", ["smolagents", "jiuwen"])
def test_official_terminal_uses_selected_ssh_configuration(monkeypatch, tmp_path, core, caplog, record_property):
    caplog.set_level(logging.INFO)
    with (
        fixed_ssh_endpoint("published") as (published, published_wire, published_output),
        fixed_ssh_endpoint("draft") as (draft, draft_wire, _),
        fixed_ssh_endpoint("workbench") as (temporary, workbench_wire, temporary_output),
        official_skill_runtime(monkeypatch, tmp_path, core) as runtime,
    ):
        require_fixture_endpoints(monkeypatch, (published, draft, temporary))
        skill_id, tool_id = install_official_skill(runtime, "run-shell-ssh", TOOL)
        save_official_skill(runtime, skill_id, published)
        version = publish_official_agent(runtime)
        save_official_skill(runtime, skill_id, draft)
        wrong_password = f"invalid-fixture-password-{uuid4().hex}"
        secrets = [published["password"], draft["password"], temporary["password"], wrong_password]

        runtime.client.app.include_router(skill_api.router, prefix="/api")
        for saved_version, config in ((version, published), (0, draft)):
            detail = runtime.client.get("/api/skills/instance", headers=AUTH, params={
                "agent_id": runtime.agent_id, "skill_id": skill_id, "version_no": saved_version,
            })
            assert detail.status_code == 200, detail.text
            payload = detail.json()
            assert payload["config_source"] == "tool" and "password" in payload["configured_fields"]
            assert "password" not in payload["config_values"]
            assert payload["config_values"]["ssh_port"] == config["ssh_port"]
            assert all(secret not in detail.text for secret in secrets)

        for config, output, other, request in (
            (published, published_output, temporary_output, {"version_no": version}),
            (temporary, temporary_output, published_output, workbench_mount(skill_id, temporary)),
        ):
            response, executed, wire = run_official_tool(runtime, TOOL, ARGS, output, **request)
            assert executed.agent_core == core
            registered, = [item for item in executed.tools if item.name == TOOL]
            assert all(registered.params[key] == config[key] for key in ("ssh_host", "ssh_port", "ssh_user", "init_path"))
            model_input = json.dumps(wire)
            assert output in model_input and other not in model_input
            assert all(secret not in response.text and secret not in model_input for secret in secrets)
            if config is temporary:
                assert executed.origin == "SYSTEM" and '"type": "workbench_config_resolved"' in response.text

        wrong_config = {**temporary, "password": wrong_password}
        denied, executed, wire = run_official_tool(runtime, TOOL, ARGS, None, **workbench_mount(skill_id, wrong_config))
        assert executed.agent_core == core
        model_input = json.dumps(wire)
        assert "Authentication failed" in model_input
        assert temporary_output not in model_input and published_output not in model_input
        assert all(secret not in denied.text and secret not in model_input for secret in secrets)
        assert all(secret not in caplog.text for secret in secrets)

        expected_shell = [("shell",), ("command", "cd ~"), ("command", COMMAND)]
        assert published_wire == [("auth", published["ssh_user"], True), *expected_shell]
        assert workbench_wire == [
            ("auth", temporary["ssh_user"], True), *expected_shell, ("auth", temporary["ssh_user"], False),
        ]
        assert draft_wire == []

        with runtime.storage["sessions"]() as db:
            tools = db.scalars(select(ToolInstance).where(ToolInstance.tool_id == tool_id)).all()
            assert len(tools) == 2 and all(row.enabled and row.agent_id == runtime.agent_id for row in tools)
            assert {row.version_no: row.params for row in tools} == {0: draft, version: published}
            skills = db.scalars(select(SkillInstance).where(SkillInstance.skill_id == skill_id)).all()
            assert len(skills) == 2 and {row.version_no for row in skills} == {0, version}
            assert all(row.enabled and row.agent_id == runtime.agent_id and row.uses_shared_tool_config
                       and row.config_values is None for row in skills)

        record_property("ssh_boundary", json.dumps({
            "core": core, "version": version, "published": published_wire, "workbench": workbench_wire,
            "draft": draft_wire,
        }))
