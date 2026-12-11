ARG BASE_IMAGE=nexent/hosted-dsh:local
FROM ${BASE_IMAGE}
ARG RELEASE_MARKER
USER root
RUN case "$RELEASE_MARKER" in HOSTED_D4_V1|HOSTED_D4_V2) echo "$RELEASE_MARKER" > /opt/agent/seed/release.txt ;; *) exit 1 ;; esac
COPY model.mjs /opt/fixture/model.mjs
ENV NARB_DISABLE_NATIVE_CACHE=1 \
    NEXENT_HOSTED_MODEL=deepseek-v4-pro \
    DEEPSEEK_BASE_URL=http://127.0.0.1:19001 \
    DEEPSEEK_API_KEY=sk-00000000000000000000000000000000
USER 65532:65532
ENTRYPOINT ["node", "--import", "/opt/fixture/model.mjs", "/opt/agent/server.mjs"]
