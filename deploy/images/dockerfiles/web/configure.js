// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import fs from 'fs';

function timeout(value) {
    if (!/^\+?[0-9]+$/.test(String(value).trim()) || !Number.isSafeInteger(Number(value)) || Number(value) <= 0) {
        throw Error('Proxy timeout must be a positive integer');
    }
    return Number(value) + 'ms';
}

function renderLogrotate(env, runtime) {
    const logDir = '/mnt/nexent-data/logs/web';
    const interval = env.LOG_ROTATION_INTERVAL || '1';
    const maxBytes = env.LOG_MAX_BYTES || '52428800';
    const backupCount = env.LOG_BACKUP_COUNT || '30';
    const decimal = /^(0|[1-9][0-9]*)$/;
    if (!decimal.test(interval) || !Number.isSafeInteger(Number(interval)) || interval === '0') {
        throw Error('LOG_ROTATION_INTERVAL must be a positive integer');
    }
    if (!decimal.test(maxBytes) || !Number.isSafeInteger(Number(maxBytes)) ||
        !decimal.test(backupCount) || Number(backupCount) > 2147483647) {
        throw Error('Invalid LOG_MAX_BYTES or LOG_BACKUP_COUNT');
    }
    // With size rotation disabled, only a forced rotation can reach this threshold.
    const size = maxBytes === '0' ? '9223372036854775807' : maxBytes;
    const keep = backupCount === '0' ? '-1' : backupCount;
    fs.writeFileSync(runtime + '/logrotate.conf', `"${logDir}/nexent_web.log" {
    size ${size}
    rotate ${keep}
    missingok
    notifempty
    nocreate
    su root root
    postrotate
        kill -USR1 "$(cat /run/nginx.pid)"
    endscript
}
`);
    const cronDir = runtime + '/cron';
    fs.mkdirSync(cronDir, {recursive: true});
    // Wait for the entrypoint to exec Nginx before touching the active log.
    fs.writeFileSync(cronDir + '/root', '* * * * * [ "$(cat /proc/1/comm)" = nginx ] && ' +
        'nexent-web-logrotate ' + interval + ' ' + logDir + ' 2>/proc/1/fd/2\n');
}

function render(env, paths) {
    paths = paths || {};
    const config = paths.config || '/etc/nexent-web';
    const runtime = paths.runtime || '/run/nexent-web';
    const site = paths.site || '/srv/nexent/site';
    const configuredPath = (env.NEXT_PUBLIC_BASE_PATH || '').trim();
    const prefix = configuredPath === '/' ? '' : configuredPath;
    if (prefix && !/^(\/[a-zA-Z0-9_~-]+)+$/.test(prefix)) throw Error('Invalid NEXT_PUBLIC_BASE_PATH');
    const entry = fs.readFileSync(site + '/index.html', 'utf8');
    const baseTag = '<base data-nexent-base href="./"';
    if (!entry.includes(baseTag)) throw Error('The Web entry page is missing its relative base tag');

    const mode = env.NEXENT_HTTPS_MODE || 'disabled';
    if (!['disabled', 'self-signed', 'custom'].includes(mode)) throw Error('Invalid NEXENT_HTTPS_MODE');
    const tls = mode !== 'disabled';
    const proxyTimeout = env.PROXY_TIMEOUT_MS || 600000;
    const values = {
        PREFIX: prefix,
        PROXY_TIMEOUT: timeout(proxyTimeout),
        NORTHBOUND_TIMEOUT: timeout(env.SSE_PROXY_TIMEOUT_MS || proxyTimeout),
        LISTEN_SSL: tls ? ' ssl' : '',
        TLS_CONFIG: tls ? 'ssl_certificate /etc/nginx/ssl/server.pem;\n' +
            '    ssl_certificate_key /etc/nginx/ssl/server.key;\n    ssl_protocols TLSv1.2 TLSv1.3;' : '',
    };
    const template = fs.readFileSync(config + '/site.conf.template', 'utf8');
    const siteConfig = template.replace(/@@([A-Z_]+)@@/g, (marker, name) => {
        if (values[name] === undefined) throw Error('Unknown Nginx template marker ' + marker);
        return values[name];
    });
    const publicConfig = {shareBaseUrl: env.SHARE_BASE_URL || env.NEXT_PUBLIC_SHARE_BASE_URL || ''};
    const external = (env.NORTHBOUND_EXTERNAL_URL || '').trim().replace(/\/+$/, '');
    if (external) publicConfig.northboundBaseUrl = external;
    fs.mkdirSync(runtime, {recursive: true});
    renderLogrotate(env, runtime);
    fs.writeFileSync(runtime + '/index.html', entry.replace(baseTag, '<base data-nexent-base href="' + prefix + '/"'));
    fs.writeFileSync(runtime + '/frontend-config.tmp', JSON.stringify(publicConfig));
    fs.renameSync(runtime + '/frontend-config.tmp', runtime + '/frontend-config.json');
    fs.writeFileSync(runtime + '/site.conf', siteConfig);
}

export default {render};
