# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Load the formal suite fixtures for case-local pytest modules."""

from pathlib import Path
import sys

import pytest


_AUTOMATION = Path(__file__).resolve().parent / "infra" / "automation"
_REPO = Path(__file__).resolve().parent.parent
for _source in (_AUTOMATION, _REPO, _REPO / "backend", _REPO / "sdk"):
    if str(_source) not in sys.path:
        sys.path.insert(0, str(_source))

pytest_plugins = ["nexent_formal_pytest"]


@pytest.fixture
def migrated_postgres(request):
    """Prepare a complete current or historical SQL chain in an owned database."""
    from shared.postgres import migrated_database

    with migrated_database(revision=getattr(request, "param", None)) as target:
        yield target


@pytest.fixture
def migration_postgres(request):
    """Own a PostgreSQL container for complete-chain deployment and replay proofs."""
    import subprocess
    import time
    from uuid import uuid4

    from shared.postgres import PostgresTarget

    run_id = uuid4().hex
    name = "nexent-migration-e2e-" + run_id[:12]
    created = False
    try:
        subprocess.run([
            "docker", "run", "--pull=never", "--rm", "-d", "--name", name,
            "--network", "none", "--memory", "512m", "--tmpfs", "/var/lib/postgresql/data:rw,size=256m",
            "--label", "nexent.test_run=" + run_id, "--label", "nexent.migration.e2e=true",
            "-e", "POSTGRES_USER=root", "-e", "POSTGRES_DB=nexent",
            "-e", "POSTGRES_PASSWORD=owned-migration-fixture-only", "postgres:15-alpine",
        ], capture_output=True, check=True, timeout=30)
        created = True
        for _ in range(120):
            ready = subprocess.run([
                "docker", "exec", name, "pg_isready", "-h", "127.0.0.1", "-U", "root", "-d", "nexent",
            ], capture_output=True, timeout=10)
            if ready.returncode == 0:
                break
            time.sleep(0.25)
        else:
            pytest.fail("Owned PostgreSQL did not become ready")
        target = PostgresTarget(name, "root", "nexent", "owned-migration-fixture-only", "127.0.0.1")
        revision = getattr(request, "param", None)
        if revision is not None:
            target.migrate(revision=revision)
        yield target
    finally:
        if created:
            subprocess.run(["docker", "rm", "-f", "-v", name], capture_output=True, check=True, timeout=30)
            remaining = subprocess.run([
                "docker", "ps", "-aq", "--filter", "label=nexent.test_run=" + run_id,
            ], capture_output=True, check=True, text=True, timeout=10)
            assert not remaining.stdout.strip(), "Owned migration container cleanup was incomplete"
