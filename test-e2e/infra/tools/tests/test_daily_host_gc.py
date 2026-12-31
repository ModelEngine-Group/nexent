# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import daily_host_gc as gc


class MaintenanceTests(unittest.TestCase):
    def test_only_closed_rotated_logs(self):
        now = 100 * gc.DAY
        names = [f"protocol-raft.log.2026-12-{n:02d}.0" for n in (3, 4, 5)]
        lines = [f"{now-age*gc.DAY} 10 {name}" for age, name in zip([10, 3, 2], names)]
        lines.extend(["1 30 protocol-raft.log", "1 30 ../a.log.2026-12-03.0", "1 30 access.txt"])
        self.assertEqual(set(gc.expired_logs(lines, now, 15)), set(names[:2]))
        self.assertEqual(list(gc.expired_logs(lines, now)), names[:1])

    def test_dangling_alone_is_not_permission(self):
        project = 'nexent-tfp-5cd667872b_anchor_r8'
        role = 'langfuse-clickhouse-data'
        data = {"Name": project + '_' + role, "Driver": "local", "CreatedAt": "2023-01-01T00:00:00Z",
                "Labels": {"com.docker.compose.project": project, "com.docker.compose.volume": role}}
        self.assertTrue(gc.disposable(data, time.time()))
        for change in [{"Driver": "nfs"}, {"Name": "nexent-ut-runners_runner-1-home"},
                       {"CreatedAt": "2099-01-01T00:00:00Z"}, {"Labels": {}},
                       {"Options": {"device": "/data"}}]:
            self.assertFalse(gc.disposable({**data, **change}, time.time()))

    def test_no_pruning_live_compose_project(self):
        with patch.object(gc, "docker", side_effect=["nexent-tfp-x",
                          '[{"Labels":{"com.docker.compose.project":"active"}}]', "running"]) as run, \
                patch.object(gc, "disposable", return_value=True):
            self.assertEqual(gc.prune_volumes(True), 0)
            self.assertEqual(run.call_count, 3)

    def test_images_protect_two_versions_and_all_references(self):
        images = [{"Id": i, "RepoTags": [f"nexent-e2e-experiment:{i}"],
                   "Created": f"2022-01-0{i}T00:00:00Z",
                   "Config": {"Labels": {gc.TEMP_LABEL: "true"}}} for i in range(1, 7)]
        images[0]["Config"] = {}
        images[1]["RepoTags"] = ["ut-runner:latest"]
        images.extend({**images[2], "Id": tag, "RepoTags": [f"postgres:{tag}"]}
                      for tag in ("15", "15-alpine", "14"))
        self.assertEqual(list(gc.image_candidates(images, {3}, time.time())), [4])
