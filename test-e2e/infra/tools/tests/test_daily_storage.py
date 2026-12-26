# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import daily_storage as storage


class StorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.batch = self.home / "runs/repository-daily/deployment-2026-10-01"
        self.case = self.batch / "profiles/local/cases/PW-01"
        self.case.mkdir(parents=True)
        (self.batch / "checkpoints").mkdir()
        (self.batch / "checkpoints/results.jsonl").write_text("{}")
        self.now = int(time.time())
        self.old = self.now - 30 * 86400 - 1
        for name in ("status.json", "summary.json"):
            (self.batch / name).write_text(json.dumps({
                "status": "FAILED", "finished_at": "2024-01-01T00:00:00+00:00",
                "stages": {"D4": "RUNNING"}}))
        self.trace = self.put(self.case / "trace.zip")

    def put(self, path, stamp=None):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"test")
        os.utime(path, (self.old if stamp is None else stamp,) * 2)
        return path

    def run_gc(self):
        return storage.clean(self.home, apply=True, now=self.now)

    def test_retention_dry_run_boundary_and_diagnostics(self):
        log = self.put(self.batch / "cases/PW-01/step-1.log")
        kept = [self.put(self.case / "new.png", self.old + 1), self.put(self.case / "block-diagnostic.json"),
                self.put(self.case / "runtime/preparation-failure.json"), self.put(self.batch / "report.md"),
                self.put(self.batch / "logs/deploy.log"), self.put(self.case / "runtime/cleanup-results.jsonl")]
        self.assertEqual(storage.clean(self.home, now=self.now)["files"], 2)
        self.assertTrue(self.trace.exists())
        self.assertEqual(self.run_gc()["files"], 2)
        self.assertTrue(all(p.exists() for p in kept))
        self.assertFalse(log.exists() or self.trace.exists())
        self.assertTrue((self.case / storage.MARKER).is_file())
        self.assertNotIn("files", self.run_gc())

    def test_incomplete_or_current_run_and_manual_hold(self):
        path = self.batch / "status.json"
        old = path.read_text()
        for data in ["{}", "{", old.replace("FAILED", "RUNNING"), old.replace("2024", "2099")]:
            path.write_text(data)
            self.run_gc()
            self.assertTrue(self.trace.exists())
        path.write_text(old)
        (self.batch / ".keep").touch()
        self.run_gc()
        self.assertTrue(self.trace.exists())
        (self.batch / ".keep").unlink()
        (self.batch / "checkpoints/results.jsonl").unlink()
        self.run_gc()
        self.assertTrue(self.trace.exists())

    @unittest.skipIf(os.name == "nt", "POSIX symlinks")
    def test_symlink_escape(self):
        outside = self.put(self.home / "other/trace.zip")
        (self.case / "other").symlink_to(outside.parent)
        (self.case / "shortcut.zip").symlink_to(outside)
        self.assertEqual(self.run_gc()["files"], 1)
        self.assertTrue(outside.exists())

    def test_sample(self):
        self.assertEqual(storage.sample(self.home)["active"], ["D4"])
        for name, day in [("20261212-old", 12), ("2026-12-24-new", 24)]:
            folder = self.home / "runs/daily-launch" / name
            folder.mkdir(parents=True)
            (folder / "status.json").write_text(json.dumps({
                "started_at": f"2026-12-{day}T00:00:00Z", "status": "STARTING"}))
        state = storage.sample(self.home)
        self.assertEqual(state["launch"], "2026-12-24-new")
        self.assertNotIn("batch", state)
