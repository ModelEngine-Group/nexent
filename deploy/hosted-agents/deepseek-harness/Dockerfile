FROM node:24.22.3-bookworm-slim

LABEL io.nexent.hosted.contract="v1"
ENV NODE_ENV=production \
    DSH_HOME=/dsh-home \
    PATH=/opt/agent/node_modules/.bin:$PATH
WORKDIR /opt/agent
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund && npm cache clean --force
COPY *.mjs ./
COPY seed/ ./seed/
RUN groupadd --gid 65532 hosted && useradd --uid 65532 --gid hosted --home-dir /dsh-home --no-create-home hosted \
    && mkdir -p /dsh-home /workspace && chown hosted:hosted /dsh-home /workspace
USER 65532:65532
ENV NARB_DISABLE_NATIVE_CACHE=1
EXPOSE 8080
ENTRYPOINT ["node", "/opt/agent/server.mjs"]
