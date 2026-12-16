FROM python:3.11-slim
ARG MIRROR
ARG APT_MIRROR
ARG TARGETARCH
WORKDIR /opt
RUN --mount=type=cache,id=nexent-gateway-apt-cache-${TARGETARCH},target=/var/cache/apt,sharing=locked \
    --mount=type=cache,id=nexent-gateway-apt-lists-${TARGETARCH},target=/var/lib/apt/lists,sharing=locked \
    rm -f /etc/apt/apt.conf.d/docker-clean && \
    debian_sources=/etc/apt/sources.list.d/debian.sources && \
    sed -i 's|^URIs: http://|URIs: https://|' "$debian_sources" && \
    if [ "$APT_MIRROR" = "tsinghua" ]; then \
        sed -i \
            -e 's|^URIs: https://deb\.debian\.org/debian-security|URIs: https://security.debian.org/debian-security|' \
            -e 's|^URIs: https://deb\.debian\.org/debian|URIs: https://mirrors.tuna.tsinghua.edu.cn/debian|' \
            "$debian_sources"; \
    fi && \
    apt-get update --error-on=any && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        bind9-dnsutils curl iproute2 jq less netcat-openbsd postgresql-client procps

COPY backend/gateway/requirements.txt /tmp/gateway-requirements.txt
RUN if [ -n "$MIRROR" ]; then \
      pip install --no-cache-dir --index-url "$MIRROR" -r /tmp/gateway-requirements.txt; \
    else \
      pip install --no-cache-dir -r /tmp/gateway-requirements.txt; \
    fi
COPY backend/gateway /opt/backend/gateway
COPY backend/permission/__init__.py /opt/backend/permission/
COPY backend/permission/identity/__init__.py backend/permission/identity/protocol.py backend/permission/identity/policy.py backend/permission/identity/token_codec.py /opt/backend/permission/identity/
COPY infrastructure/__init__.py /opt/infrastructure/__init__.py
COPY infrastructure/rdb/__init__.py infrastructure/rdb/identity.py /opt/infrastructure/rdb/
COPY backend/__init__.py /opt/backend/__init__.py
COPY web/__init__.py web/rotating_file_handler.py /opt/web/
ENV PYTHONPATH=/opt:/opt/backend
EXPOSE 5013
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD python -m gateway.healthcheck
