# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Independent service targets retain executable tool plugins without peer sources."""

from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[3]


def test_backend_dockerfile_does_not_declare_exposed_ports():
    for service in ("main", "ops"):
        dockerfile = (ROOT / f"deploy/images/dockerfiles/{service}/Dockerfile").read_text(encoding="utf-8")
        instructions = [line.strip().split(maxsplit=1) for line in dockerfile.splitlines()]
        assert all(not parts or parts[0].upper() != "EXPOSE" for parts in instructions)


@pytest.mark.parametrize("image", ["gateway", "main", "ops"])
def test_backend_images_package_shared_file_rotation(image):
    dockerfile = (ROOT / f"deploy/images/dockerfiles/{image}/Dockerfile").read_text(encoding="utf-8")
    if image == "main":
        for service in ("management", "runtime"):
            target = dockerfile.split(f" AS {service}\n", 1)[1].split("\nFROM ", 1)[0]
            assert "COPY --link --from=backend-common-files /opt/ /opt/" in target.splitlines()
        dockerfile = dockerfile.split("FROM scratch AS backend-common-files\n", 1)[1].split("\nFROM ", 1)[0]
        assert "COPY web /opt/web" in dockerfile.splitlines()
        assert (ROOT / "web/rotating_file_handler.py").is_file()
        return
    rotate_source = "web/rotating_file_handler.py"
    assert any(
        rotate_source in line.split()[1:-1] and line.split()[-1] == "/opt/web/"
        for line in dockerfile.replace("\\\n", " ").splitlines()
        if line.startswith("COPY ")
    )


def test_main_context_includes_tiktoken_cache_script():
    directory = ROOT / "deploy/images/dockerfiles/main"
    script = "deploy/images/cache_tiktoken.py"
    assert (ROOT / script).is_file()
    assert f"source={script}," in (directory / "Dockerfile").read_text(encoding="utf-8")
    assert f"!{script}" in (directory / "Dockerfile.dockerignore").read_text(encoding="utf-8").splitlines()


def test_backend_images_do_not_declare_ssh_key_volumes():
    dockerfile = (ROOT / "deploy/images/dockerfiles/main/Dockerfile").read_text(encoding="utf-8")
    instructions = [line.split(maxsplit=1) for line in dockerfile.replace("\\\n", " ").splitlines()]
    volumes = [parts[1] for parts in instructions if parts and parts[0].upper() == "VOLUME"]

    assert all("/opt/ssh-keys" not in volume for volume in volumes)
    assert "RUN mkdir -p /opt/ssh-keys" in dockerfile.splitlines()


@pytest.mark.parametrize("filename", ["docker-compose.yml", "docker-compose.prod.yml"])
def test_compose_preserves_explicit_read_only_ssh_key_bind(filename):
    services = yaml.safe_load((ROOT / "deploy/docker/compose" / filename).read_text(encoding="utf-8"))["services"]

    for service in ("nexent-management", "nexent-runtime", "nexent-mcp"):
        assert "${ROOT_DIR}/openssh-server/ssh-keys:/opt/ssh-keys:ro" in services[service]["volumes"]


@pytest.mark.parametrize("service,peer", [("management", "runtime"), ("runtime", "management")])
def test_independent_target_installs_deployment_plugins_without_peer_sources(service, peer):
    dockerfile = (ROOT / "deploy/images/dockerfiles/main/Dockerfile").read_text(encoding="utf-8")
    section = dockerfile.split(f" AS {service}\n", 1)[1].split("\nFROM ", 1)[0]
    copies = [line.split() for line in section.splitlines() if line.startswith("COPY ")]
    assert any(parts[1:] == ["backend/tools/langchain", "/opt/backend/tools/langchain"]
               for parts in copies)
    assert any(parts[1] == "backend/" + service for parts in copies)
    bootstrap = ["deploy/common/bootstrap", "/opt/deploy/common/bootstrap"]
    assert any(parts[1:] == bootstrap for parts in copies) == (service == "management")
    tools = ["deploy/sql/tools/*.py", "/opt/deploy/sql/tools/"]
    assert any(parts[1:] == tools for parts in copies) == (service == "management")
    media_tool = "deploy/sql/tools/runtime/backfill_knowledge_vector_media_kind.py"
    assert any(parts[1:] == [media_tool, "/opt/" + media_tool] for parts in copies) == (service == "runtime")
    assert all(parts[1] not in {"backend", "backend/" + peer} for parts in copies)
    assert (ROOT / "backend/tools/langchain").is_dir()


def test_shared_images_package_the_system_configuration_environment_import():
    dockerfile = (ROOT / "deploy/images/dockerfiles/main/Dockerfile").read_text(encoding="utf-8")
    common = dockerfile.split("FROM scratch AS backend-common-files\n", 1)[1].split("\nFROM ", 1)[0]
    normalized = common.replace("\\\n", " ")
    for source in (
        "deploy/common/bootstrap/__init__.py",
        "deploy/common/bootstrap/environment_values.py",
        "deploy/common/bootstrap/import_env_system_config.py",
    ):
        assert source in normalized
    assert "/opt/deploy/common/bootstrap/" in normalized
    for role in ("management", "runtime"):
        section = dockerfile.split(f" AS {role}\n", 1)[1].split("\nFROM ", 1)[0]
        assert "COPY --link --from=backend-common-files /opt/ /opt/" in section.splitlines()


def test_shared_images_package_the_account_migration_tools():
    dockerfile = (ROOT / "deploy/images/dockerfiles/main/Dockerfile").read_text(encoding="utf-8")
    common = dockerfile.split("FROM scratch AS backend-common-files\n", 1)[1].split("\nFROM ", 1)[0]
    assert "COPY deploy/sql/tools/supabase_to_postgres /opt/deploy/sql/tools/supabase_to_postgres" in (
        common.splitlines()
    )
    assert (ROOT / "deploy/sql/tools/supabase_to_postgres/preserve_legacy_emails.sql").is_file()
    for role in ("management", "runtime"):
        section = dockerfile.split(f" AS {role}\n", 1)[1].split("\nFROM ", 1)[0]
        assert "COPY --link --from=backend-common-files /opt/ /opt/" in section.splitlines()


def test_independent_images_do_not_package_other_service_implementations():
    dockerfile = (ROOT / "deploy/images/dockerfiles/main/Dockerfile").read_text(encoding="utf-8")
    copies = [line.split() for line in dockerfile.replace("\\\n", " ").splitlines() if line.startswith("COPY ")]
    for parts in copies:
        assert all(
            source.rstrip("/") != "backend"
            and not source.startswith(("backend/ops", "backend/data_process"))
            for source in parts[1:-1]
        )
    runtime = dockerfile.split("FROM backend-common AS runtime\n", 1)[1].split("\nFROM ", 1)[0]
    common = dockerfile.split("FROM scratch AS backend-common-files\n", 1)[1].split("\nFROM ", 1)[0]
    sql_sources = [source for line in (runtime + common).splitlines() if line.startswith("COPY deploy/sql/")
                   for source in line.split()[1:-1]]
    assert sql_sources == [
        "deploy/sql/tools/runtime/backfill_knowledge_vector_media_kind.py",
        "deploy/sql/tools/supabase_to_postgres",
    ]


@pytest.mark.parametrize("role", ["management", "runtime"])
def test_model_images_package_stt_connectivity_sample(role):
    dockerfile = (ROOT / "deploy/images/dockerfiles/main/Dockerfile").read_text(encoding="utf-8")
    runtime = dockerfile.split(f" AS {role}\n", 1)[1].split("\nFROM ", 1)[0]
    assert "COPY --link --from=backend-common-files /opt/ /opt/" in runtime.splitlines()
    common = dockerfile.split("FROM scratch AS backend-common-files\n", 1)[1].split("\nFROM ", 1)[0]
    assert "COPY infrastructure /opt/infrastructure" in common.splitlines()
    assert (ROOT / "sdk/nexent/core/models/assets/test_voice.pcm").stat().st_size > 0


def test_management_packages_creator_imports_without_sharing_them_with_runtime():
    dockerfile = (ROOT / "deploy/images/dockerfiles/main/Dockerfile").read_text(encoding="utf-8")
    management = dockerfile.split(" AS management\n", 1)[1].split("\nFROM ", 1)[0]
    assert "COPY backend/management /opt/backend/management" in management.splitlines()
    assert (ROOT / "infrastructure/redis/nl2agent_state.py").is_file()
    catalog = "backend/management/services/model/configs/model_catalog.json"
    assert (ROOT / catalog).is_file()
    for target in ("runtime", "backend-common-files", "backend-common"):
        section = dockerfile.split(f" AS {target}\n", 1)[1].split("\nFROM ", 1)[0]
        sources = {
            source
            for line in section.replace("\\\n", " ").splitlines() if line.startswith("COPY ")
            for source in line.split()[1:-1]
            if source.startswith("backend/management")
        }
        assert sources == ({catalog} if target == "runtime" else set())


def test_only_ops_image_packages_ops_initializer_and_sql():
    dockerfile = (ROOT / "deploy/images/dockerfiles/main/Dockerfile").read_text(encoding="utf-8")
    base = dockerfile.split(" AS base\n", 1)[1].split("\nFROM ", 1)[0]
    common = dockerfile.split("FROM scratch AS backend-common-files\n", 1)[1].split("\nFROM ", 1)[0]
    sources = {source for line in common.replace("\\\n", " ").splitlines() if line.startswith("COPY ")
               for source in line.split()[1:-1]}
    assert "infrastructure" in sources
    assert not any(source.startswith("backend/ops") for source in sources)
    ops = (ROOT / "deploy/images/dockerfiles/ops/Dockerfile").read_text(encoding="utf-8")
    assert "COPY web/server/monitoring/producer.py /opt/web/server/monitoring/" in ops
    for target in (base, ops):
        assert "postgresql-client" in target
    for source in ("deploy/common/start-ops.sh", "deploy/common/run-ops-sql-migrations.sh",
                   "deploy/sql/ops-init.sql", "deploy/sql/migrations/ops/"):
        assert source not in common
        assert source in ops
    assert "deploy/common/run-sql-migrations.sh" in common
    assert 'ENTRYPOINT ["/opt/nexent/scripts/start-ops.sh"' in ops
    assert "ln -s start-ops.sh /opt/nexent/scripts/start-backend.sh" in ops



@pytest.mark.parametrize("image", ["gateway", "main", "mcp", "ops", "sandbox", "sandbox-full"])
def test_debian_image_uses_https_before_refreshing_apt_indexes(image):
    dockerfile = (ROOT / f"deploy/images/dockerfiles/{image}/Dockerfile").read_text(encoding="utf-8")
    commands = dockerfile.replace("\\\n", " ").splitlines()
    updates = [line for line in commands if "apt-get update" in line]
    assert updates
    assert all("apt-get update --error-on=any &&" in command for command in updates)
    if image in {"sandbox", "sandbox-full"}:
        base = dockerfile.split(" AS debian-base\n", 1)[1].split("\nFROM ", 1)[0]
        assert "http://deb.debian.org/|https://deb.debian.org/" in base
        assert "https://mirrors.tuna.tsinghua.edu.cn/debian" in base
        assert "https://security.debian.org/debian-security" in base
        assert 'Acquire::Retries "4"' in base
        for stage in ("builder", "runtime"):
            assert f"FROM debian-base AS {stage}\n" in dockerfile
        return
    # The Management stage in the main Dockerfile inherits the configured sources.
    for command in updates[:1] if image == "main" else updates:
        sources, _ = command.split("apt-get update", 1)
        assert "/etc/apt/sources.list.d/debian.sources" in sources
        assert "s|^URIs: http://|URIs: https://|" in sources
        if "ARG APT_MIRROR" in dockerfile:
            assert "|URIs: https://mirrors.tuna.tsinghua.edu.cn/debian|" in sources
            assert "|URIs: https://security.debian.org/debian-security|" in sources


def test_main_image_refreshes_apt_indexes_once_per_package_group():
    dockerfile = (ROOT / "deploy/images/dockerfiles/main/Dockerfile").read_text(encoding="utf-8")
    base = dockerfile.split(" AS base\n", 1)[1].split("\nFROM ", 1)[0]
    common_base = dockerfile.split("FROM base AS backend-common\n", 1)[1].split("\nFROM ", 1)[0]
    management_base = dockerfile.split("FROM backend-common AS management-base\n", 1)[1].split("\nFROM ", 1)[0]

    runtime = dockerfile.split("FROM backend-common AS runtime\n", 1)[1].split("\nFROM ", 1)[0]
    assert dockerfile.count("apt-get update") == dockerfile.count("apt-get install") == 3
    assert "squid" not in base + common_base + management_base
    assert 'Acquire::Retries "5";' in base
    assert "FROM management-base AS management\n" in dockerfile
    assert "FROM backend-common AS runtime\n" in dockerfile
    assert "COPY " not in common_base + management_base
    package_groups = (
        (base, {"curl", "tzdata", "postgresql-client", "sysstat"}),
        (runtime, {"squid", "util-linux"}),
        (management_base, {"fontconfig", "fonts-noto-cjk", "libreoffice-writer"}),
    )
    for stage, packages in package_groups:
        command = next(line for line in stage.replace("\\\n", " ").splitlines() if "apt-get install" in line)
        assert command.startswith("RUN ")
        update, install = command.split("apt-get install -y --no-install-recommends", 1)
        assert "apt-get update --error-on=any &&" in update
        assert packages <= set(install.split("&&", 1)[0].split())


@pytest.mark.parametrize(
    "role,sdk_source,selection",
    [
        ("management", "sdk-source", "--group management --extra management-cleanse"),
        ("runtime", "runtime-sdk-source", "--extra runtime-knowledge --extra runtime-images"),
    ],
)
def test_service_dependency_layer_is_independent_of_sdk_and_backend_source(role, sdk_source, selection):
    dockerfile = (ROOT / "deploy/images/dockerfiles/main/Dockerfile").read_text(encoding="utf-8")
    builder = dockerfile.split("FROM base AS builder\n", 1)[1].split("\nFROM ", 1)[0]
    dependencies = dockerfile.split(f"FROM builder AS {role}-deps\n", 1)[1].split("\nFROM ", 1)[0]
    image = dockerfile.split(f" AS {role}\n", 1)[1].split("\nFROM ", 1)[0]

    local_inputs = [line.split()[1] for line in builder.splitlines() if line.startswith("COPY ")
                    and not line.startswith("COPY --from=")]
    assert local_inputs == ["backend/pyproject.toml", "sdk/pyproject.toml"]
    assert "COPY " not in dependencies
    assert "--no-install-project --no-install-package nexent" in dependencies
    assert selection in dependencies
    assert '--index "$dependency_index"' in dependencies
    venv_copy = f"COPY --link --from={role}-deps /opt/backend/.venv /opt/backend/.venv"
    assert image.index(venv_copy) < image.index(f"from={sdk_source},source=/opt/sdk")
    assert image.index("pip install --no-deps") < image.index("COPY --link --from=backend-common-files")
    assert "uv sync" not in image


def test_runtime_packages_aidp_search_without_management_extensions():
    dockerfile = (ROOT / "deploy/images/dockerfiles/main/Dockerfile").read_text(encoding="utf-8")
    runtime = dockerfile.split(" AS runtime\n", 1)[1].split("\nFROM ", 1)[0]
    copies = [line.split() for line in runtime.replace("\\\n", " ").splitlines() if line.startswith("COPY ")]
    sources = {source.rstrip("/") for parts in copies for source in parts[1:-1]}
    aidp = "backend/ext_components/aidp"

    assert {
        f"{aidp}/consts",
        f"{aidp}/database",
        f"{aidp}/services/aidp_access_service.py",
        f"{aidp}/services/aidp_client.py",
        f"{aidp}/services/aidp_permission_service.py",
        f"{aidp}/services/aidp_service.py",
    } <= sources
    assert sources.isdisjoint({
        "backend/adapters",
        "backend/ext_components",
        aidp,
        f"{aidp}/apps",
        f"{aidp}/apps/aidp_mgmt_app.py",
        f"{aidp}/services",
        f"{aidp}/services/aidp_kb_update_service.py",
    })


@pytest.mark.parametrize("service", ["management", "runtime", "ops"])
@pytest.mark.parametrize("syntax", ["list", "flag"])
def test_service_build_selection_uses_independent_target_and_latest(service, syntax):
    from test.backend.deploy.test_gateway_image import bash_run
    selection = f"--images {service}" if syntax == "list" else f"--{service}"
    result = bash_run(f"bash deploy/images/build.sh {selection} --version latest --load --dry-run")
    assert f"nexent/nexent-{service}:latest" in result
    if service == "ops":
        assert f"dockerfiles/{service}/Dockerfile" in result
        assert "--target" not in result
    else:
        assert f"--target {service}" in result
    assert "--load" in result


def test_service_flags_combine_and_deduplicate():
    from test.backend.deploy.test_gateway_image import bash_run
    result = bash_run("bash deploy/images/build.sh --management --runtime --management --version latest --load --dry-run")
    assert result.count("-t nexent/nexent-management:latest") == 1
    assert result.count("-t nexent/nexent-runtime:latest") == 1
    assert result.count("+ docker buildx build ") == 2


@pytest.mark.parametrize("filename", ["docker-compose.yml", "docker-compose.prod.yml"])
def test_compose_uses_independent_service_images(filename):
    services = yaml.safe_load((ROOT / "deploy/docker/compose" / filename).read_text(encoding="utf-8"))["services"]
    for service in ("management", "runtime", "gateway", "ops"):
        name = f"nexent-{service}"
        assert "extends" not in services[name]
        assert services[name]["image"] == f"${{NEXENT_{service.upper()}_IMAGE:-nexent/nexent-{service}:latest}}"
        assert "NEXENT_IMAGE}" not in services[name]["image"]
    assert services["nexent-mcp"]["image"] == services["nexent-management"]["image"]
    assert services["nexent-mcp"]["entrypoint"][1:] == ["python", "-m", "backend.mcp.launcher"]
    assert services["nexent-mcp"]["environment"]["NEXENT_SQL_STARTUP_MODE"] == "off"
    assert services["nexent-mcp"]["environment"]["OPS_MONITORING_ENABLED"] == "false"


@pytest.mark.parametrize("filename", ["docker-compose.yml", "docker-compose.prod.yml"])
def test_helm_management_launcher_matches_compose_module_entrypoint(filename):
    compose = ROOT / "deploy/docker/compose" / filename
    management = yaml.safe_load(compose.read_text(encoding="utf-8"))["services"]["nexent-management"]
    helm = ROOT / "deploy/k8s/helm/nexent/charts/nexent-config/templates/_pod-spec.tpl"
    command = helm.read_text(encoding="utf-8").split("    command:\n", 1)[1].split("    envFrom:", 1)[0]

    assert yaml.safe_load(command) == management["entrypoint"]
    assert management["entrypoint"][1:] == ["python", "-m", "management.launcher"]


@pytest.mark.parametrize("mode,tag,prefix", [
    ("general", "fixture", ""),
    ("local-latest", "latest", ""),
    ("local-latest", "latest", "registry.local/nexent/"),
])
def test_generated_helm_values_use_independent_service_images(mode, tag, prefix):
    from test.backend.deploy.test_gateway_image import bash_run
    result = bash_run(f'''source deploy/common/common.sh
unset NEXENT_MANAGEMENT_IMAGE NEXENT_RUNTIME_IMAGE NEXENT_OPS_IMAGE
DEPLOYMENT_APP_VERSION=fixture
DEPLOYMENT_IMAGE_SOURCE={mode}
DEPLOYMENT_IMAGE_REGISTRY_PREFIX={prefix}
DEPLOYMENT_SANDBOX_MODE=disabled
deployment_apply_image_source
deployment_render_image_values
''')
    values = yaml.safe_load(result)
    for name, service, checksum in (
        ("nexent-config", "management", "managementImage"),
        ("nexent-runtime", "runtime", "runtimeImage"),
        ("nexent-mcp", "management", "managementImage"),
        ("nexent-ops", "ops", "opsImage"),
    ):
        image = values[name]["images"]["backend"]
        assert image["repository"] == f"{prefix}nexent/nexent-{service}"
        assert image["tag"] == tag
        chart = ROOT / "deploy/k8s/helm/nexent/charts" / name
        defaults = yaml.safe_load((chart / "values.yaml").read_text(encoding="utf-8"))
        assert defaults["images"]["backend"]["repository"] == f"nexent/nexent-{service}"
        assert f'"{checksum}"' in (chart / "templates/deployment.yaml").read_text(encoding="utf-8")


def test_offline_application_collects_independent_service_images_and_mcp_proxy():
    from test.backend.deploy.test_gateway_image import bash_run
    result = bash_run("bash deploy/offline/build_offline_package.sh --defaults --target docker "
                      "--version latest --components application --image-source general "
                      "--include-sandbox false --dry-run")
    assert "nexent/nexent-management:latest" in result
    assert "nexent/nexent-runtime:latest" in result
    assert "nexent/nexent-mcp-service:latest" not in result
    assert "nexent/nexent-ops:latest" in result
    assert "nexent/nexent-mcp:latest" in result


def test_ops_dockerfile_includes_dependencies_without_other_launchers():
    dockerfile = ROOT / "deploy/images/dockerfiles/ops/Dockerfile"
    instructions = dockerfile.read_text(encoding="utf-8").replace("\\\n", " ").splitlines()
    for directory in ("backend/permission", "infrastructure/rdb/trajectory"):
        assert f"COPY {directory} /opt/{directory}" in instructions
    sources = [
        ROOT / path
        for line in instructions if line.startswith("COPY ")
        for path in line.split()[1:-1] if not path.startswith("--")
    ]
    assert all(source.exists() for source in sources)
    assert len(set(sources)) == len(sources)
    files = set()
    for source in sources:
        paths = source.rglob("*.py") if source.is_dir() else (source,)
        files.update(path.relative_to(ROOT).as_posix() for path in paths)
    assert "backend/contracts/constants/environment.py" in files
    assert "infrastructure/rdb/client.py" in files
    assert "infrastructure/rdb/agent_monitoring.py" in files
    assert "infrastructure/rdb/agent_record.py" in files
    assert "backend/management/db/agent/models.py" not in files
    assert "infrastructure/rdb/knowledge_search_records.py" in files
    assert not any(path.startswith("backend/management/db/knowledge_base/") for path in files)
    assert "infrastructure/rdb/knowledge_file_record.py" not in files
    assert "backend/management/launcher.py" not in files
    assert "backend/runtime/launcher.py" not in files
    assert not any(path.startswith("backend/data_process/") for path in files)
    assert "backend/tools/snapshot/monitoring.py" in files
    assert "backend/ops/launcher.py" in files
    assert {path for path in files if path.startswith("deploy/sql/tools/")} == {
        "deploy/sql/tools/ops/backfill_trajectory_summaries.py",
    }
    assert "backend/ops/services/trajectory/lifecycle.py" in files
    assert "backend/mcp/launcher.py" not in files
    assert "backend/management/db/models/__init__.py" not in files
    # exception_handlers imports get_request_id from the shared request_context
    # module; the ops image copies handlers file-by-file, so it must carry that
    # dependency too or the service fails at import (ModuleNotFoundError).
    assert "web/server/exception_handlers.py" in files
    assert "web/server/request_context.py" in files
    assert "infrastructure/rdb/session_access.py" in files
    assert not any(path.startswith("backend/management/") for path in files)


def test_management_image_packages_mcp_sources_without_runtime():
    source = (ROOT / "deploy/images/dockerfiles/main/Dockerfile").read_text(encoding="utf-8")
    management, runtime = source.split("FROM management-base AS management\n", 1)[1].split(
        "FROM backend-common AS runtime\n", 1,
    )
    runtime = runtime.split("\nFROM ", 1)[0]
    for path in ("backend/mcp", "backend/tools/mcp"):
        assert path in management
    for path in ("backend/http/mcp_service.py", "backend/mcp"):
        assert path not in runtime
    assert "COPY backend/tools/mcp /opt/backend/tools/mcp" not in runtime
    assert "COPY backend/tools/mcp/nl2agent/plan_tools.py backend/tools/mcp/nl2agent/plan_policy.py /opt/backend/tools/mcp/nl2agent/" in runtime
    assert "backend/tools/mcp/local.py" not in runtime
    assert "backend/tools/mcp/nl2agent/plan_mcp_service.py" not in runtime


def test_downstream_images_copy_one_shared_gateway_identity_package():
    dockerfiles = ROOT / "deploy/images/dockerfiles"
    main = (dockerfiles / "main/Dockerfile").read_text(encoding="utf-8")
    ops = (dockerfiles / "ops/Dockerfile").read_text(encoding="utf-8")
    shared_identity = "COPY backend/permission /opt/backend/permission"
    for service in ("management", "runtime"):
        stage = main.split(f" AS {service}\n", 1)[1].split("\nFROM ", 1)[0]
        expected = shared_identity if service == "management" else "COPY backend/permission/identity /opt/backend/permission/identity"
        assert stage.count(expected) == 1
        assert "COPY backend/gateway/security" not in stage
    assert ops.count(shared_identity) == 1
    assert "backend/gateway/security" not in ops
