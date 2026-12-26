# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""The deployment runner must see the images produced by the manual build matrix."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / ".github/workflows/docker-deploy.yml"
IMAGES = {"management", "runtime", "ops", "gateway", "mcp", "web", "docs", "sandbox"}
GIT_BASH = Path("C:/Program Files/Git/bin/bash.exe")


@pytest.fixture(scope="module")
def workflow():
    # Keep GitHub's "on" key and numeric choice strings intact under YAML 1.1.
    return yaml.load(WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)


@pytest.fixture(scope="module")
def jobs(workflow):
    return workflow["jobs"]


def run_step(script, **env):
    bash = str(GIT_BASH) if os.name == "nt" and GIT_BASH.exists() else "bash"
    return subprocess.run(
        [bash, "-eo", "pipefail", "-c", script], cwd=ROOT, capture_output=True,
        text=True, timeout=30, env=dict(os.environ, APP_VERSION="v1", **env),
    )


def test_build_parallelism_defaults_to_two_and_allows_serial_builds(workflow, jobs):
    limit = workflow["on"]["workflow_dispatch"]["inputs"]["max_parallel"]
    assert limit["type"] == "choice"
    assert limit["default"] == "2"
    strategy = jobs["build"]["strategy"]
    assert limit["options"] == [str(n) for n in range(1, len(strategy["matrix"]["image"]) + 1)]
    assert strategy["max-parallel"] == "${{ fromJSON(inputs.max_parallel) }}"


def test_deploy_waits_for_all_selected_images_and_never_builds(jobs):
    build = jobs["build"]
    matrix = build["strategy"]["matrix"]
    assert sorted(matrix["image"]) == sorted(IMAGES | {"sandbox-full"})
    assert matrix["exclude"] == [{"image": "${{ inputs.build_full_sandbox && 'none' || 'sandbox-full' }}"}]
    assert set(build["outputs"]) == set(matrix["image"])
    for image in matrix["image"]:
        assert build["outputs"][image] == "${{ steps.image.outputs." + image + " }}"
    assert jobs["deploy"]["needs"] == "build"
    commands = [step["run"] for step in jobs["deploy"]["steps"] if "run" in step]
    assert "docker image inspect" in commands[0]
    assert all("build.sh" not in command and "docker build" not in command for command in commands)
    assert any('nexent/nexent-docs:$APP_VERSION' in command for command in commands)


@pytest.mark.parametrize("image", sorted(IMAGES | {"sandbox-full"}))
def test_matrix_job_builds_one_image_and_exports_its_id(jobs, image, tmp_path):
    step = next(step for step in jobs["build"]["steps"] if step.get("id") == "image")
    assert step["env"]["IMAGE"] == "${{ matrix.image }}"
    output = tmp_path / "outputs"
    # Exercise the repository's real selector in dry-run mode without accessing a daemon.
    commands = '''
bash() { command bash "$@" --dry-run; }
docker() {
    case "$1" in
        image) echo "id-${!#}" ;;
        tag) echo "tag $2 $3" ;;
        *) return 1 ;;
    esac
}
'''
    result = run_step(commands + step["run"], IMAGE=image, GITHUB_OUTPUT=output.as_posix())
    assert result.returncode == 0, result.stdout + result.stderr
    repo = f"nexent/nexent-{image}"
    assert result.stdout.count("+ docker buildx build ") == 1
    assert f"-t {repo}:v1 " in result.stdout
    assert "--load" in result.stdout and "--push" not in result.stdout
    assert output.read_text().strip() == f"{image}=id-{repo}:v1"
    keep_alias = image in {"docs", "web", "sandbox", "sandbox-full"}
    assert (f"tag {repo}:v1 {repo}:latest" in result.stdout) == keep_alias


@pytest.mark.parametrize("full,missing,stale,empty_output", [
    (False, "sandbox-full", None, None),
    (True, None, None, None),
    (True, "sandbox-full", None, None),
    (False, "runtime", None, None),
    (False, None, "management", None),
    (False, None, None, "web"),
])
def test_deploy_checks_selected_images_before_replacing_services(jobs, full, missing, stale, empty_output):
    check = next(step for step in jobs["deploy"]["steps"] if "docker image inspect" in step.get("run", ""))
    expected = check["env"]["BUILT_IMAGES"]
    selected = IMAGES | ({"sandbox-full"} if full else set())
    for image in IMAGES | {"sandbox-full"}:
        image_id = f"id-nexent/nexent-{image}:v1" if image in selected and image != empty_output else ""
        expected = expected.replace("${{ needs.build.outputs." + image + " }}", image_id)
    fake_docker = '''
docker() {
    [[ "$1 $2" == "image inspect" ]] || return 2
    local ref="${!#}"
    echo "$ref" >&2
    [[ "$ref" != "nexent/nexent-$MISSING:v1" ]] || return 1
    if [[ "$ref" == "nexent/nexent-$STALE:v1" ]]; then echo old-id; else echo "id-$ref"; fi
}
'''
    result = run_step(
        fake_docker + check["run"], BUILT_IMAGES=expected, BUILD_FULL_SANDBOX=str(full).lower(),
        MISSING=missing or "", STALE=stale or "",
    )
    failed_image = missing or stale or empty_output
    if failed_image in selected:
        assert result.returncode != 0
        assert f"nexent/nexent-{failed_image}:v1" in result.stdout
    else:
        assert result.returncode == 0, result.stdout + result.stderr
        assert set(result.stderr.splitlines()) == {f"nexent/nexent-{image}:v1" for image in selected}
