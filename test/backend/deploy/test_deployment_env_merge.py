# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Deployment .env preparation keeps operator environment values over template defaults."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
COMMON = ROOT / "deploy/common/common.sh"


def run_shell(script, tmp_path, **environment):
    bash = shutil.which("bash")
    assert bash, "Bash is required for deployment environment verification"
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(tmp_path),
        "TMPDIR": str(tmp_path),
        "DEPLOYMENT_LANG": "en",
        **environment,
    }
    result = subprocess.run(
        [bash, "-c", f'source "{COMMON.as_posix()}"\n{script}'],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result


def write_env_fixture(tmp_path, env_text, example_text):
    project = tmp_path / "project"
    (project / "docker").mkdir(parents=True)
    env_dir = project / "deploy" / "env"
    env_dir.mkdir(parents=True)
    if env_text is not None:
        (env_dir / ".env").write_text(env_text, encoding="utf-8")
    (env_dir / ".env.example").write_text(example_text, encoding="utf-8")
    return project, env_dir / ".env"


def test_existing_env_receives_process_values_instead_of_template_defaults(tmp_path):
    example_text = (
        "KEEP=template-default\n"
        "EMPTY_VALUE=template-default\n"
        "CUSTOMER_URL=https://template.invalid\n"
        "AIDP_API_KEY=mock-aidp-key\n"
        "MODEL_ENGINE_ENABLED=false\n"
        "WITH_QUOTE=template-default\n"
        "EMPTY_PROCESS=template-default\n"
        "UNSET_KEY=template-default\n"
        "NEXENT_MCP_INTERNAL_TOKEN=token\n"
    )
    project, env_file = write_env_fixture(
        tmp_path,
        "KEEP=customer\n"
        "EMPTY_VALUE=\n"
        "CUSTOMER_URL=https://customer.example.internal\n"
        "TOKEN='legacy $MCP # token'\n",
        example_text,
    )
    environment = {
        "AIDP_API_KEY": "real-customer-key",
        "MODEL_ENGINE_ENABLED": "true",
        "WITH_QUOTE": "it's a \"quoted\" $value",
        "EMPTY_PROCESS": "",
        "UNSET_KEY": "from-process",
    }

    first = run_shell(
        f'deployment_ensure_root_env "{project}" "{project}/docker"',
        tmp_path,
        **environment,
    )
    merged = env_file.read_text(encoding="utf-8")

    assert "AIDP_API_KEY='real-customer-key'" in merged
    assert "MODEL_ENGINE_ENABLED='true'" in merged
    assert "UNSET_KEY='from-process'" in merged
    assert "EMPTY_PROCESS=template-default" in merged
    assert "KEEP=customer" in merged
    assert "EMPTY_VALUE=\n" in merged
    assert "CUSTOMER_URL=https://customer.example.internal" in merged
    assert "NEXENT_MCP_INTERNAL_TOKEN='legacy $MCP # token'" in merged
    assert merged.count("NEXENT_MCP_INTERNAL_TOKEN=") == 1
    assert "real-customer-key" not in first.stdout + first.stderr

    snapshot = env_file.read_bytes()
    run_shell(
        f'deployment_ensure_root_env "{project}" "{project}/docker"',
        tmp_path,
        **environment,
    )
    assert env_file.read_bytes() == snapshot

    result = run_shell(
        f'''deployment_source_root_env "{project}" "{project}/docker"
printf 'AIDP_API_KEY=%s\\n' "$AIDP_API_KEY"
printf 'MODEL_ENGINE_ENABLED=%s\\n' "$MODEL_ENGINE_ENABLED"
printf 'WITH_QUOTE=%s\\n' "$WITH_QUOTE"
printf 'EMPTY_PROCESS=%s\\n' "$EMPTY_PROCESS"
printf 'NEXENT_MCP_INTERNAL_TOKEN=%s\\n' "$NEXENT_MCP_INTERNAL_TOKEN"
printf 'KEEP=%s\\n' "$KEEP"
''',
        tmp_path,
        **environment,
    )
    assert "AIDP_API_KEY=real-customer-key" in result.stdout
    assert "MODEL_ENGINE_ENABLED=true" in result.stdout
    assert 'WITH_QUOTE=it\'s a "quoted" $value' in result.stdout
    assert "EMPTY_PROCESS=template-default" in result.stdout
    assert "NEXENT_MCP_INTERNAL_TOKEN=legacy $MCP # token" in result.stdout
    assert "KEEP=customer" in result.stdout


@pytest.mark.parametrize(
    ("process_token", "expected_line"),
    [
        (None, "NEXENT_MCP_INTERNAL_TOKEN=legacy-token"),
        ("process-token", "NEXENT_MCP_INTERNAL_TOKEN='process-token'"),
    ],
)
def test_mcp_token_migration_prefers_process_value(
    tmp_path, process_token, expected_line
):
    project, env_file = write_env_fixture(
        tmp_path,
        "TOKEN=legacy-token\n",
        "NEXENT_MCP_INTERNAL_TOKEN=template-token\n",
    )
    environment = {"NEXENT_MCP_INTERNAL_TOKEN": process_token} if process_token else {}
    run_shell(
        f'deployment_ensure_root_env "{project}" "{project}/docker"',
        tmp_path,
        **environment,
    )
    merged = env_file.read_text(encoding="utf-8")
    assert expected_line in merged
    assert merged.count("NEXENT_MCP_INTERNAL_TOKEN=") == 1


def test_new_env_from_example_applies_process_values_and_preserves_comments(tmp_path):
    example_text = (
        "# Template comment stays in place\n"
        "KEEP=template-default\n"
        "AIDP_API_KEY=mock-aidp-key\n"
        "EMPTY_PROCESS=template-default\n"
        "TZ=Asia/Shanghai\n"
    )
    project, env_file = write_env_fixture(tmp_path, None, example_text)
    example_before = (project / "deploy/env/.env.example").read_bytes()

    result = run_shell(
        f'''deployment_source_root_env "{project}" "{project}/docker"
printf 'AIDP_API_KEY=%s\\n' "$AIDP_API_KEY"
printf 'EMPTY_PROCESS=%s\\n' "$EMPTY_PROCESS"
printf 'TZ=%s\\n' "$TZ"
''',
        tmp_path,
        AIDP_API_KEY="real-key",
        EMPTY_PROCESS="",
        TZ="UTC",
    )
    merged = env_file.read_text(encoding="utf-8")

    assert "# Template comment stays in place" in merged
    assert "KEEP=template-default" in merged
    assert "AIDP_API_KEY='real-key'" in merged
    assert "TZ='UTC'" in merged
    assert "EMPTY_PROCESS=template-default" in merged
    assert "AIDP_API_KEY=real-key" in result.stdout
    assert "EMPTY_PROCESS=template-default" in result.stdout
    assert "TZ=UTC" in result.stdout
    assert (project / "deploy/env/.env.example").read_bytes() == example_before


def test_env_preparation_requires_template_and_existing_env(tmp_path):
    project, env_file = write_env_fixture(tmp_path, "EXISTING=1\n", "NEW_KEY=default\n")
    (project / "deploy/env/.env.example").unlink()

    result = subprocess.run(
        [
            "bash",
            "-c",
            f'source "{COMMON.as_posix()}"\ndeployment_ensure_root_env "{project}" "{project}/docker"',
        ],
        cwd=ROOT,
        env={
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(tmp_path),
            "TMPDIR": str(tmp_path),
            "DEPLOYMENT_LANG": "en",
            "NEW_KEY": "process-value",
        },
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode != 0
    assert ".env.example" in result.stdout + result.stderr
    assert env_file.read_text(encoding="utf-8") == "EXISTING=1\n"

    other_project, other_env = write_env_fixture(tmp_path / "other", "KEEP=1\n", "NEW_KEY=default\n")
    runner = subprocess.run(
        [
            "bash",
            "-c",
            f'source "{COMMON.as_posix()}"\ndeployment_merge_env_from_example "{tmp_path}/missing/.env" "{other_project}/deploy/env/.env.example"',
        ],
        cwd=ROOT,
        env={
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(tmp_path),
            "TMPDIR": str(tmp_path),
            "DEPLOYMENT_LANG": "en",
        },
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert runner.returncode != 0
    assert not (tmp_path / "missing").exists()
    assert other_env.read_text(encoding="utf-8") == "KEEP=1\n"
