#!/bin/sh
# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
set -eu

interval=$1
log_dir=$2
suffix=${3:-}
state="$log_dir/.logrotate$suffix.status"
set --

if [ -s "$state" ]; then
    last_date=$(awk -v log_path="\"$log_dir/nexent_web$suffix.log\"" '
        $1 == log_path {
            split($2, stamp, "-")
            print stamp[1] "-" stamp[2] "-" stamp[3]
            exit
        }
    ' "$state")
    if [ -n "$last_date" ]; then
        # Use local calendar dates and compare their UTC day numbers across DST.
        today=$(TZ=UTC date -D %Y-%m-%d -d "$(date +%Y-%m-%d)" +%s)
        previous=$(TZ=UTC date -D %Y-%m-%d -d "$last_date" +%s)
        if [ "$(((today - previous) / 86400))" -ge "$interval" ]; then
            set -- --force
        fi
    fi
fi

exec logrotate "$@" --state "$state" "/run/nexent-web/logrotate$suffix.conf"
