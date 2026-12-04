# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
FROM node:22-alpine AS builder
ARG MIRROR
ARG MAX_KNOWLEDGE_FILE_SIZE_MB=100
ENV NEXT_PUBLIC_KNOWLEDGE_BASE_MAX_FILE_SIZE_MB=${MAX_KNOWLEDGE_FILE_SIZE_MB}
WORKDIR /opt/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN if [ -n "$MIRROR" ]; then npm config set registry "$MIRROR"; fi && \
    npm ci --legacy-peer-deps
COPY frontend .
COPY backend/gateway/exposure/registry.json /tmp/gateway-exposure.json
RUN npm run build && \
    node scripts/nginx-access-paths.mjs /tmp/gateway-exposure.json > dist/.nginx/access-paths.map && \
    mv dist/.nginx /web-metadata && mv dist /site

FROM nginx:stable-alpine AS runtime-files
ARG APK_MIRROR
ENV TZ=Asia/Shanghai
RUN if [ "$APK_MIRROR" = tsinghua ]; then sed -i 's|dl-cdn.alpinelinux.org|mirrors.tuna.tsinghua.edu.cn|g' /etc/apk/repositories; fi && \
    apk add --no-cache bash curl jq tzdata openssl logrotate vim && \
    ln -sf /run/nexent-web/site.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /site /opt/web
COPY --from=builder /web-metadata /etc/nexent-web/build
COPY deploy/images/dockerfiles/web/site.conf.template /etc/nexent-web/
COPY deploy/images/dockerfiles/web/configure.sh /docker-entrypoint.d/40-nexent-web.sh
COPY deploy/images/dockerfiles/web/rotate-logs.sh /usr/local/bin/nexent-web-logrotate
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
