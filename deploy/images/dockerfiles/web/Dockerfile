# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
FROM node:22-alpine AS builder
WORKDIR /opt/frontend
COPY frontend/package.json frontend/package-lock.json ./
ARG MIRROR
ARG TARGETARCH
RUN --mount=type=cache,id=nexent-web-npm-${TARGETARCH},target=/root/.npm,sharing=locked \
    if [ -n "$MIRROR" ]; then npm config set registry "$MIRROR"; fi && \
    npm ci --legacy-peer-deps --prefer-offline
COPY frontend .
COPY VERSION /opt/VERSION
ARG MAX_KNOWLEDGE_FILE_SIZE_MB=100
ENV NEXT_PUBLIC_KNOWLEDGE_BASE_MAX_FILE_SIZE_MB=${MAX_KNOWLEDGE_FILE_SIZE_MB}
RUN npm run build && \
    mv dist/.nginx /web-metadata && mv dist /site

FROM nginx:stable-alpine AS runtime-files
ARG APK_MIRROR
ARG TARGETARCH
ENV TZ=Asia/Shanghai
RUN --mount=type=cache,id=nexent-web-apk-${TARGETARCH},target=/var/cache/apk,sharing=locked \
    if [ "$APK_MIRROR" = tsinghua ]; then sed -i 's|dl-cdn.alpinelinux.org|mirrors.tuna.tsinghua.edu.cn|g' /etc/apk/repositories; fi && \
    apk add --cache-dir /var/cache/apk --cache-packages --update-cache bash curl jq tzdata openssl logrotate vim && \
    mkdir -p /etc/nexent-web/routes.d && \
    ln -sf /run/nexent-web/site.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /site /opt/web
COPY --from=builder /web-metadata /etc/nexent-web/build
COPY deploy/images/dockerfiles/web/site.conf.template /etc/nexent-web/
COPY deploy/images/dockerfiles/web/configure.sh /docker-entrypoint.d/40-nexent-web.sh
COPY deploy/images/dockerfiles/web/rotate-logs.sh /usr/local/bin/nexent-web-logrotate
COPY deploy/images/dockerfiles/web/refresh-upstreams.sh /usr/local/bin/nexent-web-refresh-upstreams
COPY VERSION /etc/nexent-web/version
# Reuse the complete Nginx filesystem without inheriting the image's EXPOSE 80.
FROM scratch
LABEL com.nexent.web.runtime="nginx"
COPY --from=runtime-files / /
ENV PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
ENV TZ=Asia/Shanghai
EXPOSE 3000
STOPSIGNAL SIGQUIT
ENTRYPOINT ["/docker-entrypoint.sh"]
CMD ["nginx", "-g", "daemon off; error_log /mnt/nexent-data/logs/web/nexent_web_error.log crit;"]
