# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Deployment .env preparation keeps operator environment values over template defaults."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
COMMON = ROOT / "deploy/common/common.sh"
SPECIAL_VALUES = {
    "SINGLE_QUOTE": "single'quote only",
    "TRAILING_BACKSLASH": "ends-with-backslash\\",
    "BACKTICK_ONLY": "only`backtick $x \\ y",
    "QUOTE_AND_BACKTICK": "it's `b` $x \"q\" \\ # hash",
    "QUOTE_BACKTICK_TRAILING": "it's `b` ending\\",
}


def docker_compose_available():
    docker = shutil.which("docker")
    if not docker:
        return False
    result = subprocess.run(
        [docker, "compose", "version"],
        capture_output=True,
        text=True,
        timeout=20,
    )
    return result.returncode == 0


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
    assert "NEXENT_DOTENV_BACKTICK" not in merged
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
    assert "NEXENT_DOTENV_BACKTICK" not in merged
    assert (project / "deploy/env/.env.example").read_bytes() == example_before


def test_special_character_values_round_trip_through_bash(tmp_path):
    marker = tmp_path / "command-substitution-ran"
    values = dict(SPECIAL_VALUES)
    values["QUOTE_AND_BACKTICK"] = (
        f"it's `touch {marker}` $x \"q\" \\ # hash"
    )
    example_text = "".join(f"{key}=template\n" for key in values)
    project, env_file = write_env_fixture(tmp_path, "KEEP=customer\n", example_text)

    prints = "".join(
        f"printf 'VALUE:%s=%s\\n' {key} \"${key}\"\n" for key in values
    )
    first = run_shell(
        f'deployment_source_root_env "{project}" "{project}/docker"\n{prints}',
        tmp_path,
        **values,
    )
    for key, expected in values.items():
        assert f"VALUE:{key}={expected}" in first.stdout
    assert not marker.exists()

    merged = env_file.read_text(encoding="utf-8")
    assert merged.splitlines()[0] == "NEXENT_DOTENV_BACKTICK='`'"
    assert (
        sum(
            line.startswith("NEXENT_DOTENV_BACKTICK=")
            for line in merged.splitlines()
        )
        == 1
    )
    assert 'SINGLE_QUOTE="single\'quote only"' in merged
    assert 'TRAILING_BACKSLASH="ends-with-backslash\\\\"' in merged
    assert "BACKTICK_ONLY='only`backtick $x \\ y'" in merged
    assert (
        'QUOTE_AND_BACKTICK="it\'s ${NEXENT_DOTENV_BACKTICK}touch '
        f'{marker}'
        '${NEXENT_DOTENV_BACKTICK} \\$x \\"q\\" \\\\ # hash"'
    ) in merged
    assert 'QUOTE_BACKTICK_TRAILING="it\'s ${NEXENT_DOTENV_BACKTICK}b' in merged
    assert "ending\\\\\"" in merged

    snapshot = env_file.read_bytes()
    run_shell(
        f'deployment_source_root_env "{project}" "{project}/docker"',
        tmp_path,
        **values,
    )
    assert env_file.read_bytes() == snapshot


@pytest.mark.skipif(
    not docker_compose_available(), reason="Docker Compose CLI is required"
)
def test_special_character_values_parse_identically_in_docker_compose(tmp_path):
    project, env_file = write_env_fixture(
        tmp_path,
        "KEEP=customer\n",
        "".join(f"{key}=template\n" for key in SPECIAL_VALUES),
    )
    run_shell(
        f'deployment_source_root_env "{project}" "{project}/docker"',
        tmp_path,
        **SPECIAL_VALUES,
    )
    compose_file = tmp_path / "compose.yaml"
    compose_file.write_text(
        "services:\n"
        "  probe:\n"
        "    image: busybox:1.36\n"
        "    env_file:\n"
        f"      - {env_file}\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            "docker",
            "compose",
            "--env-file",
            str(env_file),
            "-f",
            str(compose_file),
            "config",
            "--format",
            "json",
        ],
        cwd=tmp_path,
        env={**os.environ, "HOME": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    environment = json.loads(result.stdout)["services"]["probe"]["environment"]
    for key, expected in SPECIAL_VALUES.items():
        parsed = environment[key]
        assert parsed == expected or parsed.replace("$$", "$") == expected, (
            key,
            parsed,
            expected,
        )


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
