#!/bin/sh
# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
set -eu

njs -p /etc/nexent-web -c 'import config from "configure.js"; config.render(process.env);'

if [ "${NEXENT_HTTPS_MODE:-disabled}" != disabled ]; then
    openssl x509 -in /etc/nginx/ssl/server.pem -noout -checkend 0
fi

mkdir -p /mnt/nexent-data/logs/web
crond -f -c /run/nexent-web/cron -L /dev/stderr &
