# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Small deployment exception catalog and recoverable, opt-in mode switching."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
from contextlib import nullcontext
import time
import uuid
from urllib.parse import urlsplit

import httpx
import yaml
from jsonschema import Draft202012Validator

import real_ui_campaign as ui
from local_preflight import env_file, yaml_file
from recovery_io import protected_write
from daily_recovery import (CORE_KEY, DEFAULT_CORE, JIUWEN_MODE, TFP_MODE, TFP_MONITORING, configuration_paths, current_retry,
                            pending_retry_allowed, plain)
from suite_runtime import BatchLock, deployment_lock, finalize, fingerprint, logged, now, render_report, save

CATALOG = "test-e2e/infra/config/deployment-exceptions.yaml"
MARKER = "state/deployment-exceptions/pending.json"
A2A_TIMEOUT_KEY = "A2A_AGENT_INVOCATION_TIMEOUT_SECONDS"
A2A_RETRY_PROFILE = "a2a-retry-timeout"
A2A_RETRY_CASES = {"CTR-038", "CTR-043"}
A2A_DEFAULT_TIMEOUT = 900.0
TFP_CASES = {"TFP-D3-001", "TFP-D4-001"}
TFP_OVERRIDE = "test-e2e/infra/config/compose.tfp.override.yaml"
TFP_CONTAINER_MODE = {**TFP_MODE, "NEXENT_SANDBOX_DEFAULT_LEVEL": "docker",
                      "ENABLE_TELEMETRY": "true", "MONITORING_PROVIDER": "langfuse", **TFP_MONITORING}
ISOLATED_CORE_REASON = "Core acceptance requires a single Case run on a separately configured isolated deployment"
CORE_PHASES = {"both": ("local", "jiuwen"), "roundtrip": ("local", "jiuwen", "restore-local")}


def checked_yaml(path, schema):
    class UniqueLoader(yaml.SafeLoader):
        pass

    def mapping(loader, node):
        result = {}
        for key, value in node.value:
            name = loader.construct_object(key)
            if name in result:
                raise ValueError("Duplicate key in " + path.name)
            result[name] = loader.construct_object(value)
        return result

    UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, mapping)
    value = yaml.load(path.read_text(encoding="utf-8"), Loader=UniqueLoader)
    if list(Draft202012Validator(json.loads(schema.read_text(encoding="utf-8"))).iter_errors(value)):
        raise ValueError("Invalid deployment configuration: " + path.name)
    return value


def catalog(repo, records=None):
    path = repo / CATALOG
    if not path.exists():
        return {"profiles": {}, "cases": {}, "recovery_cases": [], "isolated_core_cases": [], "dual_core_cases": {}}
    value = checked_yaml(path, path.with_suffix(".schema.json"))
    if set(value["cases"].values()) - set(value["profiles"]):
        raise ValueError("Deployment exception references an unknown profile")
    tfp_cases = {key for key, profile in value["cases"].items() if profile == "tfp"}
    isolated = set(value.setdefault("isolated_core_cases", []))
    dual = value.setdefault("dual_core_cases", {})
    if (isolated | set(dual)) & value["cases"].keys() or isolated & dual.keys():
        raise ValueError("A Core Case can only be assigned to one deployment policy")
    if dual and "jiuwen" not in value["profiles"]:
        raise ValueError("Dual Core Cases require the Jiuwen deployment profile")
    for profile, definition in value["profiles"].items():
        environment = definition["environment"]
        if profile == "tfp":
            if environment != TFP_MODE or not tfp_cases <= TFP_CASES:
                raise ValueError("Invalid TFP deployment profile or Case selection")
        elif profile == "jiuwen":
            if environment != JIUWEN_MODE:
                raise ValueError("Invalid Jiuwen deployment profile")
        elif TFP_MODE.keys() & environment.keys():
            raise ValueError("Core and TFP deployment settings require the corresponding profile")
        if profile == A2A_RETRY_PROFILE:
            selected = {key for key, mode in value["cases"].items() if mode == profile}
            if set(environment) != {A2A_TIMEOUT_KEY} or not selected <= A2A_RETRY_CASES:
                raise ValueError("Invalid A2A retry deployment profile or Case selection")
        elif A2A_TIMEOUT_KEY in environment:
            raise ValueError("The A2A timeout override requires the A2A retry profile")
    # Kept only for readers of older catalog versions; never schedules or gates recovery.
    value.setdefault("recovery_cases", [])
    if records is not None:
        available = {record["case_id"] for record in records}
        missing = (set(value["cases"]) | isolated | set(dual)) - available
        if missing:
            raise ValueError("Deployment exceptions reference unknown Case IDs: " + ", ".join(sorted(missing)))
    return value


def groups(records, rules, *, shared=False):
    result = {}
    isolated = set(rules.get("isolated_core_cases", ())) if shared else set()
    for record in records:
        # Inactive historical Cases never cause a deployment switch.
        case_id = record["case_id"]
        if record["status"] == "active" and case_id in rules.get("dual_core_cases", {}):
            for phase in CORE_PHASES[rules["dual_core_cases"][case_id]]:
                result.setdefault(phase, []).append(record)
            continue
        profile = rules["cases"].get(case_id, "local") if record["status"] == "active" else "local"
        if record["status"] == "active" and case_id in isolated:
            profile = "isolated-core"
        result.setdefault(profile, []).append(record)
    # TFP changes monitoring and mounts a workspace until baseline restoration.
    profiles = [profile for profile in rules["profiles"] if profile != "tfp"]
    return {key: result[key] for key in ["local", *profiles, "tfp", "isolated-core", "restore-local"] if key in result}


def core_result(record, phases, variants, *, cleanup_failed=False):
    """Aggregate one logical case while retaining each phase's original result."""
    case_id = record["case_id"]
    missing = [phase for phase in phases if phase not in variants]
    failed = next((row for phase in phases if (row := variants.get(phase))
                   and row["result"] not in {"PASS", "NOT_EXECUTED"}), None)
    complete = all(phase in variants and variants[phase]["result"] == "PASS" for phase in phases)
    if failed:
        status = failed["result"]
        reason = failed.get("reason") or "A required Core phase did not pass"
    elif not complete:
        status = "BLOCKED_BY_DEPENDENCY"
        reason = "Required Core phases did not complete: " + ", ".join(
            phase for phase in phases if phase in missing or variants[phase]["result"] == "NOT_EXECUTED")
    else:
        status, reason = "PASS", None
    acceptance = "INCOMPLETE"
    if complete and not cleanup_failed:
        acceptance = ("MAPPED_EXECUTION_PASSED" if all(
            row.get("acceptance_status") == "MAPPED_EXECUTION_PASSED" for row in variants.values()) else "UNREVIEWED")
    evidence = [f"profiles/{phase}/cases/{case_id}/receipt.json" for phase in phases if phase in variants]
    if cleanup_failed:
        evidence.append(f"restore-local/logs/{case_id}-cleanup.log")
    return {"case_id": case_id, "stage": record["stage"],
            "result": "CLEANUP_FAILED" if cleanup_failed and status == "PASS" else status, "reason": reason,
            "test_result": status, "execution_status": status, "acceptance_status": acceptance,
            "cleanup_exit_code": max([int(cleanup_failed), *(row.get("cleanup_exit_code") or 0 for row in variants.values())]),
            "deployment_profile": "dual-core", "deployment_variants": variants,
            "evidence": evidence}


CORE_FIXTURE_CLEANUP = """\
import subprocess, sys
from pathlib import Path

kind, path, *args = sys.argv[1:]
target = Path(path)
script = target.with_suffix(".py")
state = target.with_suffix(".json")
if state.exists():
    if kind == "ui":
        subprocess.run([sys.executable, script, "refresh-session", state], check=True)
        command = [sys.executable, script, "cleanup", state]
    else:
        native, text, tenant, actor = args
        command = [sys.executable, script, native, text, tenant,
                   "cleanup", actor, state, target.with_name(target.name + "-provider.py")]
    subprocess.run(command, check=True)
script.unlink(missing_ok=True)
if kind == "ui":
    if target.parent.is_dir():
        target.parent.rmdir()
else:
    target.with_name(target.name + "-provider.py").unlink(missing_ok=True)
    target.with_suffix(".progress.json").unlink(missing_ok=True)
"""


def cleanup_core_resources(directory, selected, repo, env, timeout):
    """Release campaign-owned cross-phase fixtures on the restored deployment."""
    suffix = hashlib.sha256(str(directory).encode()).hexdigest()[:24]
    paths = {}
    if ui.CASE in selected:
        paths[ui.CASE] = ("ui", ui.clone_path(directory), [])
    marker = directory / "core-state/JIUWEN-RELEASE-D3-001-cleanup.json"
    if "JIUWEN-RELEASE-D3-001" in selected and marker.is_file():
        state = json.loads(marker.read_text(encoding="utf-8"))
        paths["JIUWEN-RELEASE-D3-001"] = (
            "release", f"/mnt/nexent/.nexent-e2e-jiuwen-release-{suffix}", [*state["values"], state["actor"]])
    failures = set()
    for case_id, (kind, path, values) in paths.items():
        if kind == "ui":
            try:
                ui.restore_clone(repo, directory)
            except (OSError, subprocess.SubprocessError):
                failures.add(case_id)
                continue
        command = ["docker", "exec", "-e", "PYTHONPATH=/opt:/opt/backend", "-w", "/opt/backend", "nexent-management",
                   "/opt/backend/.venv/bin/python", "-c", CORE_FIXTURE_CLEANUP, kind, path, *values]
        if logged(command, repo, env, directory / "restore-local/logs" / f"{case_id}-cleanup.log", timeout):
            failures.add(case_id)
        elif kind == "release":
            marker.unlink()
        elif kind == "ui":
            (directory / "core-state/real-ui-clone.json").unlink(missing_ok=True)
            (directory / "core-state" / f"{ui.CASE}.json").unlink(missing_ok=True)
            source = directory / "core-state/real-ui-source"
            if (source / "files.json").is_file() or (source / "runtime/resolved-assets.yaml").is_file():
                cleanup = ui.source_command(repo, env["NEXENT_TEST_HOME"], directory, "cleanup")
                if logged(cleanup, repo, env, directory / "restore-local/logs" / f"{case_id}-source-cleanup.log", timeout):
                    failures.add(case_id)
    return failures


def enabled(repo, home):
    path = home / "config/deployment-switch.yaml"
    return path.exists() and checked_yaml(path, repo / "test-e2e/infra/config/deployment-switch.schema.json")["enabled"]


def assert_recovered(home, *, allow_retry=False):
    if (home / MARKER).exists() or (home / MARKER).is_symlink():
        if allow_retry and pending_retry_allowed(home):
            return
        raise RuntimeError("Pending deployment-mode recovery; inspect state/deployment-exceptions/pending.json")


def mock_product_url(env):
    host = env.get("NEXENT_TEST_ASSETS_CONTAINER_HOST", "").strip()
    try:
        port = int(env.get("NEXENT_EXT_KNOWLEDGE_MOCK_PORT", "30090"))
    except ValueError:
        raise ValueError("Invalid controlled Mock port") from None
    url = f"http://{host}:{port}"
    try:
        parsed = urlsplit(url)
        parsed.port
    except ValueError:
        raise ValueError("Invalid controlled Mock host") from None
    if not host or any(c.isspace() for c in host) or any(c in host for c in "/?#@") or not 1 <= port <= 65535:
        raise ValueError("Configure a container-reachable controlled Mock host and port")
    if not parsed.hostname:
        raise ValueError("Invalid controlled Mock host")
    return url


def patch_env(content, updates):
    """Replace allowed settings without evaluating shell or rewriting unrelated bytes."""
    text = content.decode("utf-8")
    for key, value in updates.items():
        pattern = re.compile(r"^(?:export\s+)?" + re.escape(key) + r"=.*$", re.MULTILINE)
        if len(pattern.findall(text)) > 1:
            raise ValueError("Duplicate deployment environment key: " + key)
        replacement = key + "=" + value
        if pattern.search(text):
            text = pattern.sub(lambda _: replacement, text)
        else:
            text = text.rstrip("\n") + "\n" + replacement + "\n"
    return text.encode("utf-8")


def tfp_deploy_settings(settings, content):
    """Append monitoring to the effective Docker deploy command for this group only."""
    config = yaml.safe_load(content)
    if not isinstance(config, dict) or not isinstance(config.get("components"), list):
        raise ValueError("TFP requires the persisted Docker deployment configuration")
    commands = [list(command) for command in settings["hooks"]["deploy"]]
    docker_commands = [command for command in commands if any(
        token.replace("\\", "/").endswith("deploy/docker/deploy.sh") for token in command)]
    if len(docker_commands) != 1 or "--local-config" in docker_commands[0]:
        raise ValueError("TFP requires one standard Docker deploy hook")
    command = docker_commands[0]
    components = (command[command.index("--components") + 1].split(",")
                  if "--components" in command else config["components"])
    sandbox = (command[command.index("--sandbox-mode") + 1]
               if "--sandbox-mode" in command else config.get("sandboxMode"))
    if "application" not in components or sandbox not in {"lightweight", "full"}:
        raise ValueError("TFP requires the application and a compatible Docker sandbox")
    components = list(dict.fromkeys([*components, "monitoring"]))
    for flag, value in (("--components", ",".join(components)), ("--monitoring-provider", "langfuse")):
        if flag in command:
            command[command.index(flag) + 1] = value
        else:
            command.extend([flag, value])
    return {**settings, "hooks": {**settings["hooks"], "deploy": commands}}


def apply_tfp_workspace(repo, workspace, env, directory, timeout):
    """Recreate only the Runtime after proving the existing Compose configuration."""
    compose_env = {**env, "NEXENT_TFP_WORKSPACE": workspace.as_posix()}
    apply_runtime_overlay(repo, repo / TFP_OVERRIDE, compose_env, directory, timeout, "TFP")


def apply_runtime_overlay(repo, override, compose_env, directory, timeout, name):
    """Allow only a reproducible Runtime from this checkout, without building or pulling."""
    service = "nexent-runtime"
    compose_dir = repo / "deploy/docker/compose"
    bases = {str(compose_dir / filename) for filename in ("docker-compose.yml", "docker-compose.prod.yml")}
    try:
        inspected = json.loads(subprocess.check_output(["docker", "inspect", service], cwd=repo, text=True,
                                                       stderr=subprocess.PIPE, timeout=20))[0]
        labels = inspected["Config"]["Labels"]
        base = labels.get("com.docker.compose.project.config_files")
        if (labels.get("com.docker.compose.project") != "nexent"
                or labels.get("com.docker.compose.service") != service or base not in bases):
            raise RuntimeError(f"{name} overlay requires the Runtime from this checkout's standard Nexent Compose project")
        command = ["docker", "compose", "--project-name", "nexent", "--env-file", str(repo / "deploy/env/.env"),
                   "--env-file", str(repo / "deploy/docker/.env.generated"), "-f", base]
        rendered = subprocess.check_output([*command, "config", "--hash", service], cwd=repo, env=compose_env,
                                           stderr=subprocess.PIPE, text=True, timeout=30).split()
        if len(rendered) != 2 or rendered != [service, labels.get("com.docker.compose.config-hash")]:
            raise RuntimeError(f"{name} overlay cannot reproduce the running Runtime's base Compose configuration")
    except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError, IndexError):
        raise RuntimeError(f"{name} could not verify the running Runtime's base Compose configuration") from None
    log = directory / "logs" / ("tfp-workspace.log" if name == "TFP" else "jiuwen-docx.log")
    code = logged([*command, "-f", str(override), "up", "-d", "--no-deps", "--no-build", "--pull", "never",
                   service], repo, compose_env, log, timeout)
    if code:
        raise RuntimeError(f"{name} Runtime overlay failed; inspect logs/{log.name}")


def link_or_copy(source, destination):
    """Keep original evidence paths valid without duplicating binaries on one disk."""
    try:
        os.link(source, destination)
    except OSError:
        shutil.copy2(source, destination)


def tfp_prerequisite(env, home, settings, deploy_config):
    """Check the private inputs before touching the shared deployment."""
    try:
        url = urlsplit(env.get("NEXENT_TFP_LANGFUSE_URL", ""))
        port = url.port
        if (url.scheme not in {"http", "https"} or not url.hostname
                or port == 0 or url.username is not None or url.query or url.fragment):
            raise ValueError
    except ValueError:
        return "Configure the test project's NEXENT_TFP_LANGFUSE_URL in config/daily.env"
    if env.get("NEXENT_TFP_LANGFUSE_API_VERSION", "v1") not in {"v1", "v2"}:
        return "NEXENT_TFP_LANGFUSE_API_VERSION must be v1 or v2"
    keys, problems = env_file(home / "config/secrets.env")
    if problems or not all(keys.get(key) for key in ("TFP_TRACE_PUBLIC_KEY", "TFP_TRACE_SECRET_KEY")):
        return "Configure TFP_TRACE_PUBLIC_KEY and TFP_TRACE_SECRET_KEY in config/secrets.env"
    users, problems = yaml_file(home / "config/users.yaml")
    entries = users.get("users")
    identities = {item.get("id"): item for item in entries if isinstance(item, dict)} if isinstance(entries, list) else {}
    if problems or any(not identities.get(alias, {}).get("username")
                       or not keys.get(identities[alias].get("password_env_key", ""))
                       for alias in ("tenant_a_admin", "tenant_b_user")):
        return "Configure both TFP fixture identities and their passwords in the test home"
    try:
        tfp_deploy_settings(settings, deploy_config)
    except (IndexError, KeyError, TypeError, ValueError, yaml.YAMLError):
        return "TFP requires the standard Docker deploy hook and compatible persisted Docker sandbox options"
    return None


class ModeSwitch:
    """Snapshot private config before mutation; leave a recovery marker on unsafe exit."""
    def __init__(self, repo, home, directory, settings, env, hook):
        self.repo, self.home, self.directory = repo, home, directory
        self.settings, self.env, self.hook = settings, env, hook
        self.paths = configuration_paths(repo, home)
        self.backup = home / "runtime/deployment-switch-backups" / directory.name
        self.originals = {}
        self.baseline_values = {}
        self.switched = False
        self.a2a_retry_requested = False
        self.a2a_override = None
        self.tfp_requested = False
        self.tfp_switched = False
        self.jiuwen_requested = False
        self.docx_image = None
        self.local_image = None
        self.jiuwen_switched = False
        self.tfp_baseline = {}
        self.tfp_baseline_mount = None
        self.tfp_workspace = home / "runtime/tfp-workspaces" / directory.name
        self.retry = None
        self.marker_digest = None

    def snapshot(self, *, allow_retry=False):
        assert_recovered(self.home, allow_retry=allow_retry)
        if self.tfp_requested:
            self.paths = configuration_paths(self.repo, self.home, monitoring=True)
        self.retry = current_retry(self.home) if allow_retry else None
        values, problems = env_file(self.paths[0])
        if problems or values.get("ENABLE_AIDP_KNOWLEDGE", "false").lower() not in {"false", "0", "no", "off"}:
            raise RuntimeError("Deployment campaign must start from the configured Local baseline")
        self.baseline_values = {key: value for key, value in values.items()
                                if key in {"ENABLE_AIDP_KNOWLEDGE", "MODEL_ENGINE_ENABLED", "AIDP_SERVER_URL",
                                           "AIDP_API_KEY", "AIDP_TENANT_ID", A2A_TIMEOUT_KEY, CORE_KEY}}
        if not self.settings["hooks"].get("deploy") or not self.settings["hooks"].get("preflight"):
            raise RuntimeError("Mode switching requires explicit deploy and preflight hooks")
        self.backup.mkdir(parents=True, mode=0o700)
        metadata = []
        for index, path in enumerate(self.paths):
            if path.is_symlink():
                raise ValueError("Deployment configuration cannot be a symlink")
            content = path.read_bytes() if path.exists() else None
            self.originals[path] = content
            if content is not None:
                protected_write(self.backup / str(index), content)
            metadata.append({"path": str(path), "backup": str(index), "existed": content is not None,
                             "sha256": hashlib.sha256(content).hexdigest() if content is not None else None})
        save(self.backup / "index.json", {"files": metadata})
        save(self.home / MARKER, {"batch": str(self.directory), "backup": str(self.backup),
                                 "status": "PREPARED", "owner_pid": os.getpid(), "files": metadata,
                                 "jiuwen_requested": self.jiuwen_requested})
        self.marker_digest = hashlib.sha256((self.home / MARKER).read_bytes()).hexdigest()
        if self.retry is not None:
            self.retry.record("ADOPTED_BY_REDEPLOY", batch=str(self.directory))

    def complete(self):
        marker = self.home / MARKER
        if marker.is_symlink() or hashlib.sha256(marker.read_bytes()).hexdigest() != self.marker_digest:
            raise RuntimeError("Deployment recovery journal changed during the campaign")
        if self.retry is not None:
            self.retry.record("RECOVERED", batch=str(self.directory))
        marker.unlink()

    def apply(self, profile, updates):
        if profile == A2A_RETRY_PROFILE:
            # Management reads a live system setting. Re-rendering .env cannot change it.
            original = float(self.baseline_values[A2A_TIMEOUT_KEY])
            target = float(updates[A2A_TIMEOUT_KEY])
            if self._a2a_snapshot_timeout() != original:
                raise RuntimeError("A2A timeout changed since Local verification")
            if original != target:
                # Record the original before PATCH, including a lost response after commit.
                protected_write(self.backup / "a2a-pending.json",
                                json.dumps({"original": original, "target": target}).encode())
                self.a2a_override = target
                asyncio.run(self._set_a2a_timeout(target))
            self.verify(updates, profile)
            return
        deploy_settings = self.settings
        if profile == "tfp":
            deploy_settings = tfp_deploy_settings(self.settings, self.originals[self.paths[5]])
            workspace = plain(self.tfp_workspace)
            if not re.fullmatch(r"(?:[A-Za-z]:)?/[a-zA-Z0-9/._+-]+", workspace.as_posix()):
                raise RuntimeError("The TFP workspace path cannot be rendered as a Docker bind mount")
            workspace.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            workspace.mkdir(mode=0o700)
            self.tfp_switched = True
        self.switched = True  # Set before the first write so any partial failure restores.
        if profile == "jiuwen":
            self.jiuwen_switched = True
        original = self.originals[self.paths[0]]
        protected_write(self.paths[0], patch_env(original, updates))
        if profile == "tfp":
            monitoring = self.paths[4]
            protected_write(monitoring, patch_env(monitoring.read_bytes() if monitoring.exists() else b"",
                                                TFP_MONITORING))
        config = yaml.safe_load(self.originals[self.paths[3]].decode("utf-8"))
        config.setdefault("features", {})["aidp_knowledge"] = updates.get("ENABLE_AIDP_KNOWLEDGE", "false") == "true"
        protected_write(self.paths[3], yaml.safe_dump(config, allow_unicode=True, sort_keys=False).encode())
        self.hook("deploy", deploy_settings, self.repo, self.home, self.directory / profile, self.env)
        if profile == "tfp":
            apply_tfp_workspace(self.repo, self.tfp_workspace, self.env, self.directory / profile,
                                self.settings["command_timeout_seconds"])
        if profile == "jiuwen" and self.docx_image and self.docx_image != self.local_image:
            apply_runtime_overlay(self.repo, Path(__file__).resolve().parents[1] / "config/compose.jiuwen-docx.override.yaml",
                                  self.env, self.directory / profile, self.settings["command_timeout_seconds"], "Jiuwen")
        self.hook("preflight", self.settings, self.repo, self.home, self.directory / profile, self.env)
        self.verify(updates, profile)

    async def _gateway_json(self, identity, path, *, changes=None):
        # The launcher imports from infra/tools, while workers also load infra/automation.
        automation = str(Path(__file__).resolve().parent.parent / "automation")
        if automation not in sys.path:
            sys.path.insert(0, automation)
        from shared.auth import configured_user, request_session

        gateway = self.env.get("NEXENT_NORTHBOUND_URL", "http://localhost:5013").rstrip("/")
        record, password = configured_user(identity, home=self.home)
        async with httpx.AsyncClient(base_url=gateway + "/api", timeout=5, trust_env=False) as api:
            token, _ = await request_session(api, record["username"], password)
            headers = {"Authorization": f"Bearer {token}"}
            if changes is None:
                response = await api.get(path, headers=headers)
            else:
                response = await api.patch(path, headers=headers, json={"changes": changes})
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                raise ValueError("Gateway response must be an object")
            return payload

    async def _gateway_deployment_mode(self):
        return await self._gateway_json("tenant_a_admin", "/tenant_config/deployment_version")

    async def _set_a2a_timeout(self, seconds):
        result = await self._gateway_json("super_admin", "/system_configurations",
                                          changes={A2A_TIMEOUT_KEY: seconds})
        if result.get("saved") is not True:
            raise RuntimeError("Gateway did not confirm A2A timeout update")

    def restore_a2a(self):
        if self.a2a_override is None:
            return
        original = float(self.baseline_values[A2A_TIMEOUT_KEY])
        current = self._a2a_snapshot_timeout()
        if current == self.a2a_override:
            asyncio.run(self._set_a2a_timeout(original))
            current = self._a2a_snapshot_timeout()
        if current != original:
            raise RuntimeError(f"Cannot restore {A2A_TIMEOUT_KEY}: expected {original}, actual {current}")
        save(self.directory / A2A_RETRY_PROFILE / "timeout-restoration.json",
             {"original": original, "actual": current, "verified_at": now()})
        (self.backup / "a2a-pending.json").unlink()
        self.a2a_override = None

    @staticmethod
    def _a2a_snapshot_timeout():
        """Read the same validated DB snapshot used by Management, without writing it."""
        probe = """
from infrastructure.system_configuration.database import configuration_database
from infrastructure.system_configuration.repository import SystemConfigurationRepository
with configuration_database.session() as session:
    snapshot = SystemConfigurationRepository().load_snapshot(session, read_only=True)
    print(snapshot.get("A2A_AGENT_INVOCATION_TIMEOUT_SECONDS"))
"""
        value = subprocess.check_output(
            ["docker", "exec", "nexent-management", "python", "-c", probe],
            text=True, timeout=20)
        return float(value.strip())

    def verify(self, updates, label):
        """Prove runtime flags through the authenticated Gateway and container state."""
        expected_aidp = updates.get("ENABLE_AIDP_KNOWLEDGE", "false") == "true"
        last = "unreachable"
        for _ in range(30):
            try:
                data = asyncio.run(self._gateway_deployment_mode())
                containers = json.loads(subprocess.check_output(
                    ["docker", "inspect", "nexent-management", "nexent-runtime"],
                    text=True, timeout=20))
                expected = {"ENABLE_AIDP_KNOWLEDGE": str(expected_aidp).lower(),
                            "MODEL_ENGINE_ENABLED": updates.get("MODEL_ENGINE_ENABLED",
                                                                 self.baseline_values.get("MODEL_ENGINE_ENABLED", "false"))}
                expected.update({key: value for key, value in updates.items()
                                 if key in {"AIDP_SERVER_URL", "AIDP_TENANT_ID", "AIDP_API_KEY"}})
                actual = [dict(item.split("=", 1) for item in container["Config"]["Env"] if "=" in item)
                          for container in containers]
                a2a_timeout = None
                a2a_matched = True
                if self.a2a_retry_requested:
                    management = next((values for container, values in zip(containers, actual)
                                       if container["Name"] == "/nexent-management"), None)
                    expected_timeout = float(updates.get(
                        A2A_TIMEOUT_KEY, self.baseline_values.get(A2A_TIMEOUT_KEY, A2A_DEFAULT_TIMEOUT)))
                    if management is not None:
                        a2a_timeout = self._a2a_snapshot_timeout()
                    # The previous Management may be missing or stale before Daily deploys.
                    a2a_matched = a2a_timeout is not None and (label == "local" or a2a_timeout == expected_timeout)
                differences = []
                if not a2a_matched:
                    differences.append(f"{A2A_TIMEOUT_KEY} expected {expected_timeout}, actual {a2a_timeout}")
                gateway_aidp = data.get("enable_aidp_knowledge")
                if gateway_aidp is not expected_aidp:
                    observed = gateway_aidp if isinstance(gateway_aidp, bool) else "missing/invalid"
                    differences.append(f"Gateway ENABLE_AIDP_KNOWLEDGE expected {expected_aidp}, actual {observed}")
                for container, values in zip(containers, actual):
                    for key, value in expected.items():
                        flag = key in {"MODEL_ENGINE_ENABLED", "ENABLE_AIDP_KNOWLEDGE"}
                        observed = values.get(key, "false" if flag else "")
                        if observed != value:
                            detail = f"{container['Name']} {key}"
                            if flag and observed in {"true", "false"}:
                                detail += f" expected {value}, actual {observed}"
                            differences.append(detail)
                tfp_expected = ({name: TFP_CONTAINER_MODE for name in ("/nexent-management", "/nexent-runtime")}
                                if label == "tfp" else self.tfp_baseline if label == "restore-local" else {})
                tfp_actual = {container["Name"]: {key: values.get(key) for key in TFP_CONTAINER_MODE}
                              for container, values in zip(containers, actual)
                              if container["Name"] in {"/nexent-management", "/nexent-runtime"}}
                tfp_matched = all(tfp_actual.get(name) == values for name, values in tfp_expected.items())
                expected_core = updates.get(CORE_KEY, self.baseline_values.get(CORE_KEY, DEFAULT_CORE))
                core_matched = (not self.jiuwen_requested or
                                (data.get("agent_core") == expected_core and
                                 all(name in tfp_actual and (tfp_actual[name][CORE_KEY] or DEFAULT_CORE) == expected_core
                                     for name in ("/nexent-management", "/nexent-runtime"))))
                runtime, runtime_env = next(((container, values) for container, values in zip(containers, actual)
                                             if container["Name"] == "/nexent-runtime"), ({}, {}))
                if self.docx_image:
                    image = runtime_env.get("NEXENT_SANDBOX_DOCKER_IMAGE")
                    if label == "local":
                        self.local_image = image
                    elif label in {"jiuwen", "restore-local"} and image != (
                            self.docx_image if label == "jiuwen" else self.local_image):
                        differences.append("Runtime sandbox image")
                workspace = runtime_env.get("AGENT_WORKSPACE_ROOT", "/mnt/nexent/workdir")
                mount = next(((item.get("Type"), item.get("Source"), item.get("RW"))
                              for item in runtime.get("Mounts", []) if item.get("Destination") == workspace), None)
                if label == "tfp":
                    path = self.tfp_workspace.as_posix()
                    tfp_matched = tfp_matched and workspace == path and mount == ("bind", path, True)
                if label == "restore-local" and self.tfp_switched:
                    tfp_matched = tfp_matched and self.tfp_baseline_mount == (workspace, mount)
                    tfp_matched = tfp_matched and all(item.get("Destination") != self.tfp_workspace.as_posix()
                                                     for item in runtime.get("Mounts", []))
                if not core_matched:
                    for name, core in [("Gateway", data.get("agent_core")), *(
                            (name, values[CORE_KEY] or DEFAULT_CORE) for name, values in tfp_actual.items())]:
                        if core != expected_core:
                            observed = core if core in (DEFAULT_CORE, "jiuwen") else "missing/invalid"
                            differences.append(f"{name} {CORE_KEY} expected {expected_core}, actual {observed}")
                    if len(tfp_actual) != 2:
                        differences.append("missing Management or Runtime container")
                if not tfp_matched:
                    differences.append("TFP container settings or workspace mount")
                if not differences:
                    if label == "local" and self.a2a_retry_requested:
                        self.baseline_values[A2A_TIMEOUT_KEY] = str(a2a_timeout)
                    if label == "local" and self.tfp_requested:
                        self.tfp_baseline = tfp_actual
                        self.tfp_baseline_mount = workspace, mount
                    save(self.directory / label / "mode-verification.json", {
                        "aidp_enabled": expected_aidp, "modelengine_enabled": expected["MODEL_ENGINE_ENABLED"],
                        **({"agent_core": expected_core} if self.jiuwen_requested else {}),
                        **({"tfp_mode_verified": True} if label == "tfp" else {}),
                        **({"a2a_invocation_timeout_seconds": a2a_timeout} if self.a2a_retry_requested else {}),
                        "containers_verified": [container["Name"] for container in containers], "verified_at": now()})
                    return
                last = "mode mismatch: " + ", ".join(differences)
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                last = f"Gateway returned HTTP {status}"
                if status in {400, 401, 403, 404}:
                    break
            except (httpx.RequestError, OSError, subprocess.SubprocessError):
                last = "unreachable"
            except ValueError:
                last = "invalid response"
            time.sleep(1)
        raise RuntimeError("Product deployment mode verification failed: " + last)

    def restore_configuration(self):
        for path, content in self.originals.items():
            if content is not None:
                protected_write(path, content)
            else:
                path.unlink(missing_ok=True)

    def restore(self):
        self.restore_a2a()
        self.restore_configuration()
        if self.switched:
            self.hook("deploy", self.settings, self.repo, self.home, self.directory / "restore-local", self.env)
        try:
            self.hook("preflight", self.settings, self.repo, self.home, self.directory / "restore-local", self.env)
            self.verify(self.baseline_values, "restore-local")
        finally:
            # Deployment can re-render saved files even when readiness checks fail.
            self.restore_configuration()
        save(self.directory / "restoration.json", {"status": "RESTORED", "at": now(), "backup": str(self.backup)})
        self.switched = False


def execute_campaign(repo, home, records, settings, *, daily, publish_latest, execute_one, all_records, hook, machine_env,
                     validation_report=None, on_batch_created=None):
    """Run only selected exceptions, restore Local on failure, and finalize once."""
    from report_ownership import enrich

    rules = catalog(repo, all_records)
    selected = groups(records, rules, shared=True)
    if not enabled(repo, home):
        raise RuntimeError("Deployment exceptions selected; explicitly enable config/deployment-switch.yaml")
    assert_recovered(home, allow_retry=daily)
    directory = home / "runs/repository-daily" / ("deployment-" + now().replace(":", "") + "-" + uuid.uuid4().hex[:8])
    directory.mkdir(parents=True, mode=0o700)
    if on_batch_created is not None:
        on_batch_created(directory)
    env = machine_env(home, repo)
    state = {"status": "RUNNING", "started_at": now(), "stages": {f"D{i}": "PENDING" for i in range(7)}}
    provenance = {**fingerprint(repo), "batch_mode": "daily" if daily else "run", "deployment_campaign": True}
    report_records, warnings = enrich(repo, records, provenance["head"])
    save(directory / "plan.json", {"cases": records})
    save(directory / "provenance.json", provenance)
    save(directory / "report-ownership.json", {
        "head": provenance["head"], "warnings": warnings, "cases": report_records})
    save(directory / "deployment-plan.json", {key: [r["case_id"] for r in group] for key, group in selected.items()})
    save(directory / "status.json", state)
    save(directory / "pipeline.json", settings)
    if validation_report is not None:
        save(directory / "asset-validation.json", validation_report)
    switch = ModeSwitch(repo, home, directory, settings, env, hook)
    dual_policy = rules.get("dual_core_cases", {})
    dual = {r["case_id"]: (r, CORE_PHASES[dual_policy[r["case_id"]]])
            for r in records if r["status"] == "active" and r["case_id"] in dual_policy}
    variant_rows = {case_id: {} for case_id in dual}
    started_dual, failed_cleanup = set(), set()
    rows, error, recovery_error = [], None, None
    stage_cases = {stage: {record["case_id"] for record in records if record["stage"] == stage}
                   for stage in ("D1", "D2", "D3", "D4", "D5")}
    restoration_ok = deployment_started = False
    old_handler = signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    print(f"Deployment campaign: {directory}", flush=True)

    def update_case_stages(*, terminal=False):
        results = {row["case_id"]: row["result"] for row in rows}
        # An aggregate Core result can hide a missing or interrupted phase.
        for case_id in results.keys() & dual.keys():
            variants = variant_rows[case_id]
            phase_results = {row["result"] for row in variants.values()}
            if not phase_results - {"NOT_EXECUTED"}:
                results[case_id] = "NOT_EXECUTED"
            elif phase_results & {"NOT_EXECUTED", "INTERRUPTED"} or (
                    phase_results == {"PASS"} and len(variants) < len(dual[case_id][1])):
                results[case_id] = "INTERRUPTED"

        started = {case_id for case_id, result in results.items() if result != "NOT_EXECUTED"}
        completed = {case_id for case_id in started if results[case_id] != "INTERRUPTED"}
        for stage, expected in stage_cases.items():
            if not expected:
                continue
            if expected <= completed:
                state["stages"][stage] = "COMPLETE"
            elif expected & started:
                state["stages"][stage] = "INTERRUPTED" if terminal else "RUNNING"
            else:
                state["stages"][stage] = "NOT_EXECUTED" if terminal else "PENDING"

    def child(label, group, *, blocked_reason=None):
        child_dir = directory / "profiles" / label
        seen = set()

        def record_result(row):
            if row["case_id"] not in seen:
                case_id = row["case_id"]
                if case_id in dual:
                    variant_rows[case_id][label] = {**row, "deployment_profile": label}
                    seen.add(case_id)
                    receipt = child_dir / "cases" / case_id / "receipt.json"
                    if not receipt.exists():
                        save(receipt, row)
                    save(directory / "profiles" / label / "core-results.json",
                         {key: value[label] for key, value in variant_rows.items() if label in value})
                    return
                for section in ("cases", "logs"):
                    source = child_dir / section / (case_id if section == "cases" else case_id + ".log")
                    if source.exists():
                        destination = directory / section / source.name
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        if source.is_dir():
                            shutil.copytree(source, destination, copy_function=link_or_copy)
                        else:
                            link_or_copy(source, destination)
                row["deployment_profile"] = label
                rows.append(row)
                seen.add(case_id)
                with (directory / "results.journal.jsonl").open("a", encoding="utf-8") as out:
                    out.write(json.dumps(row, ensure_ascii=False) + "\n")
                save(directory / "progress.json", {"finished": len(rows), "planned": len(records), "profile": label,
                                                    "last_case": case_id})
                update_case_stages()
                save(directory / "status.json", state)

        runnable, preblocked = [], []
        for record in group:
            case_id = record["case_id"]
            reason = blocked_reason
            if label == "jiuwen" and case_id in dual and "restore-local" in dual[case_id][1]:
                if variant_rows[case_id].get("local", {}).get("result") != "PASS":
                    reason = reason or "The preceding Local phase did not provide a passing checkpoint"
            if reason:
                receipt = f"cases/{record['case_id']}/receipt.json"
                row = {"case_id": record["case_id"], "stage": record["stage"], "result": "BLOCKED_BY_DEPENDENCY",
                       "reason": reason, "acceptance_status": "INCOMPLETE", "evidence": [receipt]}
                preblocked.append(row)
            else:
                runnable.append(record)
        execution_options = {"deployment_profile": label} if label in {"tfp", "jiuwen"} else {}
        if any(record["case_id"] in dual for record in runnable):
            execution_options.update(deployment_profile=label, core_campaign=directory)
        try:
            if runnable:
                started_dual.update(record["case_id"] for record in runnable if record["case_id"] in dual)
                execute_one(repo, home, runnable, {**settings, "notify": False}, directory=child_dir,
                            on_result=record_result, **execution_options)
        finally:
            # The runner creates its own group directory before any receipt is written.
            for row in preblocked:
                save(child_dir / row["evidence"][0], row)
                record_result(row)
        if not runnable:
            return
        summary = json.loads((child_dir / "summary.json").read_text(encoding="utf-8"))
        results = [json.loads(line) for line in (child_dir / "checkpoints/results.jsonl").read_text(encoding="utf-8").splitlines() if line]
        # Finalization can add NOT_EXECUTED rows after an interruption.
        for row in results:
            record_result(row)
        if not summary["execution_complete"]:
            raise RuntimeError("Incomplete or unsafe deployment group: " + label)

    def restore_campaign():
        nonlocal restoration_ok
        state["profile"] = "restore-local"
        save(directory / "status.json", state)
        # Both cleanup scripts operate on the active deployment. Leave the recovery
        # marker and owned checkpoints intact until Local has passed verification.
        switch.restore()
        restoration_ok = True
        phase_error = None
        try:
            if switch.jiuwen_switched and "restore-local" in selected:
                eligible = [r for r in selected["restore-local"] if all(
                    variant_rows[r["case_id"]].get(phase, {}).get("result") == "PASS"
                    for phase in ("local", "jiuwen"))]
                if eligible:
                    child("restore-local", eligible)
        except (Exception, KeyboardInterrupt) as exc:
            phase_error = error_text(exc)
            raise
        finally:
            if started_dual:
                try:
                    failed_cleanup.update(cleanup_core_resources(
                        directory, started_dual, repo, env, settings["command_timeout_seconds"]))
                    if failed_cleanup:
                        raise RuntimeError("Managed Core fixture cleanup failed: " + ", ".join(sorted(failed_cleanup)))
                except (Exception, KeyboardInterrupt) as exc:
                    if not failed_cleanup:
                        # The cleanup runner raised before returning per-case results.
                        failed_cleanup.update(started_dual)
                    state["core_cleanup"] = {"status": "FAILED", "cases": sorted(failed_cleanup),
                                             "error": error_text(exc)}
                    if phase_error:
                        raise RuntimeError(f"{phase_error}; {error_text(exc)}") from exc
                    raise
                state["core_cleanup"] = {"status": "COMPLETE", "cases": sorted(started_dual)}

    def error_text(exc):
        if isinstance(exc, KeyboardInterrupt):
            return "Interrupted"
        if isinstance(exc, httpx.HTTPStatusError):
            return f"Gateway returned HTTP {exc.response.status_code}"
        return str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__

    try:
        # The named deployment is shared across checkouts on the Linux worker.
        host_lock = BatchLock(Path("/tmp/nexent-e2e-primary-deployment.lock")) if sys.platform == "linux" else nullcontext()
        with host_lock, deployment_lock(repo):
            switch.a2a_retry_requested = A2A_RETRY_PROFILE in selected
            tfp_blocked_reason = None
            switch.jiuwen_requested = "jiuwen" in selected
            if any(row["case_id"] in {"JIUWEN-RESOURCES-D3-003", "JIUWEN-SKILL-FILES-D4-001"}
                   for row in selected.get("jiuwen", ())):
                switch.docx_image = env.get("NEXENT_JIUWEN_FULL_SANDBOX_IMAGE")
            if "tfp" in selected:
                local_config = configuration_paths(repo, home, monitoring=True)[5]
                if local_config.is_symlink():
                    tfp_blocked_reason = "TFP requires a regular persisted Docker deployment configuration"
                else:
                    deploy_config = local_config.read_bytes() if local_config.is_file() else None
                    tfp_blocked_reason = tfp_prerequisite(env, home, settings, deploy_config)
                switch.tfp_requested = tfp_blocked_reason is None
            switch.snapshot(allow_retry=daily)
            try:
                state["stages"]["D0"] = "RUNNING"
                save(directory / "status.json", state)
                if daily:
                    if subprocess.check_output(["git", "-C", str(repo), "status", "--porcelain"], text=True).strip():
                        raise RuntimeError("Daily requires a clean committed checkout")
                    if not settings["hooks"].get("build"):
                        raise RuntimeError("Daily requires a build hook")
                    from static_assets import inventory
                    static_rows = inventory(home)
                    save(directory / "d0/static-assets.json", {"scope": "full", "assets": static_rows})
                    hook("build", settings, repo, home, directory, env)
                    deployment_started = True
                    hook("deploy", settings, repo, home, directory, env)
                    hook("preflight", settings, repo, home, directory, env)
                switch.verify({}, "local")
                if switch.retry is not None:
                    switch.retry.record("REDEPLOY_VERIFIED", batch=str(directory))
                state["stages"]["D0"] = "COMPLETE"
                for label, group in selected.items():
                    if label == "restore-local":
                        continue
                    current = fingerprint(repo)
                    if current != {key: provenance[key] for key in current}:
                        raise RuntimeError("Source changed during deployment campaign")
                    blocked_reason = {"tfp": tfp_blocked_reason,
                                      "isolated-core": ISOLATED_CORE_REASON}.get(label)
                    if label != "local" and not blocked_reason:
                        try:
                            updates = {key: mock_product_url(env) if value == "{mock_product_url}" else
                                       "mock-aidp-key" if value == "{mock_aidp_key}" else value
                                       for key, value in rules["profiles"][label]["environment"].items()}
                            switch.apply(label, updates)
                        except (RuntimeError, ValueError, httpx.HTTPError, subprocess.SubprocessError) as exc:
                            # Only a failed mode transition is recoverable here. Never swallow
                            # worker interruptions, source drift or a failed Local rollback.
                            reason = error_text(exc)
                            blocked_reason = f"{label} deployment failed: {reason}"
                            save(directory / label / "switch-failure.json",
                                 {"reason": reason, "at": now()})
                            restoration_ok = False
                            try:
                                switch.restore()
                            except (Exception, KeyboardInterrupt) as recovery:
                                error, recovery_error = reason, error_text(recovery)
                                raise
                            restoration_ok = True
                    state["profile"] = label
                    save(directory / "status.json", state)
                    child(label, group, blocked_reason=blocked_reason)
                    if label == A2A_RETRY_PROFILE:
                        switch.restore_a2a()
            except (Exception, KeyboardInterrupt) as exc:
                # Persist the known abort before restoration can itself be interrupted.
                error = error or error_text(exc)
                state.update(execution_aborted=True, error=error)
                save(directory / "status.json", state)
                raise
            finally:
                try:
                    if started_dual:
                        state["core_cleanup"] = {"status": "DEFERRED", "cases": sorted(started_dual)}
                    if recovery_error:
                        raise RuntimeError(recovery_error)
                    full_restore = (switch.switched or switch.a2a_override is not None
                                    or switch.retry is not None or bool(started_dual))
                    local_verified = state["stages"]["D0"] == "COMPLETE"
                    partial_deployment = deployment_started and not local_verified and not full_restore
                    if full_restore:
                        restoration_ok = False
                        restore_campaign()
                    elif not restoration_ok:
                        if deployment_started:
                            switch.restore_configuration()
                        save(directory / "restoration.json", {
                            "status": "UNVERIFIED" if partial_deployment else "NOT_REQUIRED", "at": now()})

                    if not partial_deployment:
                        switch.complete()
                        restoration_ok = full_restore or local_verified
                except (Exception, KeyboardInterrupt) as exc:
                    recovery_error = error_text(exc)
                    raise
                current = fingerprint(repo)
                if current != {key: provenance[key] for key in current}:
                    raise RuntimeError("Source changed before campaign finalization")
    except (Exception, KeyboardInterrupt) as exc:
        error = error or error_text(exc)
    finally:
        signal.signal(signal.SIGTERM, old_handler)
        for case_id, (record, phases) in dual.items():
            row = core_result(record, phases, variant_rows[case_id], cleanup_failed=case_id in failed_cleanup)
            save(directory / "cases" / case_id / "receipt.json", row)
            with (directory / "results.journal.jsonl").open("a", encoding="utf-8") as out:
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
            rows.append(row)
        summary = finalize(directory, report_records, rows, error, environment=env, recovery_error=recovery_error)
        state.update(status=summary["status"], finished_at=now(), error=error, recovery_error=recovery_error,
                     local_restored_and_verified=restoration_ok)
        update_case_stages(terminal=True)
        for stage, status in state["stages"].items():
            if stage_cases.get(stage):
                continue
            if summary["execution_complete"]:
                state["stages"][stage] = "COMPLETE"
            elif status in {"PENDING", "RUNNING"}:
                state["stages"][stage] = "NOT_EXECUTED" if status == "PENDING" else "INTERRUPTED"
        state["stages"]["D6"] = "COMPLETE"
        save(directory / "status.json", state)
        render_report(directory, report_records, rows, summary, environment=env)
        save(home / "reports/repository-latest.json", {"batch": str(directory), "status": summary["status"]})
    if daily and summary["execution_complete"] and restoration_ok:
        if publish_latest:
            try:
                from suite_publish import publish_latest as publish
                publication = publish(directory, home, env)
            except Exception as exc:
                publication = {"status": "FAILED", "batch_id": directory.name, "error_type": type(exc).__name__}
                try:
                    save(home / "state/report-publications" / directory.name / "receipt.json", publication)
                except OSError:
                    print("Publication failed; could not save local publication receipt", flush=True)
            try:
                render_report(directory, report_records, rows, summary, sharing=publication, environment=env)
            except OSError:
                print("Could not refresh publication status in the finalized report", flush=True)
    if daily and settings.get("notify"):
        from suite_notify import send_report
        send_report(directory, env)
    return 0 if summary["status"] == "PASSED" else 1
