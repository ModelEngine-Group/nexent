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


@pytest.fixture
def run_step(tmp_path):
    # Exercise the real image selector, but keep all workflow commands in a temporary workspace.
    def executable(path, script):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "#!/usr/bin/env bash\n# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.\n"
            + script, encoding="utf-8", newline="\n",
        )
        path.chmod(0o755)

    executable(tmp_path / "deploy/images/build.sh", 'exec bash "$BUILD_SCRIPT" "$@" --dry-run\n')
    executable(tmp_path / "bin/docker", '''
case "$1" in
    image)
        [[ $# == 5 && "$2" == inspect && "$3" == --format && "$4" == '{{.Id}}' ]] || exit 2
        echo "$5" >&2
        [[ "$5" != "nexent/nexent-$MISSING:$APP_VERSION" ]] || exit 1
        if [[ "$5" == "nexent/nexent-$STALE:$APP_VERSION" ]]; then echo old-id; else echo "id-$5"; fi
        ;;
    tag) echo "tag $2 $3" ;;
    stop|rm|run) echo "$*" ;;
    exec)
        echo "$*"
        if [[ "$PROBE_STATUS" == retry && ! -e probe-attempt ]]; then touch probe-attempt; exit 1; fi
        [[ "$PROBE_STATUS" != fail ]]
        ;;
    *) exit 2 ;;
esac
''')
    bash = str(GIT_BASH) if os.name == "nt" and GIT_BASH.exists() else "bash"
    env = {
        **{key: os.environ[key] for key in ("SystemRoot", "TEMP", "TMP") if key in os.environ},
        "PATH": str(tmp_path / "bin") + os.pathsep + os.environ["PATH"],
        "HOME": tmp_path.as_posix(),
        "BUILD_SCRIPT": (ROOT / "deploy/images/build.sh").as_posix(),
        "GITHUB_OUTPUT": (tmp_path / "outputs").as_posix(),
        "APP_VERSION": "v1",
    }

    def run(script, **overrides):
        return subprocess.run(
            [bash, "-eo", "pipefail", "-c", script], cwd=tmp_path, env={**env, **overrides},
            stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", timeout=30,
        )

    return run


def test_build_parallelism_defaults_to_two_and_allows_serial_builds(workflow, jobs):
    limit = workflow["on"]["workflow_dispatch"]["inputs"]["max_parallel"]
    assert limit["type"] == "choice"
    assert limit["default"] == "2"
    strategy = jobs["build"]["strategy"]
    assert limit["options"] == [str(n) for n in range(1, len(strategy["matrix"]["image"]) + 1)]
    assert strategy["max-parallel"] == "${{ fromJSON(inputs.max_parallel) }}"


def test_shared_docker_host_and_dispatch_inputs(workflow, jobs):
    inputs = workflow["on"]["workflow_dispatch"]["inputs"]
    assert inputs["app_version"]["default"] == "latest"
    assert workflow["env"]["APP_VERSION"] == "${{ inputs.app_version }}"
    assert inputs["build_full_sandbox"]["type"] == "boolean"
    assert inputs["build_full_sandbox"]["default"] == "false"
    assert workflow["concurrency"] == {"group": "docker-deploy", "cancel-in-progress": "false"}
    assert jobs["build"]["runs-on"] == jobs["deploy"]["runs-on"] == "${{ fromJSON(inputs.runner_label_json) }}"


def test_deploy_waits_for_all_selected_images_and_never_builds(jobs):
    build = jobs["build"]
    matrix = build["strategy"]["matrix"]
    assert sorted(matrix["image"]) == sorted(IMAGES | {"sandbox-full"})
    assert matrix["exclude"] == [{"image": "${{ inputs.build_full_sandbox && 'none' || 'sandbox-full' }}"}]
    assert set(build["outputs"]) == set(matrix["image"])
    for image in matrix["image"]:
        assert build["outputs"][image] == "${{ steps.image.outputs." + image + " }}"
    deploy = jobs["deploy"]
    assert deploy["needs"] == "build"
    assert deploy.get("if", "success()") == "success()"
    for job in (build, deploy):
        assert job.get("continue-on-error", "false") == "false"
        assert all(step.get("continue-on-error", "false") == "false" for step in job["steps"])
    commands = [step["run"] for step in deploy["steps"] if "run" in step]
    assert "docker image inspect" in commands[0]
    assert all("build.sh" not in command and "docker build" not in command for command in commands)
    assert not any("secrets.VOICE_" in command or "rm -rf" in command for command in commands)
    application = next(step for step in deploy["steps"] if step.get("run") == "bash .github/scripts/deploy-docker.sh")
    assert application["env"]["DEPLOYMENT_MODE"] == "${{ inputs.deployment_mode }}"
    assert commands.index(application["run"]) < next(i for i, command in enumerate(commands) if "docker stop" in command)


@pytest.mark.parametrize("image", sorted(IMAGES | {"sandbox-full"}))
@pytest.mark.parametrize("version", ["latest", "v1"])
def test_matrix_job_builds_one_image_and_exports_its_id(jobs, image, version, run_step, tmp_path):
    step = next(step for step in jobs["build"]["steps"] if step.get("id") == "image")
    assert step["env"]["IMAGE"] == "${{ matrix.image }}"
    result = run_step(step["run"], IMAGE=image, APP_VERSION=version)
    assert result.returncode == 0, result.stdout + result.stderr
    repo = f"nexent/nexent-{image}"
    assert result.stdout.count("+ docker buildx build ") == 1
    assert f"-t {repo}:{version} " in result.stdout
    assert "--load" in result.stdout and "--push" not in result.stdout
    assert (tmp_path / "outputs").read_text(encoding="utf-8").strip() == f"{image}=id-{repo}:{version}"
    keep_alias = version != "latest" and image in {"docs", "web", "sandbox", "sandbox-full"}
    tags = [line for line in result.stdout.splitlines() if line.startswith("tag ")]
    assert tags == ([f"tag {repo}:{version} {repo}:latest"] if keep_alias else [])


@pytest.mark.parametrize("image,missing", [("unknown", ""), ("web", "web")], ids=["build", "inspect"])
def test_build_failure_does_not_export_id_or_update_latest(jobs, run_step, tmp_path, image, missing):
    step = next(step for step in jobs["build"]["steps"] if step.get("id") == "image")
    result = run_step(step["run"], IMAGE=image, MISSING=missing)
    assert result.returncode == 1
    if missing:
        assert f"nexent/nexent-{missing}:v1" in result.stderr
    else:
        assert f"Unsupported image: {image}" in result.stderr
    assert not (tmp_path / "outputs").exists()
    assert "tag nexent/" not in result.stdout


@pytest.mark.parametrize("full,missing,stale,empty_output", [
    (False, "sandbox-full", None, None),
    (True, None, None, None),
    (True, "sandbox-full", None, None),
    (False, "runtime", None, None),
    (False, None, "management", None),
    (False, None, None, "web"),
])
def test_deploy_checks_selected_images_before_replacing_services(jobs, run_step, full, missing, stale, empty_output):
    check = next(step for step in jobs["deploy"]["steps"] if "docker image inspect" in step.get("run", ""))
    assert check["env"]["BUILD_FULL_SANDBOX"] == "${{ inputs.build_full_sandbox }}"
    expected = check["env"]["BUILT_IMAGES"]
    selected = IMAGES | ({"sandbox-full"} if full else set())
    for image in IMAGES | {"sandbox-full"}:
        image_id = f"id-nexent/nexent-{image}:v1" if image in selected and image != empty_output else ""
        expected = expected.replace("${{ needs.build.outputs." + image + " }}", image_id)
    result = run_step(
        check["run"], BUILT_IMAGES=expected, BUILD_FULL_SANDBOX=str(full).lower(),
        MISSING=missing or "", STALE=stale or "",
    )
    failed_image = missing or stale or empty_output
    if failed_image in selected:
        assert result.returncode != 0
        assert f"nexent/nexent-{failed_image}:v1" in result.stdout
    else:
        assert result.returncode == 0, result.stdout + result.stderr
        assert set(result.stderr.splitlines()) == {f"nexent/nexent-{image}:v1" for image in selected}


@pytest.mark.parametrize("status", ["ready", "retry", "fail"])
def test_docs_uses_selected_version_and_propagates_probe_failure(jobs, run_step, status):
    commands = [step["run"] for step in jobs["deploy"]["steps"] if "run" in step]
    start = next(command for command in commands if "docker run " in command)
    probe = next(command for command in commands if "docker exec nexent-docs" in command)
    assert commands.index(start) < commands.index(probe)
    result = run_step(start)
    assert result.returncode == 0, result.stderr
    assert "run -d --name nexent-docs -p 4173:4173 nexent/nexent-docs:v1" in result.stdout
    result = run_step('sleep() { :; }\n' + probe, PROBE_STATUS=status)
    assert "exec nexent-docs wget -q --spider --tries=1 --timeout=2 http://127.0.0.1:4173/" in result.stdout
    assert (result.returncode == 0) == (status != "fail")
    assert result.stdout.count("exec nexent-docs") == {"ready": 1, "retry": 2, "fail": 15}[status]
