# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
ARG MODEL_DEPENDENCY_VARIANT=cpu
FROM python:3.11-slim AS base
ARG MIRROR
ARG APT_MIRROR
ARG TARGETARCH
LABEL authors="nexent"
ENV TZ=Asia/Shanghai

# Set correct permissions as root
USER root
RUN umask 0022

# Configure apt sources based on build argument
RUN --mount=type=cache,id=nexent-main-apt-cache-${TARGETARCH},target=/var/cache/apt,sharing=locked \
    --mount=type=cache,id=nexent-main-apt-lists-${TARGETARCH},target=/var/lib/apt/lists,sharing=locked \
    rm -f /etc/apt/apt.conf.d/docker-clean && \
    mkdir -p /var/cache/apt/archives /var/lib/apt/lists/partial && \
    debian_sources=/etc/apt/sources.list.d/debian.sources && \
    sed -i 's|^URIs: http://|URIs: https://|' "$debian_sources" && \
    if [ "$APT_MIRROR" = "tsinghua" ]; then \
        sed -i \
            -e 's|^URIs: https://deb\.debian\.org/debian-security|URIs: https://security.debian.org/debian-security|' \
            -e 's|^URIs: https://deb\.debian\.org/debian|URIs: https://mirrors.tuna.tsinghua.edu.cn/debian|' \
            "$debian_sources"; \
    fi && \
    printf '%s\n' 'Acquire::Retries "5";' > /etc/apt/apt.conf.d/80-nexent-retries && \
    apt-get update --error-on=any && \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        curl tzdata postgresql-client \
        bind9-dnsutils btop file iproute2 jq less lsof nano netcat-openbsd \
        procps psmisc redis-tools strace sysstat tcpdump vim wget

# build.sh supplies these sources when producing model layers. Empty defaults
# let BuildKit resolve unused source names when it uses cached model images.
FROM scratch AS source-nltk_data
FROM scratch AS source-table-transformer-structure-recognition
FROM scratch AS source-yolox
FROM scratch AS source-clip-vit-base-patch32

# Prepare model layers independently of service code and Python dependencies.
FROM python:3.11-slim AS nltk-asset-prep
RUN --mount=type=bind,from=source-nltk_data,target=/tmp/nltk_data,readonly \
    mkdir -p /opt/models && \
    cp -a /tmp/nltk_data /opt/models/nltk_data && \
    chown -R root:root /opt/models/nltk_data && \
    chmod -R u+rwX,go+rX,go-w /opt/models/nltk_data

FROM python:3.11-slim AS management-asset-prep
RUN --mount=type=bind,from=source-table-transformer-structure-recognition,target=/tmp/table-transformer-structure-recognition,readonly \
    --mount=type=bind,from=source-yolox,target=/tmp/yolox,readonly \
    mkdir -p /opt/models && \
    cp -a /tmp/table-transformer-structure-recognition /tmp/yolox /opt/models/ && \
    python -c "import json; from pathlib import Path; p = Path('/opt/models/table-transformer-structure-recognition/config.json'); c = json.loads(p.read_text()); assert c['model_type'] == 'table-transformer'; c['use_pretrained_backbone'] = False; p.write_text(json.dumps(c, indent=2) + '\n')" && \
    if [ -s /opt/models/table-transformer-structure-recognition/model.safetensors ]; then \
        rm -f /opt/models/table-transformer-structure-recognition/pytorch_model.bin; \
    fi

FROM scratch AS nltk-assets
COPY --link --from=nltk-asset-prep /opt/models/nltk_data/ /opt/models/nltk_data/

FROM scratch AS management-model-assets
COPY --link --from=management-asset-prep /opt/models/ /opt/models/

FROM scratch AS runtime-model-assets
COPY --link --from=source-clip-vit-base-patch32 / /opt/models/clip-vit-base-patch32/


FROM base AS litellm-models
ARG MODELS_DEV_CATALOG_URL=https://models.dev/catalog.json

# Bundle reasoning capabilities independently of application code changes.
RUN curl -fsSL --proto '=https' -o /models_dev_catalog.json "$MODELS_DEV_CATALOG_URL"

# Bundle the LiteLLM catalog for offline capacity lookup.
RUN curl -fsSL --proto '=https' -o /litellm_models.json \
    https://cdn.jsdelivr.net/gh/BerriAI/litellm@main/model_prices_and_context_window.json \
    || echo '{}' > /litellm_models.json

FROM base AS tiktoken-cache
ARG TIKTOKEN_HF_ENDPOINT=https://huggingface.co
ENV TIKTOKEN_CACHE_DIR=/opt/tiktoken-cache
RUN --mount=type=bind,source=deploy/images/cache_tiktoken.py,target=/tmp/cache_tiktoken.py,readonly \
    python /tmp/cache_tiktoken.py "$TIKTOKEN_HF_ENDPOINT"

FROM base AS builder
ARG MIRROR
ARG TARGETARCH

COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /uvx /usr/local/bin/
WORKDIR /opt/backend

# Resolve the SDK extras from package metadata without copying SDK source.
COPY backend/pyproject.toml /opt/backend/pyproject.toml
COPY sdk/pyproject.toml /opt/sdk/pyproject.toml

FROM builder AS management-deps
ARG MODEL_DEPENDENCY_VARIANT
RUN --mount=type=cache,id=nexent-main-uv-${TARGETARCH},target=/root/.cache/uv,sharing=locked \
    case "$MODEL_DEPENDENCY_VARIANT" in \
        cpu) dependency_index=pytorch-cpu ;; \
        gpu) dependency_index=pytorch-nvidia ;; \
        *) echo "Unsupported MODEL_DEPENDENCY_VARIANT: $MODEL_DEPENDENCY_VARIANT" >&2; exit 1 ;; \
    esac && \
    uv sync --no-default-groups --no-install-project --no-install-package nexent --link-mode copy \
        --group management --extra management-cleanse --index "$dependency_index" \
        $(test -n "$MIRROR" && echo "--default-index $MIRROR")

FROM builder AS runtime-deps
ARG MODEL_DEPENDENCY_VARIANT
RUN --mount=type=cache,id=nexent-main-uv-${TARGETARCH},target=/root/.cache/uv,sharing=locked \
    case "$MODEL_DEPENDENCY_VARIANT" in \
        cpu) dependency_index=pytorch-cpu ;; \
        gpu) dependency_index=pytorch-nvidia ;; \
        *) echo "Unsupported MODEL_DEPENDENCY_VARIANT: $MODEL_DEPENDENCY_VARIANT" >&2; exit 1 ;; \
    esac && \
    uv sync --no-default-groups --no-install-project --no-install-package nexent --link-mode copy \
        --extra runtime-knowledge --extra runtime-images --index "$dependency_index" \
        $(test -n "$MIRROR" && echo "--default-index $MIRROR")

FROM base AS sdk-source
COPY sdk /opt/sdk

FROM sdk-source AS runtime-sdk-source
# Management uses the SDK document parser. Runtime only needs chunking.
RUN rm -rf /opt/sdk/nexent/data_process

FROM base AS backend-common

ENV VIRTUAL_ENV=/opt/backend/.venv
ENV PATH="$VIRTUAL_ENV/bin:$PATH"
ENV TIKTOKEN_CACHE_DIR=/opt/tiktoken-cache
ENV PYTHONPATH=/opt:/opt/backend

# Create SSH key directory for Terminal tool
RUN mkdir -p /opt/ssh-keys

WORKDIR /opt

FROM backend-common AS management-base
ARG TARGETARCH
# Structural parsing and Office preview execute only in Management.
RUN --mount=type=cache,id=nexent-main-apt-cache-${TARGETARCH},target=/var/cache/apt,sharing=locked \
    --mount=type=cache,id=nexent-main-apt-lists-${TARGETARCH},target=/var/lib/apt/lists,sharing=locked \
    apt-get update --error-on=any && \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        fontconfig fonts-noto-cjk unzip \
        libreoffice-writer libreoffice-calc libreoffice-impress \
        pandoc poppler-utils tesseract-ocr libmagic1 libgl1 libglib2.0-0 && \
    fc-cache -f

FROM scratch AS backend-common-files
COPY --from=tiktoken-cache /opt/tiktoken-cache /opt/tiktoken-cache
COPY --from=litellm-models /litellm_models.json /opt/nexent/litellm_models.json
COPY infrastructure /opt/infrastructure
COPY web /opt/web
COPY backend/agentos /opt/backend/agentos
COPY backend/tools/automation /opt/backend/tools/automation
COPY backend/tools/local /opt/backend/tools/local
COPY backend/tools/skill /opt/backend/tools/skill
COPY backend/tools/snapshot /opt/backend/tools/snapshot
COPY backend/tools/knowledge /opt/backend/tools/knowledge
COPY backend/tools/nl2agent /opt/backend/tools/nl2agent
COPY backend/tools/__init__.py /opt/backend/tools/
COPY VERSION /opt/nexent/VERSION
COPY --chmod=0755 deploy/common/run-sql-migrations.sh deploy/common/start-backend.sh /opt/nexent/scripts/
COPY deploy/common/bootstrap/__init__.py \
     deploy/common/bootstrap/environment_values.py \
     deploy/common/bootstrap/import_env_system_config.py \
     /opt/deploy/common/bootstrap/

FROM management-base AS management

COPY --link --from=management-deps /opt/backend/.venv /opt/backend/.venv
RUN --mount=type=bind,from=builder,source=/usr/local/bin/uv,target=/tmp/uv \
    --mount=type=bind,from=sdk-source,source=/opt/sdk,target=/opt/sdk,rw \
    --mount=type=cache,id=nexent-main-uv-${TARGETARCH},target=/root/.cache/uv,sharing=locked \
    /tmp/uv pip install --no-deps --link-mode copy /opt/sdk $(test -n "$MIRROR" && echo "--default-index $MIRROR") && \
    test -s /opt/backend/.venv/lib/python*/site-packages/nexent/core/nlp/baidu_stopwords.txt && \
    python -c "from nexent.core.model_service.profiles.resolver import load_profile_catalog; load_profile_catalog()"
COPY --link --from=sdk-source /opt/sdk /opt/sdk
COPY --link --from=backend-common-files /opt/ /opt/
COPY --link --from=nltk-assets /opt/models/nltk_data/ /opt/models/nltk_data/
COPY --link --from=management-model-assets /opt/models/ /opt/models/
ENV NLTK_DATA=/opt/models/nltk_data \
    TABLE_TRANSFORMER_MODEL_PATH=/opt/models/table-transformer-structure-recognition \
    UNSTRUCTURED_DEFAULT_MODEL_INITIALIZE_PARAMS_JSON_PATH=/opt/models/yolox/config.json \
    MANAGEMENT_FILE_CLEANSE_ENABLED=true
COPY frontend/public/modelengine-logo.png frontend/public/modelengine-logo2.png /opt/frontend/public/
COPY frontend/public/locales/zh/custom.json /opt/frontend/public/locales/zh/
COPY frontend/public/locales/en/custom.json /opt/frontend/public/locales/en/

ENV NEXENT_SQL_STARTUP_MODE=migrate
COPY deploy/sql/tools/*.py /opt/deploy/sql/tools/
COPY deploy/sql/tools/supabase_to_postgres /opt/deploy/sql/tools/supabase_to_postgres
COPY deploy/sql/init.sql /opt/nexent/sql/init.sql
COPY deploy/sql/migrations /opt/nexent/sql/migrations
COPY deploy/sql/migrations/v2.9.0_merged_migrations.sql /opt/deploy/sql/migrations/v2.9.0_merged_migrations.sql
COPY deploy/sql/migrations/v2.9.2_001_skill_tool_binding.sql /opt/deploy/sql/migrations/
COPY deploy/sql/migrations/v2.9.2_003_sandbox_network_allowlist.sql /opt/deploy/sql/migrations/

COPY backend/__init__.py /opt/backend/
COPY deploy/common/bootstrap /opt/deploy/common/bootstrap
COPY backend/management /opt/backend/management
COPY --from=litellm-models /models_dev_catalog.json /opt/backend/management/services/model/configs/models_dev_catalog.json
COPY backend/contracts /opt/backend/contracts
COPY backend/ext_components /opt/backend/ext_components
COPY backend/plugins/memory /opt/backend/plugins/memory
COPY backend/tools/langchain /opt/backend/tools/langchain
COPY backend/tools/mcp /opt/backend/tools/mcp
COPY backend/mcp /opt/backend/mcp
COPY backend/permission /opt/backend/permission

# Runtime target excludes Management business code.
FROM backend-common AS runtime
ARG TARGETARCH

RUN --mount=type=cache,id=nexent-main-apt-cache-${TARGETARCH},target=/var/cache/apt,sharing=locked \
    --mount=type=cache,id=nexent-main-apt-lists-${TARGETARCH},target=/var/lib/apt/lists,sharing=locked \
    apt-get update --error-on=any && \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends squid util-linux

COPY --link --from=runtime-deps /opt/backend/.venv /opt/backend/.venv
RUN --mount=type=bind,from=builder,source=/usr/local/bin/uv,target=/tmp/uv \
    --mount=type=bind,from=runtime-sdk-source,source=/opt/sdk,target=/opt/sdk,rw \
    --mount=type=cache,id=nexent-main-uv-${TARGETARCH},target=/root/.cache/uv,sharing=locked \
    /tmp/uv pip install --no-deps --link-mode copy /opt/sdk $(test -n "$MIRROR" && echo "--default-index $MIRROR") && \
    test -s /opt/backend/.venv/lib/python*/site-packages/nexent/core/nlp/baidu_stopwords.txt && \
    python -c "from nexent.core.model_service.profiles.resolver import load_profile_catalog; load_profile_catalog()"
COPY --link --from=runtime-sdk-source /opt/sdk /opt/sdk
COPY --link --from=backend-common-files /opt/ /opt/
COPY --link --from=nltk-assets /opt/models/nltk_data/ /opt/models/nltk_data/
COPY --link --from=runtime-model-assets /opt/models/clip-vit-base-patch32/ /opt/models/clip-vit-base-patch32/
ENV NLTK_DATA=/opt/models/nltk_data \
    CLIP_MODEL_PATH=/opt/models/clip-vit-base-patch32

ENV NEXENT_SQL_STARTUP_MODE=off

COPY backend/__init__.py /opt/backend/
COPY backend/runtime /opt/backend/runtime
COPY deploy/sql/tools/runtime/backfill_knowledge_vector_media_kind.py /opt/deploy/sql/tools/runtime/backfill_knowledge_vector_media_kind.py
# Runtime consumes catalog data without importing Management source.
COPY backend/management/services/model/configs/model_catalog.json /opt/nexent/model_catalog.json
COPY --from=litellm-models /models_dev_catalog.json /opt/nexent/models_dev_catalog.json
ENV MODEL_CATALOG_JSON_PATH=/opt/nexent/model_catalog.json \
    MODELS_DEV_CATALOG_JSON_PATH=/opt/nexent/models_dev_catalog.json
COPY backend/plugins/memory /opt/backend/plugins/memory
COPY backend/tools/langchain /opt/backend/tools/langchain
COPY backend/tools/mcp/nl2agent/plan_tools.py backend/tools/mcp/nl2agent/plan_policy.py /opt/backend/tools/mcp/nl2agent/
COPY backend/contracts /opt/backend/contracts
COPY backend/permission/__init__.py /opt/backend/permission/
COPY backend/permission/authorization /opt/backend/permission/authorization
COPY backend/ext_components/__init__.py /opt/backend/ext_components/
COPY backend/ext_components/aidp/__init__.py /opt/backend/ext_components/aidp/
COPY backend/ext_components/aidp/consts /opt/backend/ext_components/aidp/consts
COPY backend/ext_components/aidp/database /opt/backend/ext_components/aidp/database
COPY backend/ext_components/aidp/services/__init__.py \
    backend/ext_components/aidp/services/aidp_access_service.py \
    backend/ext_components/aidp/services/aidp_client.py \
    backend/ext_components/aidp/services/aidp_permission_service.py \
    backend/ext_components/aidp/services/aidp_service.py /opt/backend/ext_components/aidp/services/
COPY backend/permission/identity /opt/backend/permission/identity
