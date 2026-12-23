# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Prove restricted egress with two Runtime lifecycles and two real Docker sandboxes."""

import json
import os
from contextlib import closing, suppress
from pathlib import Path
from secrets import token_hex
from tempfile import TemporaryDirectory
from time import monotonic, sleep

import docker
import pytest

from shared.case_evidence import write_case_evidence

CASE = Path(__file__).resolve().parent
ROOT = CASE.parents[2]
TARGET_PORT = 39490
AUTHORITY_PORT = 15432
OWNER_LABEL = "nexent.test.owner"
pytestmark = [pytest.mark.case_id("NSC-PROXY-D5-001"), pytest.mark.stage("D5"), pytest.mark.sec]


def eventually(probe, timeout, description):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        if result := probe():
            return result
        sleep(0.1)
    pytest.fail(description)


class Owner:
    def __init__(self, container, control):
        self.container = container
        self.control = control
        self.sequence = 0
        self.ready = eventually(lambda: self.read(control / "ready.json"), 110, "Runtime sandbox never became ready")

    def read(self, path):
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
        self.container.reload()
        if self.container.status != "running":
            pytest.fail(self.container.logs(tail=80).decode(errors="replace"))
        return None

    def call(self, command, argument=None, *, timeout=20):
        self.sequence += 1
        path = self.control / f"{self.sequence}.request.json"
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps([command, argument]), encoding="utf-8")
        temporary.replace(path)
        if command == "stop":
            result = self.container.wait(timeout=40)
            assert result["StatusCode"] == 0, self.container.logs(tail=70).decode(errors="replace")
            return None
        reply = self.control / f"{self.sequence}.reply.json"
        # Test replies may contain False, None, or another false-valued result.
        return eventually(lambda: [self.read(reply)] if reply.is_file() else self.read(reply),
                          timeout, f"Runtime did not complete {command}")[0]

    def kernel(self, expression):
        return self.call("kernel", expression)

    def audit(self):
        lines = self.container.logs().decode(errors="replace").splitlines()
        events = [line.split("sandbox_proxy event=", 1)[1] for line in lines if "sandbox_proxy event=" in line]
        assert not any(marker in line for line in events for marker in
                       ("private-", "held-before-", "owned-a", "owned-b", "fresh-recovery")), "Proxy leaked test data"
        return [dict(field.split("=", 1) for field in ("event=" + line).split() if "=" in field)
                for line in events]

    def assert_event(self, **expected):
        expected["runtime"] = self.ready["process_epoch"]
        expected["mode"] = "restricted"
        if expected["event"] in ("access", "tunnel_open", "revoke", "exchange"):
            expected["sandbox"] = self.ready["container"]
        eventually(lambda: any(expected.items() <= row.items() for row in self.audit()), 3,
                   f"Missing Runtime audit event {expected}")

    def assert_retained(self):
        current = self.call("identity")
        assert current == {"container": self.ready["container"], "kernel": self.ready["kernel"],
                           "running": True, "marker": "retained"}


def checked_exec(container, command):
    result = container.exec_run(command)
    output = result.output.decode(errors="replace").strip()
    assert result.exit_code == 0, output
    return output


class OwnedStack:
    def __init__(self, client, folder):
        self.client = client
        self.folder = folder
        self.prefix = "nsc-proxy-d5-" + token_hex(6)
        self.label = f"{OWNER_LABEL}={self.prefix}"
        self.network_name = self.prefix + "-services"
        self.runtime_names = [self.prefix + "-" + owner for owner in ("a", "b")]
        self.network = None
        self.evidence = {}

    def start(self, image, suffix, command=None, **options):
        return self.client.containers.run(
            image, command, name=self.prefix + "-" + suffix, detach=True, network=self.network_name,
            labels={OWNER_LABEL: self.prefix}, **options,
        )

    def address(self, container):
        container.reload()
        return container.attrs["NetworkSettings"]["Networks"][self.network_name]["IPAddress"]

    def prepare(self):
        self.runtime_image = os.environ.get("NEXENT_RUNTIME_IMAGE", "nexent/nexent-runtime:latest")
        self.sandbox_image = os.environ.get("NEXENT_SANDBOX_LEASE_TEST_IMAGE", "nexent/nexent-sandbox-full:latest")
        database_image = "postgres:15-alpine"
        assert self.client.info()["OSType"] == "linux", "Use the Linux Docker Engine for this D5 case"
        # Check the local assets first. The case never pulls or publishes an image.
        self.evidence["images"] = {name: self.client.images.get(name).id
                                   for name in (self.runtime_image, self.sandbox_image, database_image)}
        self.network = self.client.networks.create(
            self.network_name, internal=True, driver="bridge", labels={OWNER_LABEL: self.prefix})
        password = token_hex(24)
        db_environment = {"POSTGRES_USER": "root", "POSTGRES_DB": "nexent", "POSTGRES_PASSWORD": password}
        script = self.folder / "migrate.sh"
        script.write_text((ROOT / "deploy/common/run-sql-migrations.sh").read_text(encoding="utf-8"),
                          encoding="utf-8", newline="\n")
        self.db = self.start(database_image, "db", environment=db_environment,
                             tmpfs={"/var/lib/postgresql/data": "rw,nosuid,nodev"})
        migration = self.start(
            self.runtime_image, "migrate", ["/fixture-migrate.sh", "--migrate"], entrypoint="bash",
            environment={**db_environment, "POSTGRES_HOST": self.db.name, "NEXENT_SQL_WAIT_TIMEOUT_SECONDS": "30"},
            volumes={str(ROOT / "deploy/sql"): {"bind": "/opt/nexent/sql", "mode": "ro"},
                     str(script): {"bind": "/fixture-migrate.sh", "mode": "ro"}},
        )
        assert migration.wait(timeout=45)["StatusCode"] == 0, migration.logs(tail=35).decode(errors="replace")

        # Replay the legacy configuration CHECK with an existing policy object.
        # Use a retired row so the live policy still starts at version zero.
        psql = ["psql", "-U", "root", "-d", "nexent", "-Atc"]
        checked_exec(self.db, psql + [
            "INSERT INTO nexent.sys_configuration_t "
            "(configuration_key, configuration_value, created_by, updated_by, delete_flag) "
            """VALUES ('SANDBOX_NETWORK_ALLOWLIST', '{"version":7,"rules":[]}', 'upgrade', 'upgrade', 'Y'); """
            "UPDATE nexent.schema_migrations SET checksum='previous' "
            "WHERE migration_id='v2.9.0_merged_migrations.sql'"
        ])
        migration.start()
        assert migration.wait(timeout=45)["StatusCode"] == 0, migration.logs(tail=35).decode(errors="replace")
        assert checked_exec(self.db, psql + [
            "SELECT configuration_value->>'version' FROM nexent.sys_configuration_t "
            "WHERE configuration_key='SANDBOX_NETWORK_ALLOWLIST' AND created_by='upgrade'"
        ]) == "7"

        audit_folder = self.folder / "target"
        audit_folder.mkdir()
        self.audit = audit_folder / "requests"
        self.target = self.fixture_process("target", ["target", "/control/requests"], audit_folder)
        eventually(self.audit.is_file, 12, "The owned CONNECT destination did not start")
        self.destination = (self.address(self.target), TARGET_PORT)
        self.relay = self.fixture_process("relay", ["authority-relay", self.db.name])
        protected = f"{self.address(self.db)}/32,{self.address(self.relay)}/32,169.254.0.0/16"
        db_environment.update(NEXENT_POSTGRES_PASSWORD=password)
        receipts = self.fixture_process(
            "receipts", ["receipts"],
            volumes={str(ROOT / part): {"bind": f"/source/{part}", "mode": "ro"}
                     for part in ("backend", "infrastructure", "sdk")},
            environment={**db_environment, "POSTGRES_HOST": self.db.name, "POSTGRES_PORT": "5432",
                         "PYTHONPATH": "/source:/source/backend:/source/sdk"},
        )
        assert receipts.wait(timeout=30)["StatusCode"] == 0, receipts.logs(tail=20).decode(errors="replace")
        self.evidence["late_commit"] = {"observed_owners": 2, "expired_confirmation_rejected": True}
        self.a = self.runtime("a", self.relay.name, AUTHORITY_PORT, db_environment, protected)
        self.b = self.runtime("b", self.db.name, 5432, db_environment, protected)
        self.evidence["prepared"] = True

    def fixture_process(self, suffix, arguments, control=None, **options):
        volumes = {str(CASE): {"bind": "/fixture", "mode": "ro"}}
        if control is not None:
            volumes[str(control)] = {"bind": "/control", "mode": "rw"}
        volumes.update(options.pop("volumes", {}))
        return self.start(self.runtime_image, suffix, ["-B", "-u", "/fixture/runtime_fixture.py", *arguments],
                          entrypoint="python", working_dir="/tmp", volumes=volumes, **options)

    def runtime(self, suffix, database, port, db_environment, protected):
        control = self.folder / suffix
        control.mkdir()
        runtime = self.fixture_process(
            suffix, ["runtime", self.prefix + "-" + suffix, "/control"], control,
            sysctls={"net.ipv4.ip_forward": "0"},
            volumes={**{str(ROOT / part): {"bind": f"/source/{part}", "mode": "ro"}
                        for part in ("backend", "infrastructure", "sdk")},
                     "/var/run/docker.sock": {"bind": "/var/run/docker.sock", "mode": "ro"}},
            environment={**db_environment, "POSTGRES_HOST": database, "POSTGRES_PORT": str(port),
                         "PYTHONPATH": "/source:/source/backend:/source/sdk",
                         "NEXENT_SANDBOX_PROVIDER": "docker", "NEXENT_SANDBOX_ENABLED": "true",
                         "NEXENT_SANDBOX_NETWORK": "restricted", "NEXENT_SANDBOX_RESTRICTED_VERIFIED": "true",
                         "NEXENT_SANDBOX_DEFAULT_LEVEL": "docker", "NEXENT_SANDBOX_DEFAULT_SCOPE": "system",
                         "NEXENT_SANDBOX_TIMEOUT_S": "45", "NEXENT_SANDBOX_FAILURE_POLICY": "error",
                         "NEXENT_SANDBOX_AUTO_SYNC_OUTPUTS": "false",
                         "NEXENT_SANDBOX_PROXY_PROTECTED_CIDRS": protected,
                         "NEXENT_SANDBOX_DOCKER_IMAGE": self.sandbox_image},
        )
        return Owner(runtime, control)

    def policy(self, expected_version, *, allow, second=False):
        rules = [{"type": "ip", "address": self.destination[0], "port": self.destination[1]}] if allow else []
        if second:
            rules.append({"type": "ip", "address": self.destination[0], "port": self.destination[1] + 1})
        report = self.b.call("save", {"expected_version": expected_version, "rules": rules})
        assert report["desired_version"] == expected_version + 1
        return report["desired_version"]

    def assert_applied(self, version):
        def converged():
            status = self.b.call("status")
            return status if status["status"] == "applied" and status["applied_version"] == version else None

        eventually(converged, 20, f"Ops did not report the applied allowlist version {version}")

    def target_events(self):
        return self.audit.read_text(encoding="utf-8").splitlines()

    def cleanup(self):
        # Container names from the runtime's private test namespace are exact, as are fixture labels.
        for name in self.runtime_names:
            with suppress(docker.errors.NotFound):
                self.client.containers.get(name + "-sandbox").remove(force=True, v=True)
        for container in self.client.containers.list(all=True, filters={"label": self.label}):
            with suppress(docker.errors.NotFound):
                container.remove(force=True, v=True)
        for name in self.runtime_names:
            with suppress(docker.errors.NotFound):
                self.client.networks.get(name + "-control").remove()
        if self.network is not None:
            self.network.remove()
        assert not self.client.containers.list(all=True, filters={"label": self.label})
        assert not self.client.networks.list(filters={"label": self.label})
        assert all(not self.client.containers.list(all=True, filters={"name": name + "-sandbox"})
                   and not self.client.networks.list(names=[name + "-control"]) for name in self.runtime_names)
        self.evidence["cleanup"] = "verified"
        write_case_evidence("NSC-PROXY-D5-001", self.evidence)


@pytest.fixture
def stack():
    with (
        TemporaryDirectory(prefix="proxy-d5-", dir=os.environ.get("NEXENT_TEST_HOME")) as directory,
        closing(docker.from_env(timeout=45)) as client,
    ):
        owned = OwnedStack(client, Path(directory))
        try:
            owned.prepare()
            yield owned
        finally:
            owned.cleanup()


def selective_revocation(stack, version):
    owner, first = stack.a, stack.destination
    second = (first[0], first[1] + 1)
    assert owner.kernel(f"retain({first!r})") == "retained-start"
    before = stack.target_events()
    assert owner.kernel(f"reuse({first!r})") == 403
    assert stack.target_events() == before + ["connected", "origin-GET"]
    version = stack.policy(version, allow=True, second=True)
    stack.assert_applied(version)
    assert owner.kernel("transfer('after-add')") == "after-add"
    assert owner.kernel(f"hold({second!r}, 'held-before-selective')") == "allowed"
    # Finish a request to B, then switch the same client socket to a live A response.
    before = stack.target_events()
    assert owner.kernel(f"reuse({second!r})") == 403
    assert stack.target_events() == before + ["connected", "origin-GET"]
    assert owner.kernel(f"start_other({second!r})") is True
    assert owner.kernel(f"stream({first!r})") is True
    events = stack.target_events()
    (owner.control / "pause").touch()
    observed = owner.control / "observed"
    eventually(lambda: observed.is_file() and observed.read_text() == str(version), 6, "Missing authority read")
    version = stack.policy(version, allow=True)
    (owner.control / "resume").touch()
    try:
        eventually((owner.control / "before-receipt").is_file, 6, "Missing replacement receipt barrier")
        assert (owner.control / "conflict").is_file()
        assert owner.kernel("closed(1)") is True
        assert owner.kernel("truncated()") is True
        assert stack.target_events() == events
        assert owner.kernel("transfer('before-receipt')") == "before-receipt"
        events.append("before-receipt")
        epoch = owner.ready["process_epoch"]
        assert len(epoch) == 32 and all(c in "0123456789abcdef" for c in epoch)
        previous = checked_exec(stack.db, [
            "psql", "-U", "root", "-d", "nexent", "-Atc",
            "SELECT policy_version FROM nexent.sys_sandbox_proxy_lease_t "
            f"WHERE owner_id='{epoch}' AND delete_flag='N' AND confirmed_until > clock_timestamp()",
        ])
        assert previous == str(version - 1)
        assert stack.b.call("status")["status"] == "pending"
    finally:
        (owner.control / "allow-receipt").touch()
    stack.assert_applied(version)
    assert stack.target_events() == events
    stack.audit.with_name("release").touch()
    assert owner.kernel("finish()") == "retained-end"
    assert stack.target_events() == events + ["retained-end"]
    assert owner.kernel(f"reuse({second!r})") == 403
    assert owner.kernel(f"check(assigned, {second!r}, 'removed-second')") == "policy-denied"
    assert stack.target_events() == events + ["retained-end"]
    assert owner.kernel(f"reuse({first!r})") == 403
    assert stack.target_events() == events + ["retained-end", "connected", "origin-GET"]
    assert owner.kernel("release()") is True
    owner.assert_retained()
    stack.evidence["AC-04"] = {
        "verified_before_receipt": {"prior_version": int(previous), "replacement": version,
                                    "connect_closed": True, "http_truncated": True, "retained_echo": True},
        "concurrent_save_before_receipt": True,
        "original_tunnel_echo_after_add_and_remove": True, "withdrawn_second_port_closed": True,
        "withdrawn_http_interrupted": True,
        "same_http_socket": True, "complete_response_bytes": 16384, "denied_without_origin_request": True,
    }
    return version


def dns_rotation(stack, version):
    owner = stack.a
    folder = stack.folder / "replacement"
    folder.mkdir()
    replacement = stack.fixture_process("replacement", ["target", "/control/requests"], folder)
    audit = folder / "requests"
    eventually(audit.is_file, 12, "Replacement destination did not start")
    address = stack.address(replacement)
    original, port = stack.destination
    assert address != original
    domain = ("rotate.nsc.test", port)
    for runtime in (owner, stack.b):
        assert runtime.call("dns", original)
    assert owner.kernel(f"retain({stack.destination!r})") == "retained-start"

    def both_partial():
        return checked_exec(stack.db, [
            "psql", "-U", "root", "-d", "nexent", "-Atc",
            "SELECT count(*) FROM nexent.sys_sandbox_proxy_lease_t WHERE delete_flag='N' "
            f"AND policy_version={int(version)} AND expires_at > clock_timestamp() AND confirmed_until IS NULL",
        ]) == "2"

    # The fixture's own relay is in both owners' protected CIDRs.
    protected = (stack.address(stack.relay), port)
    allowed = {"type": "ip", "address": original, "port": port}
    version = stack.b.call("save", {"expected_version": version, "rules": [
        allowed, {"type": "ip", "address": protected[0], "port": port},
    ]})["desired_version"]
    eventually(both_partial, 10, "Both owners must withhold confirmation for a protected IP")
    assert stack.b.call("status")["status"] == "pending"
    for runtime in (owner, stack.b):
        assert runtime.kernel(f"check(assigned, {protected!r}, 'protected-ip')") == "policy-denied"
    assert owner.kernel("transfer('during-protected-ip')") == "during-protected-ip"
    version = stack.policy(version, allow=True)
    stack.assert_applied(version)
    assert owner.kernel("transfer('after-protected-ip')") == "after-protected-ip"
    stack.evidence["protected_ip"] = {"partial_owners": 2, "restored_version": version, "retained_echo": True}

    missing = ("missing.nsc.test", port)
    version = stack.b.call("save", {"expected_version": version, "rules": [
        allowed, {"type": "domain", "address": missing[0], "port": port},
    ]})["desired_version"]
    eventually(both_partial, 10, "Both owners must report the incomplete revision")
    assert stack.b.call("status")["status"] == "pending"
    assert owner.kernel(f"check(assigned, {missing!r}, 'missing-domain')") == "policy-denied"
    assert owner.kernel("transfer('during-nxdomain')") == "during-nxdomain"
    for runtime in (owner, stack.b):
        (runtime.control / "recovered").touch()
    stack.assert_applied(version)
    assert owner.kernel(f"check(assigned, {missing!r}, 'after-dns-recovery')") == "allowed"
    assert owner.kernel("transfer('after-recovery')") == "after-recovery"
    assert owner.kernel("release()")
    stack.evidence["dns_failure"] = {"partial_owners": 2, "recovered_version": version, "retained_echo": True}
    report = stack.b.call("save", {"expected_version": version, "rules": [
        {"type": "ip", "address": original, "port": port},
        {"type": "domain", "address": domain[0], "port": port},
    ]})
    stack.assert_applied(report["desired_version"])
    assert owner.kernel(f"retain({stack.destination!r})") == "retained-start"
    assert owner.kernel(f"hold({domain!r}, 'before-rotation')") == "allowed"
    assert stack.target_events()[-2:] == ["connected", "before-rotation"]
    before = stack.target_events()
    assert owner.call("rotate", address)
    eventually((owner.control / "renewing").exists, 6, "Active domain did not renew at expiry")
    # Run a non-idempotent transaction during the delayed A and AAAA replies.
    assert owner.kernel(f"http_probe({domain!r}, 'POST')") == 200
    assert owner.kernel("closed(2)") is True
    assert stack.target_events() == before
    assert audit.read_text(encoding="utf-8").splitlines() == ["connected", "origin-POST"]
    assert owner.kernel("transfer('dns-control')") == "dns-control"
    assert stack.target_events() == before + ["dns-control"]
    assert owner.kernel("release()")
    owner.assert_retained()
    owner.assert_event(event="revoke", reason="dns_changed", host=domain[0])
    stack.evidence["AC-05"] = {
        "ttl_seconds": 2, "refresh_delay_seconds": 1, "original": original, "replacement": address,
        "original_new_requests": 0, "replacement_posts": 1, "removed_tunnel_closed": True,
        "independent_tunnel_continued": True, "kernel_and_container_retained": True,
    }


def test_proxy_ownership_revocation_and_authority_loss(stack):
    a, b, destination = stack.a, stack.b, stack.destination
    assert a.ready["process_epoch"] != b.ready["process_epoch"]
    assert a.ready["container"] != b.ready["container"] and a.ready["kernel"] != b.ready["kernel"]
    assert a.ready["proxy"] != b.ready["proxy"]
    version = stack.policy(0, allow=True)
    stack.assert_applied(version)
    target = {"host": destination[0], "port": str(destination[1])}
    for method, status in (("GET", 403), ("POST", 200)):
        assert a.kernel(f"http_probe({destination!r}, '{method}')") == status
        assert stack.target_events()[-1] == "origin-" + method
        a.assert_event(event="access", version=str(version), decision="allow", method=method,
                       status=str(status), **target)
    for owner, foreign, name in ((a, b, "a"), (b, a, "b")):
        assert owner.kernel(f"check(assigned, {destination!r}, 'owned-{name}')") == "allowed"
        events = stack.target_events()
        assert events[-2:] == ["connected", f"owned-{name}"]
        assert owner.kernel(f"check({foreign.ready['proxy']!r}, {destination!r}, 'foreign-{name}')") == "transport-denied"
        assert stack.target_events() == events
        assert owner.call("unassigned", destination) is True
        assert stack.target_events() == events
        owner.assert_event(event="admission", decision="deny", reason="source_mismatch", sandbox="-")
        owner.assert_event(event="tunnel_open", decision="allow", method="CONNECT", version=str(version),
                           status="200", **target)

    assert a.kernel(f"half_close({destination!r})") == "after-fin"
    stack.evidence["client_half_close"] = {"delayed_response_ms": 100, "reply_complete": True}
    previous = {row["connection"] for row in a.audit() if row["event"] == "tunnel_open"}
    assert a.kernel(f"check(assigned, {destination!r}, 'close-before-tail')") == "allowed"
    (opened,) = eventually(
        lambda: [row for row in a.audit() if row["event"] == "tunnel_open" and row["connection"] not in previous],
        3, "Missing CONNECT before client disconnect",
    )
    a.assert_event(event="exchange", reason="client_disconnected", phase="transferring",
                   connection=opened["connection"], version=str(version), method="CONNECT", **target)
    version = selective_revocation(stack, version)
    assert a.kernel(f"hold({destination!r}, 'held-before-removal')") == "allowed"
    version = stack.policy(version, allow=False)
    assert a.kernel("closed(12)") is True
    stack.assert_applied(version)
    events = stack.target_events()
    assert a.kernel(f"check(assigned, {destination!r}, 'removed')") == "policy-denied"
    assert stack.target_events() == events
    a.assert_event(event="revoke", reason="policy_changed", version=str(version - 1), method="CONNECT", **target)
    a.assert_event(event="access", version=str(version), decision="deny", method="CONNECT", status="403", **target)
    assert a.kernel(f"http_probe({destination!r}, 'GET')") == 403
    assert stack.target_events() == events
    a.assert_event(event="access", version=str(version), decision="deny", method="GET", status="403", **target)
    a.assert_retained()
    stack.evidence["AC-01"] = {
        "assigned_routes_allowed": 2, "cross_owner_routes_denied": 2, "unassigned_listener_sources_denied": 2,
        "removed_connect_closed": True, "new_connect_denied": True, "kernel_and_container_retained": True,
    }

    version = stack.policy(version, allow=True)
    stack.assert_applied(version)
    assert a.kernel(f"hold({destination!r}, 'held-before-outage')") == "allowed"
    started = monotonic()
    stack.relay.pause()
    try:
        lease_seconds = a.ready["lease_seconds"]
        assert a.kernel(f"closed({lease_seconds})") is True
        elapsed = monotonic() - started
        assert elapsed <= lease_seconds + 2, f"CONNECT closure exceeded lease plus probe overhead: {elapsed:.2f}s"
        events = stack.target_events()
        assert a.kernel(f"check(assigned, {destination!r}, 'expired')") == "transport-denied"
        assert stack.target_events() == events
        assert b.kernel(f"check(assigned, {destination!r}, 'healthy')") == "allowed"
        assert stack.target_events()[-2:] == ["connected", "healthy"]
        version = stack.policy(version, allow=False)
        stack.assert_applied(version)
    finally:
        stack.relay.unpause()

    # Recovery must apply the current denied policy before a newly authorized revision can open egress.
    events = stack.target_events()
    eventually(lambda: a.kernel(f"check(assigned, {destination!r}, 'restored-with-empty-policy')") == "policy-denied",
               26, "Runtime A did not recover with the current empty policy")
    assert stack.target_events() == events
    version = stack.policy(version, allow=True)
    stack.assert_applied(version)
    assert a.kernel(f"check(assigned, {destination!r}, 'fresh-recovery')") == "allowed"
    assert stack.target_events()[-2:] == ["connected", "fresh-recovery"]
    a.assert_retained()
    b.assert_retained()
    stack.evidence["AC-02"] = {
        "lease_seconds": lease_seconds, "closure_observed_seconds": round(elapsed, 3),
        "expired_owner_denied": True, "healthy_owner_allowed": True, "fresh_authority_recovery": True,
        "both_kernels_and_containers_retained": True,
    }
    a.assert_event(event="policy", state="active", version=str(version - 1))
    a.assert_event(event="tunnel_open", method="CONNECT", version=str(version), decision="allow", **target)
    a.assert_event(event="admission", decision="deny", reason="no_lease", sandbox="-")
    assert any(row.get("event") == "revoke" and row.get("reason") in {"lease_expired", "authority_failed"}
               and row.get("version") == str(version - 2) and row.get("sandbox") == a.ready["container"]
               and target.items() <= row.items() for row in a.audit())
    for owner in (a, b):
        assert all(row["runtime"] == owner.ready["process_epoch"] and row["sandbox"] in ("-", owner.ready["container"])
                   for row in owner.audit())
        rows = owner.audit()
        assert not any(row.get("reason") == "exchange_failed" for row in rows)
        assert all("decision" not in row for row in rows if row.get("reason") == "client_disconnected")
        connected = {row["connection"] for row in rows if row["event"] == "connection"}
        assert connected
        assert all(row["connection"] in connected for row in rows
                   if row["event"] in {"tunnel_open", "tunnel_closed", "access", "revoke", "exchange"})
        for index, row in enumerate(rows):
            if row["event"] == "revoke" and row["method"] == "CONNECT":
                assert not any(later.get("connection") == row["connection"] and later.get("decision") == "allow"
                               for later in rows[index + 1:])
    stack.evidence["AC-03"] = {
        "client_disconnect_not_denied": True,
        "origin_403_distinguished": True, "proxy_denial_verified": True, "both_owners_verified": True,
        "revocation_and_recovery_verified": True, "sensitive_markers_absent": True,
        "runtime_events": {name: owner.audit() for name, owner in (("a", a), ("b", b))},
    }
    dns_rotation(stack, version)
    for owner in (a, b):
        owner.call("stop")
    assert checked_exec(stack.db, ["psql", "-U", "root", "-d", "nexent", "-Atc",
                                  "SELECT count(*) FROM nexent.sys_sandbox_proxy_lease_t WHERE delete_flag='N'"]) == "0"
    stack.evidence["active_receipts_after_stop"] = 0
