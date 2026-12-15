# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import os
from pathlib import Path
from dotenv import load_dotenv
from ..configuration import _build_otlp_headers, _require_choice, _require_positive, _resolve_app_version, parse_agent_core, parse_port, parse_positive_float, parse_positive_int, parse_similarity_threshold, validate_deployment_version

# Environment initialization
# Repository-root callers import this module through the backend namespace.
# Load environment variables
# Explicitly sourced deployment variables take precedence over a nearby
# developer .env file. This is required for tmux/K8s-local verification and
# avoids silently replacing operator-provided service addresses.
_ENVIRONMENT_LOADED = load_dotenv(override=False)
_CONFIG_DIRECTORY = Path(__file__).resolve().parents[2] / 'configs'

# One deployment owns the execution Core; persisted Agent fields are legacy metadata.
NEXENT_AGENT_CORE = parse_agent_core(os.getenv('NEXENT_AGENT_CORE', 'smolagents'))

# Shared repository listings can be visible across tenants when enabled.
# Install operations still create a copy owned by the caller tenant.
ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY = os.getenv('ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY', 'false').lower() in ('true', '1', 'yes', 'on')

# Operations service configuration
OPS_PORT = parse_port(os.getenv('OPS_PORT'), 'OPS_PORT', 5016)
OPS_MONITORING_ENABLED = (os.getenv('OPS_MONITORING_ENABLED') or 'true').lower() == 'true'
OPS_MONITORING_TIMEZONE = os.getenv('OPS_MONITORING_TIMEZONE', 'UTC')
OPS_MONITORING_REPLICAS = int(os.getenv('OPS_MONITORING_REPLICAS', '0'))

# Elasticsearch Configuration
ES_HOST = os.getenv('ELASTICSEARCH_HOST')
ES_API_KEY = os.getenv('ELASTICSEARCH_API_KEY')
ES_PASSWORD = os.getenv('ELASTIC_PASSWORD')
ELASTICSEARCH_SERVICE = os.getenv('ELASTICSEARCH_SERVICE')
NL2AGENT_ES_SEARCH_CONCURRENCY = parse_positive_int(os.getenv('NL2AGENT_ES_SEARCH_CONCURRENCY'), 'NL2AGENT_ES_SEARCH_CONCURRENCY', 8)
NL2AGENT_ES_PROCESS_SEARCH_CONCURRENCY = parse_positive_int(os.getenv('NL2AGENT_ES_PROCESS_SEARCH_CONCURRENCY'), 'NL2AGENT_ES_PROCESS_SEARCH_CONCURRENCY', 8)
NL2AGENT_EMBEDDING_MIN_SIMILARITY = parse_similarity_threshold(os.getenv('NL2AGENT_EMBEDDING_MIN_SIMILARITY'), 'NL2AGENT_EMBEDDING_MIN_SIMILARITY', 0.5)
NL2AGENT_KNOWLEDGE_MIN_SIMILARITY = parse_similarity_threshold(os.getenv('NL2AGENT_KNOWLEDGE_MIN_SIMILARITY'), 'NL2AGENT_KNOWLEDGE_MIN_SIMILARITY', 0.6)

# Data Processing Service Configuration
DATA_PROCESS_SERVICE = os.getenv('DATA_PROCESS_SERVICE')
RUNTIME_SERVICE_URL = os.getenv('RUNTIME_SERVICE_URL', 'http://localhost:5014').rstrip('/')
AGENTOS_STREAM_OPEN_TIMEOUT_SECONDS = parse_positive_float(os.getenv('AGENTOS_STREAM_OPEN_TIMEOUT_SECONDS'), 'AGENTOS_STREAM_OPEN_TIMEOUT_SECONDS', 60.0)
# Downstream verification settings; Gateway owns its upstream configuration.
# Staged compatibility flag; shipped deployment and the standalone image enable it.
GATEWAY_AUTH_ENABLED = _require_choice(os.getenv('GATEWAY_AUTH_ENABLED', 'false').lower(), ('true', 'false'), 'GATEWAY_AUTH_ENABLED must be true or false') == 'true'
GATEWAY_SIGNING_SECRET = os.getenv('GATEWAY_SIGNING_SECRET', '')
GATEWAY_SERVICE_URL = os.getenv('GATEWAY_SERVICE_URL', 'http://localhost:5013').rstrip('/')
CLIP_MODEL_PATH = os.getenv('CLIP_MODEL_PATH')
TABLE_TRANSFORMER_MODEL_PATH = os.getenv('TABLE_TRANSFORMER_MODEL_PATH')
UNSTRUCTURED_DEFAULT_MODEL_INITIALIZE_PARAMS_JSON_PATH = os.getenv('UNSTRUCTURED_DEFAULT_MODEL_INITIALIZE_PARAMS_JSON_PATH')

# Knowledge-base uploads have an independently configurable hard ceiling.
MAX_KNOWLEDGE_FILE_SIZE_MB = parse_positive_int(os.getenv('MAX_KNOWLEDGE_FILE_SIZE_MB'), 'MAX_KNOWLEDGE_FILE_SIZE_MB', 100)
MAX_KNOWLEDGE_FILE_SIZE_BYTES = MAX_KNOWLEDGE_FILE_SIZE_MB * 1024 * 1024
UPLOAD_FOLDER = os.getenv('UPLOAD_FOLDER', 'uploads')
PROJECT_CONFIG_DIR = Path(os.getenv('PROJECT_CONFIG_DIR') or Path(UPLOAD_FOLDER) / 'project-config')
FILE_UPLOAD_SIZE_LIMIT = os.getenv('FILE_UPLOAD_SIZE_LIMIT', '10')
# Only an explicit "true" (case-insensitive) turns file previews into downloads.
DISABLE_FILE_PREVIEW = os.getenv('DISABLE_FILE_PREVIEW', 'false').strip().lower() == 'true'
AGENT_WORKSPACE_ROOT = os.getenv('AGENT_WORKSPACE_ROOT', '/mnt/nexent/workdir')
NEXENT_SANDBOX_PROVIDER = os.getenv('NEXENT_SANDBOX_PROVIDER', 'docker').strip().lower()
NEXENT_SANDBOX_ENABLED = os.getenv('NEXENT_SANDBOX_ENABLED', 'true').strip().lower() == 'true'
NEXENT_SANDBOX_WORKSPACE_MODE = os.getenv('NEXENT_SANDBOX_WORKSPACE_MODE', 'legacy')
NEXENT_SANDBOX_CONTAINER_WORKSPACE_ROOT = os.getenv('NEXENT_SANDBOX_CONTAINER_WORKSPACE_ROOT', '')
NEXENT_SANDBOX_DOCKER_WORKSPACE_SOURCE = os.getenv('NEXENT_SANDBOX_DOCKER_WORKSPACE_SOURCE', '')
_DEFAULT_SANDBOX_FAILURE_POLICY = 'error' if NEXENT_SANDBOX_PROVIDER == 'kubernetes' else 'local'
NEXENT_SANDBOX_FAILURE_POLICY = os.getenv('NEXENT_SANDBOX_FAILURE_POLICY', _DEFAULT_SANDBOX_FAILURE_POLICY)
# Kubernetes identity is injected only into the trusted Runtime Pod.
NEXENT_RUNTIME_DEPLOYMENT_ID = os.getenv('NEXENT_RUNTIME_DEPLOYMENT_ID', '')
NEXENT_RUNTIME_POD_NAMESPACE = os.getenv('NEXENT_RUNTIME_POD_NAMESPACE', '')
NEXENT_RUNTIME_POD_NAME = os.getenv('NEXENT_RUNTIME_POD_NAME', '')
NEXENT_RUNTIME_POD_UID = os.getenv('NEXENT_RUNTIME_POD_UID', '')
NEXENT_RUNTIME_POD_IP = os.getenv('NEXENT_RUNTIME_POD_IP', '')
NEXENT_RUNTIME_CONTAINER_NAME = os.getenv('NEXENT_RUNTIME_CONTAINER_NAME', 'nexent-runtime')
NEXENT_SANDBOX_WORKSPACE_CLAIM = os.getenv('NEXENT_SANDBOX_WORKSPACE_CLAIM', '')
NEXENT_SANDBOX_WORKSPACE_MOUNT = os.getenv('NEXENT_SANDBOX_WORKSPACE_MOUNT', '/mnt/nexent')
NEXENT_SANDBOX_SINGLE_NODE_DEVELOPMENT = os.getenv('NEXENT_SANDBOX_SINGLE_NODE_DEVELOPMENT', 'false').lower() == 'true'
NEXENT_SANDBOX_EXECUTION_UID = int(os.getenv('NEXENT_SANDBOX_EXECUTION_UID', '1000'))
NEXENT_SANDBOX_EXECUTION_GID = int(os.getenv('NEXENT_SANDBOX_EXECUTION_GID', '1000'))
ROOT_DIR = os.getenv('ROOT_DIR')
PER_WAVE_TIMEOUT = int(os.getenv('DP_SPLIT_WAIT_TIMEOUT_PER_WAVE_S', '30'))
MAX_TIMEOUT = int(os.getenv('DP_SPLIT_WAIT_TIMEOUT_MAX_S', '1800'))

# Document deletion coordination.  The Redis deletion fence itself never
# expires; these values only bound one drain attempt and background retry
# cadence while workers finish an in-flight request.
DOCUMENT_DELETE_DRAIN_TIMEOUT_S = float(os.getenv('DOCUMENT_DELETE_DRAIN_TIMEOUT_S', '30'))
DOCUMENT_DELETE_RETRY_INTERVAL_S = float(os.getenv('DOCUMENT_DELETE_RETRY_INTERVAL_S', '2'))

# Agent automation runtime configuration
AGENT_AUTOMATION_ENABLED = os.getenv('AGENT_AUTOMATION_ENABLED', 'true').lower() in ('true', '1', 'yes', 'on')
AGENT_AUTOMATION_POLL_INTERVAL_SECONDS = int(os.getenv('AGENT_AUTOMATION_POLL_INTERVAL_SECONDS', '5'))
AGENT_AUTOMATION_MAX_CONCURRENT_RUNS = int(os.getenv('AGENT_AUTOMATION_MAX_CONCURRENT_RUNS', '2'))

# Unified tag document retrieval projection rollout flag. When enabled, document
# assignments are projected to retrieval providers and tracked in the
# document_tag_projection ledger; canonical assignments are never rolled back
# when a provider rejects or delays a projection.
TAG_DOCUMENT_PROJECTION_ENABLED = os.getenv('TAG_DOCUMENT_PROJECTION_ENABLED', 'true').lower() in ('true', '1', 'yes', 'on')
AGENT_AUTOMATION_LEASE_SECONDS = int(os.getenv('AGENT_AUTOMATION_LEASE_SECONDS', '120'))
AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS = int(os.getenv('AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS', '1800'))
AGENT_AUTOMATION_SHUTDOWN_GRACE_SECONDS = int(os.getenv('AGENT_AUTOMATION_SHUTDOWN_GRACE_SECONDS', '30'))
AGENT_AUTOMATION_MIN_INTERVAL_SECONDS = int(os.getenv('AGENT_AUTOMATION_MIN_INTERVAL_SECONDS', '5'))
# Timeout in seconds for invoking external A2A agents (runtime sub-agent path and northbound direct calls)
A2A_AGENT_INVOCATION_TIMEOUT_SECONDS = float(os.getenv('A2A_AGENT_INVOCATION_TIMEOUT_SECONDS', '900'))

# Queue-plus-execution deadline for one Jiuwen local-child or external A2A call (seconds).
# The parent model deadline may shorten this limit; it does not replace the A2A HTTP deadline.
RUNTIME_AGENT_COLLABORATION_TIMEOUT_SECONDS = parse_positive_float(os.getenv('RUNTIME_AGENT_COLLABORATION_TIMEOUT_SECONDS'), 'RUNTIME_AGENT_COLLABORATION_TIMEOUT_SECONDS', 300.0)
# Jiuwen's outer deadline for one tool.invoke, including A2A and controlled Python tools (seconds).
# Pass it through run parameters and ToolCard metadata instead of changing Jiuwen's process-global default.
# For longer A2A calls, increase this, the collaboration limit and A2A_AGENT_INVOCATION_TIMEOUT_SECONDS together.
DEFAULT_TOOL_CALL_TIMEOUT = parse_positive_float(os.getenv('DEFAULT_TOOL_CALL_TIMEOUT'), 'DEFAULT_TOOL_CALL_TIMEOUT', 300.0)

# Container-internal skills storage path
CONTAINER_SKILLS_PATH = os.getenv('SKILLS_PATH')

# Container-internal official skills ZIP directory
OFFICIAL_SKILLS_ZIP_PATH = os.getenv('OFFICIAL_SKILLS_ZIP_PATH', '/mnt/nexent/official-skills-zip')

# Container-internal official agents bundle directory (one JSON per agent)
OFFICIAL_AGENTS_PATH = os.getenv('OFFICIAL_AGENTS_PATH', '/mnt/nexent/official-agents')
OFFICIAL_AGENT_PROFILES = os.getenv('OFFICIAL_AGENT_PROFILES', '')

# LibreOffice profile directory
LIBREOFFICE_PROFILE_DIR = os.getenv('LIBREOFFICE_PROFILE_DIR', str(Path.home() / '.cache' / 'nexent' / 'libreoffice-profile'))

# Native account authentication
JWT_SECRET = os.getenv("JWT_SECRET", "")
JWT_ISSUER = os.getenv("JWT_ISSUER", "nexent")

# Dedicated signing key for opaque independent-AIDP image references. The JWT
# fallback keeps existing deployments functional while allowing key separation.
IND_AIDP_IMAGE_SIGNING_KEY = os.getenv('IND_AIDP_IMAGE_SIGNING_KEY') or JWT_SECRET

# OAuth Configuration
OAUTH_CALLBACK_BASE_URL = os.getenv('OAUTH_CALLBACK_BASE_URL', '').rstrip('/')
OAUTH_SSL_VERIFY = os.getenv('OAUTH_SSL_VERIFY', 'true').lower() == 'true'
OAUTH_CA_BUNDLE = os.getenv('OAUTH_CA_BUNDLE', '')

# OAuth login mode:
# - disabled: hide OAuth login entries and disable automatic OAuth redirects.
# - button: show configured OAuth providers as optional login entries.
# - force: automatically redirect when exactly one OAuth provider is configured.
OAUTH_LOGIN_MODE = os.getenv('OAUTH_LOGIN_MODE', 'button').lower()

# CAS SSO Configuration
CAS_ENABLED = os.getenv('CAS_ENABLED', 'false').lower() in ('true', '1', 'yes', 'on')
CAS_SERVER_URL = os.getenv('CAS_SERVER_URL', '').rstrip('/')

# Optional backend-only URL for CAS servers reachable through an internal container network.
CAS_INTERNAL_SERVER_URL = os.getenv('CAS_INTERNAL_SERVER_URL', '').rstrip('/')
CAS_VALIDATE_PATH = os.getenv('CAS_VALIDATE_PATH', '/p3/serviceValidate')
CAS_CALLBACK_BASE_URL = os.getenv('CAS_CALLBACK_BASE_URL', OAUTH_CALLBACK_BASE_URL).rstrip('/')

# CAS login mode:
# - disabled: disable CAS login entry and automatic CAS redirects.
# - button: show CAS as an optional login entry.
# - force: automatically redirect unauthenticated users to CAS login.
CAS_LOGIN_MODE = os.getenv('CAS_LOGIN_MODE', 'disabled').lower()
CAS_USER_ATTRIBUTE = os.getenv('CAS_USER_ATTRIBUTE', '')
CAS_EMAIL_ATTRIBUTE = os.getenv('CAS_EMAIL_ATTRIBUTE', 'email')
CAS_ROLE_ATTRIBUTE = os.getenv('CAS_ROLE_ATTRIBUTE', 'role')
CAS_DEFAULT_ROLE = os.getenv('CAS_DEFAULT_ROLE', 'USER').strip().upper()
CAS_TENANT_ATTRIBUTE = os.getenv('CAS_TENANT_ATTRIBUTE', 'tenant_id')
CAS_DEFAULT_TENANT_ID = os.getenv('CAS_DEFAULT_TENANT_ID', 'tenant_id')
CAS_ROLE_MAP_JSON = os.getenv('CAS_ROLE_MAP_JSON', '')
CAS_SESSION_MAX_AGE_SECONDS = int(os.getenv('CAS_SESSION_MAX_AGE_SECONDS', '3600') or 3600)
LOCAL_SESSION_MAX_AGE_SECONDS = int(os.getenv('LOCAL_SESSION_MAX_AGE_SECONDS', '3600') or 3600)
CAS_HEARTBEAT_URL = os.getenv('CAS_HEARTBEAT_URL', '').strip()
CAS_HEARTBEAT_INTERVAL_SECONDS = int(os.getenv('CAS_HEARTBEAT_INTERVAL_SECONDS', '300') or 300)
CAS_HEARTBEAT_COOKIE_NAME = os.getenv('CAS_HEARTBEAT_COOKIE_NAME', '').strip()
CAS_RENEW_BEFORE_SECONDS = int(os.getenv('CAS_RENEW_BEFORE_SECONDS', '300') or 300)
CAS_RENEW_TIMEOUT_SECONDS = int(os.getenv('CAS_RENEW_TIMEOUT_SECONDS', '10') or 10)
CAS_SYNTHETIC_EMAIL_DOMAIN = os.getenv('CAS_SYNTHETIC_EMAIL_DOMAIN', '')
CAS_LOGOUT_URL = os.getenv('CAS_LOGOUT_URL', '')
CAS_SSL_VERIFY = os.getenv('CAS_SSL_VERIFY', 'true').lower() == 'true'
CAS_CA_BUNDLE = os.getenv('CAS_CA_BUNDLE', '')

# ===== To be migrated to frontend configuration =====
# Email Configuration
IMAP_SERVER = os.getenv('IMAP_SERVER')
IMAP_PORT = os.getenv('IMAP_PORT')
SMTP_SERVER = os.getenv('SMTP_SERVER')
SMTP_PORT = os.getenv('SMTP_PORT')
MAIL_USERNAME = os.getenv('MAIL_USERNAME')
MAIL_PASSWORD = os.getenv('MAIL_PASSWORD')

# EXASearch Configuration
EXA_SEARCH_API_KEY = os.getenv('EXA_SEARCH_API_KEY')

# Image Filter Configuration
IMAGE_FILTER = os.getenv('IMAGE_FILTER', 'false').lower() == 'true'

# Tenant resource hard limits. Environment variables override these defaults.
MAX_TENANT_COUNT = parse_positive_int(os.getenv('MAX_TENANT_COUNT'), 'MAX_TENANT_COUNT', 100)
MAX_USERS_PER_TENANT = parse_positive_int(os.getenv('MAX_USERS_PER_TENANT'), 'MAX_USERS_PER_TENANT', 10000)
MAX_GROUPS_PER_TENANT = parse_positive_int(os.getenv('MAX_GROUPS_PER_TENANT'), 'MAX_GROUPS_PER_TENANT', 1000)
MAX_GROUP_MEMBERS = parse_positive_int(os.getenv('MAX_GROUP_MEMBERS'), 'MAX_GROUP_MEMBERS', 1000)
MAX_SUPER_ADMIN_COUNT = parse_positive_int(os.getenv('MAX_SUPER_ADMIN_COUNT'), 'MAX_SUPER_ADMIN_COUNT', 1)
MAX_ADMINS_PER_TENANT = parse_positive_int(os.getenv('MAX_ADMINS_PER_TENANT'), 'MAX_ADMINS_PER_TENANT', 1000)
MAX_KNOWLEDGE_BASES_PER_TENANT = parse_positive_int(os.getenv('MAX_KNOWLEDGE_BASES_PER_TENANT'), 'MAX_KNOWLEDGE_BASES_PER_TENANT', 10000)
MAX_KNOWLEDGE_BASES_PER_USER = parse_positive_int(os.getenv('MAX_KNOWLEDGE_BASES_PER_USER'), 'MAX_KNOWLEDGE_BASES_PER_USER', 10)
MAX_PRIVILEGED_KNOWLEDGE_BASES_PER_USER = parse_positive_int(os.getenv('MAX_PRIVILEGED_KNOWLEDGE_BASES_PER_USER'), 'MAX_PRIVILEGED_KNOWLEDGE_BASES_PER_USER', 1000)
MAX_CONVERSATION_TURNS = parse_positive_int(os.getenv('MAX_CONVERSATION_TURNS'), 'MAX_CONVERSATION_TURNS', 100)
MAX_CONVERSATIONS_PER_USER = parse_positive_int(os.getenv('MAX_CONVERSATIONS_PER_USER'), 'MAX_CONVERSATIONS_PER_USER', 1000)
MAX_AGENTS_PER_TENANT = parse_positive_int(os.getenv('MAX_AGENTS_PER_TENANT'), 'MAX_AGENTS_PER_TENANT', 1000)

# Skill resource hard limits. Environment variables override these defaults.
MAX_SKILLS_PER_TENANT = parse_positive_int(os.getenv('MAX_SKILLS_PER_TENANT'), 'MAX_SKILLS_PER_TENANT', 1000)
MAX_SKILL_UPLOAD_SIZE_MB = parse_positive_int(os.getenv('MAX_SKILL_UPLOAD_SIZE_MB'), 'MAX_SKILL_UPLOAD_SIZE_MB', 10)
MAX_SKILL_UPLOAD_SIZE_BYTES = MAX_SKILL_UPLOAD_SIZE_MB * 1024 * 1024

# Evaluation-set Excel uploads.
MAX_EVALUATION_SET_FILE_SIZE_MB = parse_positive_int(os.getenv('MAX_EVALUATION_SET_FILE_SIZE_MB'), 'MAX_EVALUATION_SET_FILE_SIZE_MB', 20)
MAX_EVALUATION_SET_FILE_SIZE_BYTES = MAX_EVALUATION_SET_FILE_SIZE_MB * 1024 * 1024

# When false, block ASSET_OWNER invites, registrations, and sign-in.
ENABLE_ASSET_OWNER_ROLE = os.getenv('ENABLE_ASSET_OWNER_ROLE', 'false').lower() == 'true'

# Master switch for invitation-based registration. When false, signup and
# invitation creation are rejected and the invite-code UI is hidden; the
# internal ADMIN_INVITE tenant bootstrap stays exempt.
ENABLE_INVITATION = os.getenv('ENABLE_INVITATION', 'true').lower() in ('true', '1', 'yes', 'on')

# W11 capacity suggestion rollout flags.
CAPACITY_SUGGESTION_ENABLED = os.getenv('CAPACITY_SUGGESTION_ENABLED', 'true').lower() in ('true', '1', 'yes', 'on')
CAPACITY_VISIBILITY_ENABLED = os.getenv('CAPACITY_VISIBILITY_ENABLED', 'true').lower() in ('true', '1', 'yes', 'on')

# Deployment Version Configuration
DEPLOYMENT_VERSION = validate_deployment_version(os.getenv('DEPLOYMENT_VERSION', 'full'))
# Retired speed mode is rejected by validate_deployment_version above.
IS_SPEED_MODE = False

# AIDP Knowledge Base configuration
ENABLE_AIDP_KNOWLEDGE = os.getenv('ENABLE_AIDP_KNOWLEDGE', 'false').lower() in ('true', '1', 'yes', 'on')

# Defaults are on so a fresh deployment lands on the Agent Workbench with the
# standalone Home page hidden. Set either variable to a falsey value to opt out.
ENABLE_AGENT_WORKBENCH = os.getenv('ENABLE_AGENT_WORKBENCH', 'true').lower() in ('true', '1', 'yes', 'on')
HIDE_HOME_PAGE = os.getenv('HIDE_HOME_PAGE', 'true').lower() in ('true', '1', 'yes', 'on')
AIDP_SERVER_URL = os.getenv('AIDP_SERVER_URL', '')
AIDP_API_KEY = os.getenv('AIDP_API_KEY', '')
AIDP_TENANT_ID = os.getenv('AIDP_TENANT_ID', 'aidp')

# Minio Configuration
MINIO_ENDPOINT = os.getenv('MINIO_ENDPOINT')
MINIO_ACCESS_KEY = os.getenv('MINIO_ACCESS_KEY')
MINIO_SECRET_KEY = os.getenv('MINIO_SECRET_KEY')
MINIO_REGION = os.getenv('MINIO_REGION')
MINIO_DEFAULT_BUCKET = os.getenv('MINIO_DEFAULT_BUCKET')
MINIO_SECURE = os.getenv('MINIO_SECURE', 'true').lower() == 'true'
# Optional externally reachable authority (host:port) for presigned URLs that
# leave the container network. A presigned URL's signature covers the Host
# header, so the URL must be signed against the authority the caller will
# actually use; empty/unset falls back to MINIO_ENDPOINT (internal-only).
MINIO_EXTERNAL_ENDPOINT = os.getenv('MINIO_EXTERNAL_ENDPOINT', '')

# Postgres Configuration
POSTGRES_HOST = os.getenv('POSTGRES_HOST')
POSTGRES_USER = os.getenv('POSTGRES_USER')
NEXENT_POSTGRES_PASSWORD = os.getenv('NEXENT_POSTGRES_PASSWORD')
POSTGRES_DB = os.getenv('POSTGRES_DB')
POSTGRES_PORT = os.getenv('POSTGRES_PORT')

# Ops reuses the Nexent PostgreSQL connection and changes only the database name.
OPS_POSTGRES_DB = os.getenv('OPS_POSTGRES_DB') or f"{POSTGRES_DB or 'nexent'}_ops"

# Data Processing Service Configuration
REDIS_URL = os.getenv('REDIS_URL')
REDIS_BACKEND_URL = os.getenv('REDIS_BACKEND_URL')
NL2AGENT_RESOURCE_STATE_TTL_SECONDS = int(os.getenv('NL2AGENT_RESOURCE_STATE_TTL_SECONDS', '7200'))
REDIS_PORT = int(os.getenv('REDIS_PORT', '6379'))
RUNTIME_STATE_REDIS_URL = os.getenv('RUNTIME_STATE_REDIS_URL') or REDIS_URL
RUNTIME_STREAM_TTL_SECONDS = int(os.getenv('RUNTIME_STREAM_TTL_SECONDS', '86400'))
RUNTIME_STREAM_MAX_LEN = int(os.getenv('RUNTIME_STREAM_MAX_LEN', '10000'))
RUNTIME_STREAM_LOCAL_REPLAY_MAX_BYTES = int(os.getenv('RUNTIME_STREAM_LOCAL_REPLAY_MAX_BYTES', str(8 * 1024 * 1024)))
RUNTIME_RUN_TTL_SECONDS = int(os.getenv('RUNTIME_RUN_TTL_SECONDS', '86400'))
RUNTIME_CREATOR_LEASE_SECONDS = int(os.getenv('RUNTIME_CREATOR_LEASE_SECONDS', '30'))
RUNTIME_CANCEL_TTL_SECONDS = int(os.getenv('RUNTIME_CANCEL_TTL_SECONDS', '86400'))
RUNTIME_COMPLETED_TTL_SECONDS = int(os.getenv('RUNTIME_COMPLETED_TTL_SECONDS', '300'))
RUNTIME_CANCEL_POLL_INTERVAL_SECONDS = float(os.getenv('RUNTIME_CANCEL_POLL_INTERVAL_SECONDS', '1.0'))
RUNTIME_AGENT_ID_MAX_CONCURRENT_RUNS = int(os.getenv('RUNTIME_AGENT_ID_MAX_CONCURRENT_RUNS', '50'))
RUNTIME_AGENT_THREAD_MAX_WORKERS = int(os.getenv('RUNTIME_AGENT_THREAD_MAX_WORKERS', '200'))
RUNTIME_AGENT_THREAD_MAX_QUEUE_SIZE = int(os.getenv('RUNTIME_AGENT_THREAD_MAX_QUEUE_SIZE', '32'))
_VALIDATED_RUNTIME_AGENT_ID_MAX_CONCURRENT_RUNS = _require_positive(RUNTIME_AGENT_ID_MAX_CONCURRENT_RUNS, 'RUNTIME_AGENT_ID_MAX_CONCURRENT_RUNS must be greater than zero')
_VALIDATED_RUNTIME_AGENT_THREAD_MAX_WORKERS = _require_positive(RUNTIME_AGENT_THREAD_MAX_WORKERS, 'RUNTIME_AGENT_THREAD_MAX_WORKERS must be greater than zero')
RUNTIME_AGENT_THREAD_QUEUE_TIMEOUT_SECONDS = float(os.getenv('RUNTIME_AGENT_THREAD_QUEUE_TIMEOUT_SECONDS', '30'))
_VALIDATED_RUNTIME_AGENT_THREAD_QUEUE_TIMEOUT_SECONDS = _require_positive(RUNTIME_AGENT_THREAD_QUEUE_TIMEOUT_SECONDS, 'RUNTIME_AGENT_THREAD_QUEUE_TIMEOUT_SECONDS must be greater than zero')
RUNTIME_AGENT_THREAD_CANCEL_GRACE_SECONDS = float(os.getenv('RUNTIME_AGENT_THREAD_CANCEL_GRACE_SECONDS', '5'))
RUNTIME_MCP_TOOL_TIMEOUT_SECONDS = float(os.getenv('RUNTIME_MCP_TOOL_TIMEOUT_SECONDS', '60'))
RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS = int(os.getenv('RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS', '120'))
_VALIDATED_RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS = _require_positive(RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS, 'RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS must be greater than zero')
RUNTIME_MCP_CLOSE_TIMEOUT_SECONDS = float(os.getenv('RUNTIME_MCP_CLOSE_TIMEOUT_SECONDS', '5'))
_VALIDATED_RUNTIME_MCP_TOOL_TIMEOUT_SECONDS = _require_positive(RUNTIME_MCP_TOOL_TIMEOUT_SECONDS, 'RUNTIME_MCP_TOOL_TIMEOUT_SECONDS must be greater than zero')
_VALIDATED_RUNTIME_MCP_CLOSE_TIMEOUT_SECONDS = _require_positive(RUNTIME_MCP_CLOSE_TIMEOUT_SECONDS, 'RUNTIME_MCP_CLOSE_TIMEOUT_SECONDS must be greater than zero')
RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS = float(os.getenv('RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS', '30'))
_NEXENT_RECOVERY_MODE = _require_choice(os.getenv('NEXENT_RECOVERY_MODE', 'startup').strip().lower(), ('startup', 'fixed_replicas', 'maintenance'), 'NEXENT_RECOVERY_MODE must be startup or fixed_replicas')
NEXENT_RECOVERY_MODE = 'fixed_replicas' if _NEXENT_RECOVERY_MODE == 'maintenance' else _NEXENT_RECOVERY_MODE
NORTHBOUND_IDEMPOTENCY_TTL_SECONDS = int(os.getenv('NORTHBOUND_IDEMPOTENCY_TTL_SECONDS', '600'))
NORTHBOUND_RATE_LIMIT_ENABLED = os.getenv('NORTHBOUND_RATE_LIMIT_ENABLED', 'true').lower() == 'true'
NORTHBOUND_RATE_LIMIT_PER_MINUTE = int(os.getenv('NORTHBOUND_RATE_LIMIT_PER_MINUTE', '120'))
FLOWER_PORT = int(os.getenv('FLOWER_PORT', '5555'))
DP_REDIS_CHUNKS_WAIT_TIMEOUT_S = int(os.getenv('DP_REDIS_CHUNKS_WAIT_TIMEOUT_S', '300'))
DP_REDIS_CHUNKS_POLL_INTERVAL_MS = int(os.getenv('DP_REDIS_CHUNKS_POLL_INTERVAL_MS', '200'))
REDIS_ERROR_INFO_TTL_SECONDS = int(os.getenv('REDIS_ERROR_INFO_TTL_SECONDS', str(1 * 24 * 60 * 60)))
REDIS_ERROR_INFO_SCAN_COUNT = int(os.getenv('REDIS_ERROR_INFO_SCAN_COUNT', '500'))
FORWARD_REDIS_RETRY_DELAY_S = int(os.getenv('FORWARD_REDIS_RETRY_DELAY_S', '5'))
FORWARD_REDIS_RETRY_MAX = int(os.getenv('FORWARD_REDIS_RETRY_MAX', '12'))

# Data processing parser configuration
DP_PART_PROCESSOR_COUNT = int(os.getenv('DP_PART_PROCESSOR_COUNT', '3'))
DP_FILE_SPLIT_SIZE_MB = int(os.getenv('DP_FILE_SPLIT_SIZE_MB', '5'))
DP_PARSE_MAX_PROCESSES = int(os.getenv('DP_PARSE_MAX_PROCESSES', '3'))
DP_PARSE_MIN_PROCESSES = int(os.getenv('DP_PARSE_MIN_PROCESSES', '1'))
DP_PARSE_THREADS_PER_PROCESS = int(os.getenv('DP_PARSE_THREADS_PER_PROCESS', '2'))
DP_PARSE_MAX_TASKS_PER_CHILD = int(os.getenv('DP_PARSE_MAX_TASKS_PER_CHILD', '1000'))
DP_PRELOAD_MODELS = os.getenv('DP_PRELOAD_MODELS', 'unstructured_default').strip()
DP_PARSER_STARTUP_TIMEOUT_S = int(os.getenv('DP_PARSER_STARTUP_TIMEOUT_S', '300'))
DP_PARSER_WORKER_GENERATION = os.getenv('DP_PARSER_WORKER_GENERATION', '').strip()

# Logging Configuration
LOG_DIR = os.getenv('LOG_DIR', 'logs')
LOG_LEVEL = os.getenv('LOG_LEVEL', 'INFO').upper()

# When IS_DEBUG=true, force DEBUG level for all loggers (overrides LOG_LEVEL).
IS_DEBUG = os.getenv('IS_DEBUG', 'false').lower() == 'true'
# days
LOG_ROTATION_INTERVAL = int(os.getenv('LOG_ROTATION_INTERVAL', '1'))
# 50 MB
LOG_MAX_BYTES = int(os.getenv('LOG_MAX_BYTES', str(50 * 1024 * 1024)))
LOG_BACKUP_COUNT = int(os.getenv('LOG_BACKUP_COUNT', '30'))

# Service Control Flags
DISABLE_CELERY_FLOWER = os.getenv('DISABLE_CELERY_FLOWER', 'false').lower() == 'true'
DOCKER_ENVIRONMENT = os.getenv('DOCKER_ENVIRONMENT', 'false').lower() == 'true'
NEXENT_MCP_DOCKER_IMAGE = os.getenv('NEXENT_MCP_DOCKER_IMAGE', 'nexent/nexent-mcp:latest')
HOSTED_AGENTS_ENABLED = os.getenv("HOSTED_AGENTS_ENABLED", "false").lower() == "true"
HOSTED_AGENT_PUBLISHER_TENANTS = frozenset(
    value.strip() for value in os.getenv("HOSTED_AGENT_PUBLISHER_TENANTS", "").split(",") if value.strip()
)
HOSTED_AGENT_UPLOAD_SLOTS = parse_positive_int(os.getenv("HOSTED_AGENT_UPLOAD_SLOTS"), "HOSTED_AGENT_UPLOAD_SLOTS", 32)
HOSTED_AGENT_RETENTION_SECONDS = parse_positive_int(os.getenv("HOSTED_AGENT_RETENTION_SECONDS"), "HOSTED_AGENT_RETENTION_SECONDS", 604800)
HOSTED_AGENT_STORAGE_BUCKET = os.getenv("HOSTED_AGENT_STORAGE_BUCKET", "nexent-hosted-images")
HOSTED_AGENT_UPLOAD_BYTES = parse_positive_int(os.getenv("HOSTED_AGENT_UPLOAD_BYTES"), "HOSTED_AGENT_UPLOAD_BYTES", 1024 ** 3)
HOSTED_AGENT_EXPANDED_BYTES = parse_positive_int(os.getenv("HOSTED_AGENT_EXPANDED_BYTES"), "HOSTED_AGENT_EXPANDED_BYTES", 4 * 1024 ** 3)
HOSTED_AGENT_TENANT_BYTES = parse_positive_int(os.getenv("HOSTED_AGENT_TENANT_BYTES"), "HOSTED_AGENT_TENANT_BYTES", 8 * 1024 ** 3)
HOSTED_AGENT_ARCHITECTURE = os.getenv("HOSTED_AGENT_ARCHITECTURE", "amd64")
ENABLE_UPLOAD_IMAGE = os.getenv('ENABLE_UPLOAD_IMAGE', 'false').lower() == 'true'
NEXENT_MCP_KUBERNETES_PRELOADED_IMAGES = os.getenv('NEXENT_MCP_KUBERNETES_PRELOADED_IMAGES', '{}')
ENABLE_JIUWEN_SDK = os.getenv('NEXENT_ENABLE_JIUWEN_SDK', 'true').lower() == 'true'

# Celery Configuration
CELERY_WORKER_PREFETCH_MULTIPLIER = int(os.getenv('CELERY_WORKER_PREFETCH_MULTIPLIER', '1'))
CELERY_TASK_TIME_LIMIT = int(os.getenv('CELERY_TASK_TIME_LIMIT', '3600'))
ELASTICSEARCH_REQUEST_TIMEOUT = int(os.getenv('ELASTICSEARCH_REQUEST_TIMEOUT', '30'))

# Worker Configuration
QUEUES = os.getenv('QUEUES', 'process_q,parse_q,forward_q,forward_part_q,forward_aggregate_q')

# Will be dynamically set based on PID if not provided
WORKER_NAME = os.getenv('WORKER_NAME')

# The data-process service sets a queue-specific value for each child worker.
# Keep the historical default when the variable is not provided.
WORKER_CONCURRENCY = int(os.getenv('WORKER_CONCURRENCY', str(DP_PART_PROCESSOR_COUNT + 1)))

# ===== Memory System =====
# MMR (Maximal Marginal Relevance) configuration
MMR_LAMBDA = float(os.getenv('MMR_LAMBDA', '0.7'))
MMR_CANDIDATE_TOP_K = int(os.getenv('MMR_CANDIDATE_TOP_K', '10'))
MMR_FINAL_TOP_K = int(os.getenv('MMR_FINAL_TOP_K', '5'))
MMR_DUPLICATE_THRESHOLD = float(os.getenv('MMR_DUPLICATE_THRESHOLD', '0.92'))

# Temporal decay (only applied to internal agent short-term memory)
AGENT_SHORT_TERM_HALF_LIFE_DAYS = int(os.getenv('AGENT_SHORT_TERM_HALF_LIFE_DAYS', '14'))

# Score fusion source weights
W_AGENT_SHORT_TERM = float(os.getenv('W_AGENT_SHORT_TERM', '1.0'))
W_EXTERNAL = float(os.getenv('W_EXTERNAL', '0.8'))

# Token budget selection
# Reserve one second of the 10-second budget for event-loop scheduling and cancellation.
MEMORY_QUERY_TIMEOUT_SECONDS = min(9.0, max(0.1, float(os.getenv("MEMORY_QUERY_TIMEOUT_SECONDS", "9"))))
MEMORY_WRITE_TIMEOUT_SECONDS = min(10.0, max(0.1, float(os.getenv("MEMORY_WRITE_TIMEOUT_SECONDS", "2"))))
MEMORY_EMBEDDING_COOLDOWN_SECONDS = max(0, int(os.getenv("MEMORY_EMBEDDING_COOLDOWN_SECONDS", "300")))
MEMORY_TOKEN_BUDGET = int(os.getenv('MEMORY_TOKEN_BUDGET', '2000'))

# Dreaming promotion thresholds
LIGHT_SLEEP_WINDOW_DAYS = int(os.getenv('LIGHT_SLEEP_WINDOW_DAYS', '7'))
RECENCY_HALF_LIFE_DAYS = int(os.getenv('RECENCY_HALF_LIFE_DAYS', '14'))
MIN_PROMOTION_SCORE = float(os.getenv('MIN_PROMOTION_SCORE', '0.75'))
MIN_RECALL_COUNT = int(os.getenv('MIN_RECALL_COUNT', '3'))
MIN_UNIQUE_QUERIES = int(os.getenv('MIN_UNIQUE_QUERIES', '3'))
DREAMING_SOURCE_LIMIT = int(os.getenv('DREAMING_SOURCE_LIMIT', '10'))
DREAMING_LONG_TERM_MAX_CHARS = int(os.getenv('DREAMING_LONG_TERM_MAX_CHARS', '10000'))
DREAMING_LONG_TERM_LENGTH_TOLERANCE_PERCENT = 5
DREAMING_SUMMARIZATION_MAX_ATTEMPTS = int(os.getenv('DREAMING_SUMMARIZATION_MAX_ATTEMPTS', '2'))
DREAMING_SCHEDULER_POLL_SECONDS = float(os.getenv('DREAMING_SCHEDULER_POLL_SECONDS', '5.0'))
DREAMING_SCHEDULER_LEASE_SECONDS = float(os.getenv('DREAMING_SCHEDULER_LEASE_SECONDS', '120.0'))
DREAMING_SCHEDULER_MAX_CONCURRENCY = int(os.getenv('DREAMING_SCHEDULER_MAX_CONCURRENCY', '1'))
DREAMING_SCHEDULER_ENABLED = os.getenv('DREAMING_SCHEDULER_ENABLED', 'true').lower() in ('true', '1', 'yes')
DREAMING_MAX_AGE_DAYS = int(os.getenv('DREAMING_MAX_AGE_DAYS', '30'))
DREAMING_SUMMARIZATION_BACKOFF_BASE_SECONDS = float(os.getenv('DREAMING_SUMMARIZATION_BACKOFF_BASE_SECONDS', '1.0'))

# External provider retry / timeout
PROVIDER_RETRY_MAX_ATTEMPTS = int(os.getenv('PROVIDER_RETRY_MAX_ATTEMPTS', '3'))
PROVIDER_RETRY_BACKOFF_BASE_SECONDS = int(os.getenv('PROVIDER_RETRY_BACKOFF_BASE_SECONDS', '1'))
PROVIDER_REQUEST_TIMEOUT_SECONDS = int(os.getenv('PROVIDER_REQUEST_TIMEOUT_SECONDS', '30'))

# MCP Server
LOCAL_MCP_SERVER = os.getenv('NEXENT_MCP_SERVER')
NEXENT_MCP_INTERNAL_TOKEN = os.getenv('NEXENT_MCP_INTERNAL_TOKEN', '')
MCP_MANAGEMENT_API = os.getenv('MCP_MANAGEMENT_API', 'http://localhost:5015')

# Maximum number of configured MCP services per tenant.
MAX_MCP_SERVICES_PER_TENANT = parse_positive_int(os.getenv('MAX_MCP_SERVICES_PER_TENANT'), 'MAX_MCP_SERVICES_PER_TENANT', 1000)

# Maximum time allowed to establish a connection and complete the MCP
# initialization handshake. This does not limit tool execution time.
MCP_REQUEST_TIMEOUT_SECONDS = parse_positive_float(os.getenv('MCP_REQUEST_TIMEOUT_SECONDS'), 'MCP_REQUEST_TIMEOUT_SECONDS', 10)

# Invite code
INVITE_CODE = os.getenv('INVITE_CODE')

# Access-token lifetime in seconds.
JWT_EXPIRY_SECONDS = int(os.getenv('JWT_EXPIRY', '7200') or 7200)
_VALIDATED_JWT_EXPIRY_SECONDS = _require_positive(JWT_EXPIRY_SECONDS, 'JWT_EXPIRY must be a positive number of seconds')

# Debug JWT expiration time (seconds), not set or 0 means not effective
DEBUG_JWT_EXPIRE_SECONDS = int(os.getenv('DEBUG_JWT_EXPIRE_SECONDS', '0') or 0)



# Telemetry and Monitoring Configuration
MONITORING_PROVIDER = _require_choice((os.getenv('MONITORING_PROVIDER') or 'otlp').strip().lower(), ('local_file', 'otlp', 'phoenix', 'langfuse', 'langsmith'), 'Unsupported MONITORING_PROVIDER')
ENABLE_TELEMETRY_RAW = os.getenv('ENABLE_TELEMETRY')
_LOCAL_FILE_TELEMETRY = MONITORING_PROVIDER == 'local_file'
_LOCAL_FILE_MONITORING_RAW = os.getenv('LOCAL_FILE_MONITORING_ENABLED') or (ENABLE_TELEMETRY_RAW if _LOCAL_FILE_TELEMETRY else None)
LOCAL_FILE_MONITORING_ENABLED = (_LOCAL_FILE_MONITORING_RAW or 'true').strip().lower() == 'true'
ENABLE_TELEMETRY = LOCAL_FILE_MONITORING_ENABLED if _LOCAL_FILE_TELEMETRY else (ENABLE_TELEMETRY_RAW or 'false').lower() == 'true'
OTEL_SERVICE_NAME_RAW = os.getenv('OTEL_SERVICE_NAME')
OTEL_SERVICE_NAME = OTEL_SERVICE_NAME_RAW or 'nexent-backend'
OTEL_EXPORTER_OTLP_ENDPOINT_RAW = os.getenv('OTEL_EXPORTER_OTLP_ENDPOINT')
OTEL_EXPORTER_OTLP_ENDPOINT = OTEL_EXPORTER_OTLP_ENDPOINT_RAW or 'http://localhost:4318'
OTEL_EXPORTER_OTLP_TRACES_ENDPOINT = os.getenv('OTEL_EXPORTER_OTLP_TRACES_ENDPOINT', '')
OTEL_EXPORTER_OTLP_METRICS_ENDPOINT = os.getenv('OTEL_EXPORTER_OTLP_METRICS_ENDPOINT', '')
OTEL_EXPORTER_OTLP_PROTOCOL_RAW = os.getenv('OTEL_EXPORTER_OTLP_PROTOCOL')
OTEL_EXPORTER_OTLP_PROTOCOL = OTEL_EXPORTER_OTLP_PROTOCOL_RAW or 'http'
OTEL_EXPORTER_OTLP_HEADERS_RAW = os.getenv('OTEL_EXPORTER_OTLP_HEADERS')
OTEL_EXPORTER_OTLP_HEADERS = OTEL_EXPORTER_OTLP_HEADERS_RAW or ''
OTEL_EXPORTER_OTLP_AUTHORIZATION = os.getenv('OTEL_EXPORTER_OTLP_AUTHORIZATION', '')
OTEL_EXPORTER_OTLP_X_API_KEY = os.getenv('OTEL_EXPORTER_OTLP_X_API_KEY', '')
OTEL_EXPORTER_OTLP_LANGFUSE_INGESTION_VERSION = os.getenv('OTEL_EXPORTER_OTLP_LANGFUSE_INGESTION_VERSION', '')
LANGSMITH_API_KEY = os.getenv('LANGSMITH_API_KEY', '')
LANGSMITH_PROJECT = os.getenv('LANGSMITH_PROJECT', '')
OTEL_EXPORTER_OTLP_METRICS_ENABLED_RAW = os.getenv('OTEL_EXPORTER_OTLP_METRICS_ENABLED')
OTEL_EXPORTER_OTLP_METRICS_ENABLED = ((OTEL_EXPORTER_OTLP_METRICS_ENABLED_RAW or 'true').lower() == 'true' and MONITORING_PROVIDER != 'local_file')
MONITORING_INSTRUMENT_REQUESTS_RAW = os.getenv('MONITORING_INSTRUMENT_REQUESTS')
MONITORING_INSTRUMENT_REQUESTS = (MONITORING_INSTRUMENT_REQUESTS_RAW or 'false').lower() == 'true'
MONITORING_FASTAPI_INCLUDED_URLS = os.getenv('MONITORING_FASTAPI_INCLUDED_URLS', '')
MONITORING_FASTAPI_EXCLUDED_URLS = os.getenv('MONITORING_FASTAPI_EXCLUDED_URLS', '')
MONITORING_FASTAPI_EXCLUDE_SPANS = os.getenv('MONITORING_FASTAPI_EXCLUDE_SPANS', 'receive,send')

# Explicit empty values disable the respective export filter.
MONITORING_EXCLUDED_ELASTICSEARCH_OPERATIONS = os.getenv('MONITORING_EXCLUDED_ELASTICSEARCH_OPERATIONS', 'search,indices.stats,indices.get_settings,indices.get_alias,bulk,indices.exists,indices.delete')
MONITORING_EXCLUDED_SPAN_NAMES = os.getenv('MONITORING_EXCLUDED_SPAN_NAMES', 'knowledge.process.submit,knowledge.upload.batch')
MONITORING_PROJECT_NAME = os.getenv('MONITORING_PROJECT_NAME', '')
ENABLE_MODEL_MONITORING = os.getenv('ENABLE_MODEL_MONITORING', 'true').lower() == 'true'
MODEL_MONITORING_BATCH_SIZE = int(os.getenv('MODEL_MONITORING_BATCH_SIZE', '100'))
MODEL_MONITORING_FLUSH_INTERVAL_SECONDS = int(os.getenv('MODEL_MONITORING_FLUSH_INTERVAL_SECONDS', '30'))
MONITORING_DASHBOARD_URL = os.getenv('MONITORING_DASHBOARD_URL', '')
MONITORING_DASHBOARD_ALLOWED_ROLES = os.getenv('MONITORING_DASHBOARD_ALLOWED_ROLES', 'SU')
MONITORING_TRACE_CONTENT_MODE = os.getenv('MONITORING_TRACE_CONTENT_MODE', 'summary')
MONITORING_TRACE_MAX_CHARS = os.getenv('MONITORING_TRACE_MAX_CHARS', '4000')
MONITORING_TRACE_MAX_ITEMS = os.getenv('MONITORING_TRACE_MAX_ITEMS', '20')
_TRAJECTORY_READ_DEFAULT = 'true' if _LOCAL_FILE_TELEMETRY or LOCAL_FILE_MONITORING_ENABLED else 'false'
TRAJECTORY_READ_ENABLED = os.getenv('TRAJECTORY_READ_ENABLED', _TRAJECTORY_READ_DEFAULT).lower() == 'true'
TRAJECTORY_QUERY_MAX_BYTES = parse_positive_int(os.getenv('TRAJECTORY_QUERY_MAX_BYTES'), 'TRAJECTORY_QUERY_MAX_BYTES', 268435456)
TRAJECTORY_QUERY_MAX_CANDIDATES = parse_positive_int(os.getenv('TRAJECTORY_QUERY_MAX_CANDIDATES'), 'TRAJECTORY_QUERY_MAX_CANDIDATES', 10000)
TRAJECTORY_SUMMARY_MAX_BYTES = parse_positive_int(os.getenv('TRAJECTORY_SUMMARY_MAX_BYTES'), 'TRAJECTORY_SUMMARY_MAX_BYTES', 1024**3)
# ZIP exchange budgets shared by temporary and saved trajectory imports.
TRAJECTORY_EXCHANGE_MAX_ZIP_BYTES = parse_positive_int(os.getenv('TRAJECTORY_EXCHANGE_MAX_ZIP_BYTES'), 'TRAJECTORY_EXCHANGE_MAX_ZIP_BYTES', 33554432)
TRAJECTORY_EXCHANGE_MAX_BYTES = parse_positive_int(os.getenv('TRAJECTORY_EXCHANGE_MAX_BYTES'), 'TRAJECTORY_EXCHANGE_MAX_BYTES', 134217728)
TRAJECTORY_EXCHANGE_MAX_META_BYTES = parse_positive_int(os.getenv('TRAJECTORY_EXCHANGE_MAX_META_BYTES'), 'TRAJECTORY_EXCHANGE_MAX_META_BYTES', 8388608)
TRAJECTORY_EXCHANGE_MAX_RESPONSE_BYTES = parse_positive_int(os.getenv('TRAJECTORY_EXCHANGE_MAX_RESPONSE_BYTES'), 'TRAJECTORY_EXCHANGE_MAX_RESPONSE_BYTES', 134217728)
TRAJECTORY_EXCHANGE_MAX_FILES = parse_positive_int(os.getenv('TRAJECTORY_EXCHANGE_MAX_FILES'), 'TRAJECTORY_EXCHANGE_MAX_FILES', 10000)
TRAJECTORY_EXCHANGE_SECONDS = parse_positive_int(os.getenv('TRAJECTORY_EXCHANGE_SECONDS'), 'TRAJECTORY_EXCHANGE_SECONDS', 30)
TRAJECTORY_ROOT_DIR = os.getenv('TRAJECTORY_ROOT_DIR') or '/mnt/nexent-data/trajectory'
TRAJECTORY_STORAGE_MODE = _require_choice(os.getenv('TRAJECTORY_STORAGE_MODE', 'single_node').strip().lower(), ('single_node', 'shared_directory'), 'TRAJECTORY_STORAGE_MODE must be single_node or shared_directory')
TRAJECTORY_RETENTION_DAYS = parse_positive_int(os.getenv('TRAJECTORY_RETENTION_DAYS'), 'TRAJECTORY_RETENTION_DAYS', 30)
TRAJECTORY_FLUSH_INTERVAL_MS = parse_positive_int(os.getenv('TRAJECTORY_FLUSH_INTERVAL_MS'), 'TRAJECTORY_FLUSH_INTERVAL_MS', 200)
TRAJECTORY_FLUSH_BYTES = parse_positive_int(os.getenv('TRAJECTORY_FLUSH_BYTES'), 'TRAJECTORY_FLUSH_BYTES', 262144)
TRAJECTORY_QUEUE_MAX_BYTES = parse_positive_int(os.getenv('TRAJECTORY_QUEUE_MAX_BYTES'), 'TRAJECTORY_QUEUE_MAX_BYTES', 268435456)
TRAJECTORY_RUN_QUEUE_MAX_BYTES = parse_positive_int(os.getenv('TRAJECTORY_RUN_QUEUE_MAX_BYTES'), 'TRAJECTORY_RUN_QUEUE_MAX_BYTES', 16777216)
TRAJECTORY_CLEANUP_ENABLED = os.getenv('TRAJECTORY_CLEANUP_ENABLED', 'true').lower() == 'true'
TRAJECTORY_CLEANUP_INTERVAL_SECONDS = parse_positive_int(os.getenv('TRAJECTORY_CLEANUP_INTERVAL_SECONDS'), 'TRAJECTORY_CLEANUP_INTERVAL_SECONDS', 3600)
TELEMETRY_SAMPLE_RATE_RAW = os.getenv('TELEMETRY_SAMPLE_RATE')
TELEMETRY_SAMPLE_RATE = float(TELEMETRY_SAMPLE_RATE_RAW or '1.0')

# Parse OTLP headers into dict format
OTLP_HEADERS = _build_otlp_headers(OTEL_EXPORTER_OTLP_HEADERS, OTEL_EXPORTER_OTLP_AUTHORIZATION, OTEL_EXPORTER_OTLP_X_API_KEY, LANGSMITH_API_KEY, LANGSMITH_PROJECT, OTEL_EXPORTER_OTLP_LANGFUSE_INGESTION_VERSION)

# Model Engine Configuration
MODEL_ENGINE_ENABLED = os.getenv('MODEL_ENGINE_ENABLED')

# Container Platform Configuration
IS_DEPLOYED_BY_KUBERNETES = os.getenv('IS_DEPLOYED_BY_KUBERNETES', 'false').lower() == 'true'
KUBERNETES_NAMESPACE = os.getenv('KUBERNETES_NAMESPACE', 'nexent')

# Agent Cards use the request entry point unless an external URL is configured.
_northbound_external_url = os.getenv('NORTHBOUND_EXTERNAL_URL')
CONFIGURED_NORTHBOUND_EXTERNAL_URL = (_northbound_external_url or '').strip().rstrip('/')
# File links retain their existing local default and support an explicitly empty base.
NORTHBOUND_EXTERNAL_URL = 'http://localhost:5013/api' if _northbound_external_url is None else _northbound_external_url.rstrip('/')
APP_VERSION = _resolve_app_version(version_file=os.getenv("APP_VERSION_FILE"))

# =============================================================================
# Agent Sandbox Configuration
# =============================================================================
NEXENT_TOOL_FASTPATH_ENABLED = os.getenv('NEXENT_TOOL_FASTPATH_ENABLED', 'true').strip().lower() == 'true'
NEXENT_TOOL_FASTPATH_ALLOWED_TOOLS = tuple(dict.fromkeys(item.strip() for item in os.getenv('NEXENT_TOOL_FASTPATH_ALLOWED_TOOLS', 'KnowledgeBaseSearchTool,ReadSkillMdTool,ReadSkillConfigTool,AidpSearchTool').split(',') if item.strip()))
NEXENT_SANDBOX_DEFAULT_LEVEL = os.getenv('NEXENT_SANDBOX_DEFAULT_LEVEL', 'local').lower()
# Default sandbox level: local / docker / kubernetes / wasm.
#    Default 'local' preserves backward-compatibility for existing deployments.
NEXENT_SANDBOX_DEFAULT_SCOPE = os.getenv('NEXENT_SANDBOX_DEFAULT_SCOPE', 'system').lower()
# Default sandbox container lifecycle scope: session / system.
#    session  = one container per agent_run, destroyed on run end (strictest isolation).
#    system   = persistent warm pool shared by all runs (lowest cold-start latency).
NEXENT_SANDBOX_DOCKER_IMAGE = os.getenv('NEXENT_SANDBOX_DOCKER_IMAGE', 'nexent/nexent-sandbox:latest')
# Docker image used when level is 'docker'.
NEXENT_SANDBOX_WORKSPACE_VOLUME = os.getenv('NEXENT_SANDBOX_WORKSPACE_VOLUME', 'nexent-agent-workspace')
# Docker named volume shared by the runtime and the system-scoped sandbox.
NEXENT_SANDBOX_MEMORY_LIMIT_MB = int(os.getenv('NEXENT_SANDBOX_MEMORY_LIMIT_MB', '2048'))
NEXENT_SANDBOX_CPU_QUOTA = float(os.getenv('NEXENT_SANDBOX_CPU_QUOTA', '1.0'))
NEXENT_SANDBOX_TIMEOUT_S = int(os.getenv('NEXENT_SANDBOX_TIMEOUT_S', '30'))
_NEXENT_SANDBOX_HOST_TOOL_TIMEOUT_RAW = os.getenv('NEXENT_SANDBOX_HOST_TOOL_TIMEOUT_S', '').strip()
NEXENT_SANDBOX_HOST_TOOL_TIMEOUT_S = float(_NEXENT_SANDBOX_HOST_TOOL_TIMEOUT_RAW) if _NEXENT_SANDBOX_HOST_TOOL_TIMEOUT_RAW and float(_NEXENT_SANDBOX_HOST_TOOL_TIMEOUT_RAW) > 0 else None
# Optional Runtime host-tool bridge timeout. Empty or non-positive disables it.
NEXENT_SANDBOX_NETWORK_DISABLED = os.getenv('NEXENT_SANDBOX_NETWORK', 'disabled').lower() == 'disabled'
NEXENT_SANDBOX_SHELL_POLICY = os.getenv('NEXENT_SANDBOX_SHELL_POLICY', 'disabled').lower()
# Shell execution policy: disabled / restricted / boxed.
#    'disabled' is recommended — blocks subprocess/os shell calls at AST-parse time.
NEXENT_SANDBOX_OUTPUT_BUCKET = os.getenv('NEXENT_SANDBOX_OUTPUT_BUCKET', 'nexent-artifacts')
# MinIO bucket for sandbox output file sync.
NEXENT_SANDBOX_AUTO_SYNC_OUTPUTS = os.getenv('NEXENT_SANDBOX_AUTO_SYNC_OUTPUTS', 'true').lower() == 'true'

# LLM Model Configuration
LLM_INCLUDE_LOGPROBS = os.getenv('LLM_INCLUDE_LOGPROBS', 'false').lower() == 'true'
# When True, adds logprobs=true to every chat.completions.create request body,
# enabling the provider to return log probability information in the response.

# Model Catalog - 预置模型目录配置文件路径
MODEL_CATALOG_JSON_PATH = os.getenv('MODEL_CATALOG_JSON_PATH', str(_CONFIG_DIRECTORY / 'model_catalog.json'))
# Nexent 预置模型目录 (JSON) 文件路径。可通过环境变量覆盖。
MODELS_DEV_CATALOG_JSON_PATH = os.getenv('MODELS_DEV_CATALOG_JSON_PATH', str(_CONFIG_DIRECTORY / 'models_dev_catalog.json'))
# models.dev capability catalog downloaded during the backend image build.

# External Memory Provider Configuration
MEMORY_PROVIDER_PLUGINS_DIR = os.getenv('MEMORY_PROVIDER_PLUGINS_DIR', '')

# Bundled LiteLLM catalog used for model capacity suggestions.
NEXENT_LITELLM_JSON = os.environ.get('NEXENT_LITELLM_JSON', '/opt/nexent/litellm_models.json')

# Exact, operator-verified endpoint/model reasoning transport overrides.
MODEL_RESPONSE_DIAGNOSTIC_CHUNKS = os.getenv('NEXENT_MODEL_DIAGNOSTIC_CHUNKS', os.getenv('NEXENT_PROTOCOL_DIAGNOSTIC_CONTENT', '0')) == '1'
# Read OAuth settings centrally, including provider-specific credential names.
GET_OAUTH_SETTING = os.getenv

# Operator-owned hosted worker inventory and secret used to authenticate individual Agent instances.
HOSTED_WORKERS_FILE = os.getenv("HOSTED_WORKERS_FILE", "")
HOSTED_INSTANCE_SIGNING_KEY = os.getenv("HOSTED_INSTANCE_SIGNING_KEY", "")
