# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Architecture checks for the Management service migration slices."""

import ast
import os
import re
from pathlib import Path

import tomllib

PROJECT_ROOT = Path(__file__).resolve().parents[3]
BACKEND_ROOT = PROJECT_ROOT / "backend"
MANAGEMENT_SERVICES = BACKEND_ROOT / "management" / "services"

MIGRATED_MODULES = {
    'tool/knowledge_options.py',
    'tool/description.py',
    'skill/access.py',
    'skill/shared_tool.py',
    'skill/official_archive.py',
    'identity/user_import_workbook.py',
    'identity/user_import_cache.py',
    'identity/user_import.py',
    'identity/password_reset.py',
    'identity/managed_deletion.py',
    'file/processing/conversion.py',
    'file/processing/isolated.py',
    'file/processing/local_source.py',
    'file/processing/parser.py',
    'file/processing/process.py',
    'file/processing/root_process.py',
    'model/provider_url.py',
    'agent/nl2agent/configuration.py',
    'agent/nl2agent/knowledge_recommendations.py',
    'agent/nl2agent/prompt_actions.py',
    'agent/nl2agent/prompt_service.py',
    'agent/nl2agent/resource_flow.py',
    'agent/nl2agent/receipts.py',
    'a2a/event_parts.py',
    'a2a/catalog.py',
    'a2a/registry.py',
    'a2a/http_client.py',
    'a2a/nacos.py',
    'a2a/service.py',
    'a2a/validation.py',
    'agent/creator/admission.py',
    'agent/runtime/events.py',
    'agent/artifacts.py',
    'agent/authorization.py',
    'agent/background/dispatch.py',
    'agent/background/standard.py',
    'agent/preparation/config_clone.py',
    'agent/preparation/context.py',
    'agent/runtime/ownership.py',
    'agent/conversation/preparation.py',
    'agent/preparation/core_policy.py',
    'agent/creator/run.py',
    'agent/icon.py',
    'agent/catalog.py',
    'agent/mcp_passthrough.py',
    'agent/preparation/monitoring_catalog.py',
    'agent/preparation/model_parameters.py',
    'agent/naming.py',
    'agent/nl2agent/drafts.py',
    'agent/creator/draft_commands.py',
    'agent/nl2agent/callback.py',
    'agent/nl2agent/tools.py',
    'agent/conversation/projection.py',
    'agent/policy.py',
    'agent/preparation/compiler.py',
    'agent/preparation/evaluation_snapshot.py',
    'agent/preparation/inputs.py',
    'agent/preparation/knowledge_search.py',
    'agent/preparation/request.py',
    'agent/preparation/resources.py',
    'agent/preparation/run.py',
    'agent/preparation/tools.py',
    'agent/prepared/projection.py',
    'agent/prepared/turn.py',
    'agent/preprocessing.py',
    'agent/profile.py',
    'agent/prompt_generation.py',
    'agent/read.py',
    'agent/preparation/reasoning.py',
    'agent/preparation/resource_resolver.py',
    'agent/runtime/client.py',
    'agent/configuration.py',
    'agent/system/provider.py',
    'agent/system/initialize.py',
    'agent/system/release.py',
    'agent/transfer.py',
    'agent/versions.py',
    'agent/workbench.py',
    'automation/agentos_callback.py',
    'automation/capabilities.py',
    'automation/confirmation.py',
    'automation/conversation.py',
    'automation/intent/service.py',
    'automation/prompt.py',
    'automation/proposal.py',
    'automation/runner.py',
    'automation/scheduler.py',
    'automation/service.py',
    'configuration/tenant/public_models.py',
    'configuration/tenant/service.py',
    'configuration/tenant/settings.py',
    'configuration/user/memory.py',
    'configuration/web_branding.py',
    'conversation/agent_history.py',
    'conversation/creation_history.py',
    'conversation/creation_mode.py',
    'conversation/creator/checkpoints.py',
    'conversation/creator/execution.py',
    'conversation/creator/histories.py',
    'conversation/creator/runtime.py',
    'conversation/creator/targets.py',
    'conversation/model_preferences.py',
    'conversation/pins.py',
    'conversation/skill_history.py',
    'conversation/history_projection.py',
    'conversation/service.py',
    'conversation/sharing.py',
    'evaluation/analysis.py',
    'evaluation/annotations.py',
    'evaluation/case_generation.py',
    'evaluation/common.py',
    'evaluation/dispatch.py',
    'evaluation/evaluators.py',
    'evaluation/execution.py',
    'evaluation/maintenance.py',
    'evaluation/queries.py',
    'evaluation/reporting/fonts.py',
    'evaluation/reporting/report.py',
    'evaluation/rules.py',
    'evaluation/runs.py',
    'evaluation/scoring.py',
    'evaluation/sets.py',
    'evaluation/spreadsheet.py',
    'file/access.py',
    'file/cleanse/projection.py',
    'file/cleanse/authorization.py',
    'file/cleanse/cancellation.py',
    'file/cleanse/consumer.py',
    'file/cleanse/execution.py',
    'file/cleanse/executor.py',
    'file/cleanse/jobs.py',
    'file/cleanse/lease.py',
    'file/cleanse/lifespan.py',
    'file/cleanse/queue.py',
    'file/cleanse/release.py',
    'file/cleanse/root.py',
    'file/cleanse/service.py',
    'file/cleanse/worker.py',
    'file/image_content.py',
    'file/image_proxy.py',
    'file/knowledge/artifact_cleanup.py',
    'file/knowledge/cleanse_release.py',
    'file/knowledge/cleanse_service.py',
    'file/local_knowledge_source.py',
    'file/local_source_staging.py',
    'file/office_preview.py',
    'file/preview.py',
    'file/process_cleanse_executor.py',
    'file/run_cleanse/authorization.py',
    'file/run_cleanse/service.py',
    'file/service.py',
    'file/object_deletion.py',
    'file/preview_storage.py',
    'file/download.py',
    'file/streaming.py',
    'file/source/authorization.py',
    'file/source/finalize.py',
    'file/source/publish.py',
    'file/source/reconcile.py',
    'file/source/recovery.py',
    'file/source/upload.py',
    'file/staged_local_binding.py',
    'file/staged_local_source.py',
    'file/upload/utils.py',
    'file/upload/admission.py',
    'file/upload/quota.py',
    'file/upload/quota_read.py',
    'file/upload/context.py',
    'knowledge_base/admission.py',
    'knowledge_base/catalog_policy.py',
    'knowledge_base/chunk/browser.py',
    'knowledge_base/chunk/creation.py',
    'knowledge_base/chunk/deletion.py',
    'knowledge_base/chunk/payload.py',
    'knowledge_base/chunk/update.py',
    'knowledge_base/chunk/write_authorization.py',
    'knowledge_base/chunks_authorization.py',
    'knowledge_base/collection/authorization.py',
    'knowledge_base/collection/metadata_authorization.py',
    'knowledge_base/creation.py',
    'knowledge_base/document_admission.py',
    'knowledge_base/document_append.py',
    'knowledge_base/document_images.py',
    'knowledge_base/documents.py',
    'knowledge_base/inventory.py',
    'knowledge_base/inventory_records.py',
    'knowledge_base/names.py',
    'knowledge_base/providers/catalog.py',
    'knowledge_base/providers/configuration.py',
    'knowledge_base/quota/rules.py',
    'knowledge_base/quota/read.py',
    'knowledge_base/quota/allocation_read.py',
    'knowledge_base/quota/write.py',
    'knowledge_base/quota/config_records.py',
    'knowledge_base/personal_quota_configuration.py',
    'knowledge_base/personal_capacity/access.py',
    'knowledge_base/personal_capacity/read.py',
    'knowledge_base/personal_capacity/service.py',
    'knowledge_base/personal_capacity/management.py',
    'knowledge_base/personal_capacity/projection.py',
    'knowledge_base/personal_capacity/display.py',
    'knowledge_base/collection/statistics.py',
    'knowledge_base/quota/allocation_rules.py',
    'knowledge_base/quota/usage_read.py',
    'knowledge_base/quota/usage.py',
    'knowledge_base/platform_quota/service.py',
    'knowledge_base/platform_quota/read.py',
    'knowledge_base/usage/projection.py',
    'knowledge_base/quota/authorization.py',
    'knowledge_base/seed_documents.py',
    'knowledge_base/source/reference.py',
    'knowledge_base/summary/metadata.py',
    'knowledge_base/authorization.py',
    'knowledge_base/base_deletion/execute.py',
    'knowledge_base/base_deletion/authorization.py',
    'knowledge_base/base_deletion/coordinator.py',
    'knowledge_base/base_deletion/public.py',
    'knowledge_base/base_metadata.py',
    'knowledge_base/clustering.py',
    'knowledge_base/common.py',
    'knowledge_base/content.py',
    'knowledge_base/content_authorization.py',
    'knowledge_base/deletion/execute.py',
    'knowledge_base/deletion/coordinator.py',
    'knowledge_base/deletion/journal.py',
    'knowledge_base/deletion/public.py',
    'knowledge_base/deletion/selection.py',
    'knowledge_base/deprovision.py',
    'knowledge_base/external_unlink.py',
    'knowledge_base/file/authorization.py',
    'knowledge_base/file/projection.py',
    'knowledge_base/file/reader.py',
    'knowledge_base/file/listing.py',
    'knowledge_base/file/source_display.py',
    'knowledge_base/health.py',
    'knowledge_base/hybrid.py',
    'knowledge_base/hybrid_tags.py',
    'knowledge_base/image_ticket.py',
    'knowledge_base/ingestion/admission.py',
    'knowledge_base/ingestion/coordinator.py',
    'knowledge_base/ingestion/dispatch.py',
    'knowledge_base/ingestion/journal.py',
    'knowledge_base/ingestion/selection.py',
    'knowledge_base/legacy/tasks.py',
    'knowledge_base/legacy/migration.py',
    "knowledge_base/legacy/chunk_migration.py",
    "knowledge_base/legacy/image.py",
    "knowledge_base/legacy/vector_file_links.py",
    'knowledge_base/legacy/task_archive.py',
    'knowledge_base/legacy/vectors.py',
    'knowledge_base/listing.py',
    'knowledge_base/management.py',
    'knowledge_base/mount.py',
    'knowledge_base/owner_cleanup.py',
    'knowledge_base/permission.py',
    'knowledge_base/runtime_inspection.py',
    'knowledge_base/providers/aidp.py',
    'knowledge_base/providers/datamate.py',
    'knowledge_base/providers/dify.py',
    'knowledge_base/providers/haotian.py',
    'knowledge_base/providers/idata.py',
    'knowledge_base/providers/ragflow.py',
    'knowledge_base/providers/shared_aidp.py',
    'knowledge_base/quota/formatting.py',
    'knowledge_base/recommendation.py',
    'knowledge_base/scope.py',
    'knowledge_base/search_authorization.py',
    'knowledge_base/service.py',
    'knowledge_base/source/deletion.py',
    'knowledge_base/source/inspection.py',
    'knowledge_base/summary/generate.py',
    'knowledge_base/summary/coordinator.py',
    'knowledge_base/summary/dispatch.py',
    'knowledge_base/summary/schedule.py',
    'knowledge_base/summary/service.py',
    'knowledge_base/summary/settings.py',
    'knowledge_base/tag_projection.py',
    'knowledge_base/tool_files.py',
    'knowledge_base/usage/cache.py',
    'mcp/access.py',
    'mcp/common.py',
    'mcp/containers.py',
    'mcp/health.py',
    'mcp/openapi.py',
    'mcp/provisioning.py',
    'mcp/permission.py',
    'mcp/registration.py',
    'mcp/service.py',
    'mcp/tools.py',
    'memory/access.py',
    'memory/agentos_callback.py',
    'memory/context.py',
    'memory/dreaming/drafts.py',
    'memory/dreaming/preferences.py',
    'memory/dreaming/scheduler.py',
    'memory/dreaming/service.py',
    'memory/dreaming/summarizer.py',
    'memory/embedding.py',
    'memory/extraction.py',
    'memory/index.py',
    'memory/ingestion.py',
    'memory/long_term.py',
    'memory/provider.py',
    'memory/providers/configuration.py',
    'memory/providers/service.py',
    'memory/records.py',
    'memory/retrieval.py',
    'memory/runtime_embedding.py',
    'model/grants.py',
    'model/configuration.py',
    'model/health.py',
    'model/probe.py',
    'model/provider.py',
    'model/providers/base.py',
    'model/providers/dashscope_provider.py',
    'model/providers/modelengine_provider.py',
    'model/providers/openai_provider.py',
    'model/providers/silicon_provider.py',
    'model/providers/tokenpony_provider.py',
    'model/catalog.py',
    'model/reasoning.py',
    'model/registry.py',
    'model/runtime_api.py',
    'model/capacity.py',
    'model/commands.py',
    'model/creator_snapshot.py',
    'model/legacy_snapshot.py',
    'model/management.py',
    'model/metadata.py',
    'model/media.py',
    'model/migration_review.py',
    'model/outlet/legacy.py',
    'model/outlet/migration.py',
    'model/outlet/projection.py',
    'model/profiles.py',
    'model/resolver.py',
    'model/run/controls.py',
    'model/runtime_options.py',
    'monitoring/identity.py',
    'northbound/service.py',
    'notification/service.py',
    'permission/api_keys.py',
    'permission/asset_owner.py',
    'identity/authentication.py',
    'identity/custom_roles.py',
    'identity/cas.py',
    'identity/display.py',
    'identity/gateway_lookup.py',
    'identity/groups.py',
    'identity/invitations.py',
    'identity/local_session.py',
    'identity/northbound.py',
    'identity/oauth.py',
    'identity/registration.py',
    'identity/roles.py',
    'identity/tenants.py',
    'identity/users.py',
    'permission/group_grants.py',
    'permission/resource_grants.py',
    'repository/agent/bundles.py',
    'repository/agent/common.py',
    'repository/agent/icons.py',
    'repository/agent/installation.py',
    'repository/agent/listing.py',
    'repository/agent/official.py',
    'repository/agent/publishing.py',
    'repository/agent/sync.py',
    'repository/knowledge_naming.py',
    'repository/mcp/service.py',
    'repository/precheck.py',
    'repository/review_notifications.py',
    'repository/reviews.py',
    'repository/skill_installations.py',
    'skill/creation.py',
    'skill/draft_migration.py',
    'skill/files.py',
    'skill/local_config.py',
    'skill/naming.py',
    'skill/params.py',
    'skill/permission.py',
    'skill/service.py',
    'skill/repository.py',
    'skill/transfer.py',
    'tag/identity.py',
    'system/recovery.py',
    'tag/library.py',
    'tag/projection.py',
    'tag/document_projection.py',
    'tag/resources.py',
    'tool/common.py',
    'tool/configuration.py',
    'tool/discovery.py',
    'tool/knowledge_validation.py',
    'tool/langchain.py',
    'tool/analysis_validation.py',
    'tool/validation.py',
}

LEGACY_MODULE_NAMES = {
    "agent_management_service",
    "agent_naming_service",
    "agent_read_service",
    "agent_run_context",
    "agent_runtime_service",
    "agent_service",
    "knowledge_base_common",
    "knowledge_base_deletion_service",
    "knowledge_base_list_service",
    "knowledge_base_management_service",
    "knowledge_base_permission_service",
    "model_resolver_service",
    "skill_service",
    "skill_support",
    "vectordatabase_service",
}

LEGACY_MODEL_MODULE_NAMES = {
    "model_capacity_suggestion_service",
    "model_gateway_service",
    "model_health_service",
    "model_management_service",
    "model_provider_service",
}

DEFAULT_MODULE_LINE_LIMIT = 1500
MODEL_MODULE_LINE_LIMIT = 1500
MODULE_LINE_LIMITS = {}


def _project_python_files(root):
    """Scan project sources without descending into local Python environments."""
    for directory, subdirectories, filenames in os.walk(root):
        subdirectories[:] = [
            name
            for name in subdirectories
            if name not in {".venv", "venv", "__pycache__"}
            and not (Path(directory) / name / "pyvenv.cfg").is_file()
        ]
        for filename in filenames:
            if filename.endswith(".py"):
                yield Path(directory) / filename


def test_migrated_management_services_have_single_canonical_location():
    actual_modules = {
        path.relative_to(MANAGEMENT_SERVICES).as_posix()
        for path in MANAGEMENT_SERVICES.rglob("*.py")
        if path.name != "__init__.py"
    }

    assert actual_modules == MIGRATED_MODULES
    assert all(
        not (BACKEND_ROOT / "services" / f"{module_name}.py").exists()
        for module_name in LEGACY_MODULE_NAMES | LEGACY_MODEL_MODULE_NAMES
    )
    assert not list((BACKEND_ROOT / "services" / "providers").rglob("*.py"))


def test_migrated_management_services_stay_within_line_budgets():
    oversized_modules = {
        relative_path: line_count
        for path in MANAGEMENT_SERVICES.rglob("*.py")
        if (line_count := len(path.read_text(encoding="utf-8").splitlines()))
        > (
            MODEL_MODULE_LINE_LIMIT
            if (
                relative_path := path.relative_to(MANAGEMENT_SERVICES).as_posix()
            ).startswith(("model/", "agent/", "skill/", "knowledge_base/"))
            else MODULE_LINE_LIMITS.get(relative_path, DEFAULT_MODULE_LINE_LIMIT)
        )
    }

    assert oversized_modules == {}


def test_source_and_tests_do_not_reference_legacy_module_paths():
    module_pattern = "|".join(
        re.escape(module_name)
        for module_name in sorted(LEGACY_MODULE_NAMES, key=len, reverse=True)
    )
    legacy_reference = re.compile(
        rf"(?<!management\.)(?:backend\.)?services\.({module_pattern})(?![A-Za-z0-9_])"
    )
    unexpected_references = []

    for source_root in (BACKEND_ROOT, PROJECT_ROOT / "infrastructure", PROJECT_ROOT / "web", PROJECT_ROOT / "sdk", PROJECT_ROOT / "test"):
        for source_file in _project_python_files(source_root):
            if source_file == Path(__file__):
                continue
            if legacy_reference.search(source_file.read_text(encoding="utf-8")):
                unexpected_references.append(
                    source_file.relative_to(PROJECT_ROOT).as_posix()
                )

    assert unexpected_references == []


def test_management_services_do_not_import_runtime_implementation_modules():
    invalid_imports = []

    for source_file in MANAGEMENT_SERVICES.rglob("*.py"):
        tree = ast.parse(
            source_file.read_text(encoding="utf-8"), filename=str(source_file)
        )
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported_modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                imported_modules = [node.module or ""]
            else:
                continue

            for imported_module in imported_modules:
                if imported_module.startswith("runtime.services"):
                    invalid_imports.append(f"{source_file.name}: {imported_module}")

    assert invalid_imports == []


def test_agent_services_do_not_restore_test_only_entry_points():
    retired_names = {
        "load_default_agents_json_file",
        "insert_related_agent_impl",
        "get_agent_id_by_name",
        "delete_related_agent_impl",
        "get_runtime_sub_agent_adapter",
        "list_runtime_sub_agent_adapters",
    }
    assert not (MANAGEMENT_SERVICES / "agent/runtime_sub_agent_adapter.py").exists()
    for source_file in (MANAGEMENT_SERVICES / "agent").glob("*.py"):
        tree = ast.parse(source_file.read_text(encoding="utf-8"))
        definitions = {
            node.name for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        }
        assert not definitions & retired_names, source_file


def test_agent_shared_types_and_utilities_have_canonical_locations():
    shared_types = {
        "AgentModelProjection", "AgentRunContext", "SystemAgentRef", "WorkbenchReleaseManifest",
    }
    contract = ast.parse((BACKEND_ROOT / "contracts/agent/requests.py").read_text(encoding="utf-8"))
    # The business file also owns the API request models after their migration.
    assert shared_types <= {node.name for node in contract.body if isinstance(node, ast.ClassDef)}
    for source in (MANAGEMENT_SERVICES / "agent").glob("*.py"):
        tree = ast.parse(source.read_text(encoding="utf-8"))
        assert not {node.name for node in tree.body if isinstance(node, ast.ClassDef)} & shared_types
    for name in (
        "agent_profile_utils", "agent_stream_utils", "agent_transfer_utils", "context_utils",
        "time_context_utils", "prompt_template_utils", "memory_tool_prompt", "automation_tool_prompt",
        "final_answer_projection", "content_classifier_utils",
    ):
        assert not (BACKEND_ROOT / "utils" / f"{name}.py").exists()


def test_skill_knowledge_utilities_have_canonical_locations():
    for name in ("skill_import_utils", "skill_params_utils", "document_vector_utils", "task_status_utils"):
        assert not (BACKEND_ROOT / "utils" / f"{name}.py").exists()
    assert not (MANAGEMENT_SERVICES / "skill/support.py").exists()
    for source in (BACKEND_ROOT / "management/db").glob("*.py"):
        tree = ast.parse(source.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                assert not (node.module or "").startswith("management.services"), source


def test_management_image_uses_kombu_without_packaging_the_legacy_worker():
    manifest = tomllib.loads((BACKEND_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    extras = manifest["project"]["optional-dependencies"]
    management = {
        re.split(r'[<>=\[]', requirement, maxsplit=1)[0]
        for requirement in extras['management-cleanse']
    }
    assert "kombu" in management
    assert management.isdisjoint({"celery", "flower"})

    dockerfile = PROJECT_ROOT / "deploy/images/dockerfiles/main/Dockerfile"
    assert "backend/data_process/" not in dockerfile.read_text(encoding="utf-8")
    assert not (MANAGEMENT_SERVICES / "knowledge_base/task_state.py").exists()


def test_shared_agent_execution_and_management_service_boundaries():
    def check_imports(source, forbidden):
        for node in ast.walk(ast.parse(source.read_bytes())):
            if isinstance(node, ast.Import):
                modules = [item.name for item in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [f"{node.module}.{item.name}" for item in node.names]
            else:
                continue
            for module in modules:
                name = module.removeprefix("backend.")
                assert not name.startswith(forbidden), (source, node.lineno, module)

    assert not (BACKEND_ROOT / "agent_execution").exists()
    assert not (PROJECT_ROOT / "agent_execution").exists()
    for pattern in (
        "backend/tools/*.py", "backend/tools/nl2agent/**/*.py", "backend/contracts/**/*.py",
        "backend/permission/authorization/*.py", "sdk/nexent/core/agents/**/*.py",
        "web/server/**/*.py", "infrastructure/rdb/agent*.py", "backend/tools/snapshot/*.py",
        "backend/tools/automation/*.py", "sdk/nexent/core/models/*.py", "backend/tools/skill/*.py",
    ):
        for source in PROJECT_ROOT.glob(pattern):
            check_imports(source, ("management.", "runtime.", "ops.", "gateway."))
    for name in ("memory/access.py", "memory/dreaming/preferences.py", "evaluation/annotations.py"):
        check_imports(MANAGEMENT_SERVICES / name, ("fastapi.", "starlette.", "management.api."))
    for name in ("config", "dreaming", "record", "long_term"):
        check_imports(BACKEND_ROOT / "management/api/memory" / f"{name}.py", ("management.db.", "infrastructure.rdb."))


def test_business_modules_do_not_reexport_same_name_imports():
    violations = []
    for source in BACKEND_ROOT.rglob("*.py"):
        if source.name == "__init__.py" or any(part.startswith(".") for part in source.relative_to(BACKEND_ROOT).parts):
            continue
        for node in ast.parse(source.read_bytes()).body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    if alias.name == alias.asname:
                        violations.append((str(source.relative_to(BACKEND_ROOT)), node.lineno, alias.name))
    assert not violations


def test_management_api_does_not_import_database_modules():
    violations = []
    for source in (BACKEND_ROOT / "management" / "api").rglob("*.py"):
        for node in ast.walk(ast.parse(source.read_bytes())):
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            prefix = ""
            if isinstance(node, ast.ImportFrom):
                if node.level:
                    package = source.relative_to(BACKEND_ROOT).parts[:-node.level]
                    prefix = ".".join(package) + "."
                if node.module:
                    prefix += node.module + "."
            for alias in node.names:
                target = (prefix + alias.name).removeprefix("backend.")
                if (target + ".").startswith(("management.db.", "infrastructure.rdb.")):
                    violations.append((str(source.relative_to(BACKEND_ROOT)), node.lineno, target))
    assert not violations


def test_management_services_do_not_import_fastapi():
    violations = []
    for source in MANAGEMENT_SERVICES.rglob("*.py"):
        for node in ast.walk(ast.parse(source.read_bytes())):
            if isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            elif isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            else:
                continue
            if any(module.split(".")[0] == "fastapi" for module in modules):
                violations.append((source.relative_to(MANAGEMENT_SERVICES), node.lineno))
    assert not violations


def test_shared_execution_engines_are_sdk_only():
    backend_packages = {
        "contracts", "agentos", "gateway", "infrastructure", "management", "model",
        "ops", "permission", "plugins", "runtime", "tools", "web",
    }
    for package in ("core/agents/evaluation", "monitor/trajectory", "core/models", "core/model_service/adapters"):
        sources = list((PROJECT_ROOT / "sdk/nexent" / package).glob("*.py"))
        assert sources
        for source in sources:
            for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
                if isinstance(node, ast.ImportFrom) and not node.level:
                    names = [node.module]
                elif isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                else:
                    continue
                for name in names:
                    assert name.split(".")[0] not in backend_packages, (source, name)
