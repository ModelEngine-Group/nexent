#!/usr/bin/env bash
# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
# Install under the Daily service user, without changing its checkout or schedule.
set -eu
umask 077
cd "$(dirname "$0")"
home="$HOME/nexent-test-suite"
test -f "$home/state/daily.lock"
test -d "$home/runs/repository-daily"
units="$HOME/.config/systemd/user"
tools="$home/runtime/daily-storage"
mkdir -p "$tools" "$units/nexent-daily-scheduled.service.d"
install -m 600 daily_storage.py daily_host_gc.py "$tools/"
sample="/usr/bin/python3 -B %h/nexent-test-suite/runtime/daily-storage/daily_storage.py --home %h/nexent-test-suite --sample"
cat > "$units/nexent-daily-scheduled.service.d/storage.conf" <<EOF
[Service]
ExecStartPre=-$sample
ExecStopPost=-$sample
EOF
cat > "$units/nexent-storage-sample.service" <<EOF
[Service]
Type=oneshot
ExecStart=$sample
EOF
cat > "$units/nexent-storage-sample.timer" <<EOF
[Timer]
OnCalendar=*:0/5
AccuracySec=10s
[Install]
WantedBy=timers.target
EOF
cat > "$units/nexent-storage-clean.service" <<EOF
[Service]
Type=oneshot
Nice=15
IOSchedulingClass=idle
TimeoutStartSec=30min
ExecStart=/usr/bin/python3 -B %h/nexent-test-suite/runtime/daily-storage/daily_storage.py --home %h/nexent-test-suite --apply
ExecStart=/usr/bin/python3 -B %h/nexent-test-suite/runtime/daily-storage/daily_host_gc.py --home %h/nexent-test-suite --apply
EOF
cat > "$units/nexent-storage-clean.timer" <<EOF
[Timer]
OnCalendar=*-*-* 18:00:00 Asia/Shanghai
[Install]
WantedBy=timers.target
EOF
systemctl --user daemon-reload
systemctl --user enable --now nexent-storage-sample.timer nexent-storage-clean.timer
