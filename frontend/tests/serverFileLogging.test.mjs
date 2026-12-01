// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import assert from "node:assert/strict";
import { Console } from "node:console";
import {
  mkdtempSync,
  readdirSync,
  readFileSync,
  rmSync,
  statSync,
  truncateSync,
  utimesSync,
  writeFileSync,
} from "node:fs";
import os from "node:os";
import path from "node:path";
import { Writable } from "node:stream";
import test from "node:test";
import { installServerFileLogging } from "../server-file-logging.mjs";

const defaultMaxBytes = 50 * 1024 * 1024;

function makeLogDirectory(t) {
  const directory = mkdtempSync(path.join(os.tmpdir(), "nexent-web-logs-"));
  t.after(() => rmSync(directory, { recursive: true, force: true }));
  return directory;
}

function collectOutput(highWaterMark) {
  let output = "";
  const stream = new Writable({
    highWaterMark,
    write(chunk, _encoding, callback) {
      output += chunk.toString();
      if (highWaterMark === undefined) callback();
      else queueMicrotask(callback);
    },
  });
  return { stream, read: () => output };
}

function startLogger(logDirectory, { highWaterMark, env = {} } = {}) {
  const stdout = collectOutput(highWaterMark);
  const stderr = collectOutput();
  const streams = { stdout: stdout.stream, stderr: stderr.stream };
  const console = new Console(streams);
  installServerFileLogging(logDirectory, { ...streams, env });
  return { console, stdout, stderr };
}

function mockLocalTime(t, timezone, date) {
  const previousTimezone = process.env.TZ;
  process.env.TZ = timezone;
  t.after(() => {
    if (previousTimezone === undefined) delete process.env.TZ;
    else process.env.TZ = previousTimezone;
  });
  t.mock.timers.enable({ apis: ["Date"], now: new Date(...date) });
}

test("mirrors server output and appends across server starts", async (t) => {
  const directory = path.join(makeLogDirectory(t), "web");
  const logPath = path.join(directory, "nexent_web.log");
  const { console, stdout, stderr } = startLogger(directory, {
    highWaterMark: 1,
  });
  console.log("ready");
  console.error("proxy failed");
  await new Promise((resolve) => {
    assert.equal(stdout.stream.write(Buffer.from("buffer\n"), resolve), false);
  });
  assert.equal(stdout.read(), "ready\nbuffer\n");
  assert.equal(stderr.read(), "proxy failed\n");

  startLogger(directory).console.log("restarted");
  assert.equal(
    readFileSync(logPath, "utf8"),
    "ready\nproxy failed\nbuffer\nrestarted\n"
  );
});

test("uses the default size threshold and retains up to 30 backups", (t) => {
  const directory = makeLogDirectory(t);
  const logPath = path.join(directory, "nexent_web.log");
  writeFileSync(logPath, "previous run\n");
  truncateSync(logPath, defaultMaxBytes - 1);
  writeFileSync(`${logPath}.1`, "first backup\n");
  writeFileSync(`${logPath}.29`, "last backup to keep\n");
  writeFileSync(`${logPath}.30`, "older backup to prune\n");

  const { stdout, console } = startLogger(directory);
  stdout.stream.write("A");
  assert.equal(statSync(logPath).size, defaultMaxBytes);
  console.log("rotated");

  assert.deepEqual(readdirSync(directory).sort(), [
    "nexent_web.log",
    "nexent_web.log.1",
    "nexent_web.log.2",
    "nexent_web.log.30",
  ]);
  assert.equal(readFileSync(logPath, "utf8"), "rotated\n");
  assert.equal(statSync(`${logPath}.1`).size, defaultMaxBytes);
  assert.equal(readFileSync(`${logPath}.2`, "utf8"), "first backup\n");
  assert.equal(readFileSync(`${logPath}.30`, "utf8"), "last backup to keep\n");
});

test("bounds oversized writes with configured file size and backup count", (t) => {
  const directory = makeLogDirectory(t);
  const logPath = path.join(directory, "nexent_web.log");
  writeFileSync(`${logPath}.2`, "old backup outside configured retention\n");
  writeFileSync(path.join(directory, "unrelated.log.3"), "another log\n");
  const { stdout } = startLogger(directory, {
    env: { LOG_MAX_BYTES: "8", LOG_BACKUP_COUNT: "1" },
  });
  stdout.stream.write("0123456789abcdefg");

  assert.deepEqual(readdirSync(directory).sort(), [
    "nexent_web.log",
    "nexent_web.log.1",
    "unrelated.log.3",
  ]);
  assert.equal(readFileSync(`${logPath}.1`, "utf8"), "89abcdef");
  assert.equal(readFileSync(logPath, "utf8"), "g");
  assert.equal(stdout.read(), "0123456789abcdefg");
});

test("rolls at local midnight even when daylight saving shortens the day", (t) => {
  mockLocalTime(t, "America/New_York", [2026, 2, 8, 0, 30]);
  const directory = makeLogDirectory(t);
  const logPath = path.join(directory, "nexent_web.log");
  const { console } = startLogger(directory);
  console.log("started");

  t.mock.timers.setTime(new Date(2026, 2, 8, 23, 59).getTime());
  console.log("before midnight");
  assert.deepEqual(readdirSync(directory), ["nexent_web.log"]);

  t.mock.timers.setTime(new Date(2026, 2, 9, 0, 0).getTime());
  console.log("after midnight");
  assert.equal(
    readFileSync(`${logPath}.1`, "utf8"),
    "started\nbefore midnight\n"
  );
  assert.equal(readFileSync(logPath, "utf8"), "after midnight\n");
});

test("uses the configured day interval for a file left by a previous run", (t) => {
  mockLocalTime(t, "Asia/Shanghai", [2026, 0, 2, 23, 59]);
  const directory = makeLogDirectory(t);
  const logPath = path.join(directory, "nexent_web.log");
  writeFileSync(logPath, "previous run\n");
  const previousStart = new Date(2026, 0, 1, 23, 30);
  utimesSync(logPath, previousStart, previousStart);

  const { console } = startLogger(directory, {
    env: { LOG_ROTATION_INTERVAL: "2" },
  });
  console.log("restarted");
  assert.deepEqual(readdirSync(directory), ["nexent_web.log"]);

  t.mock.timers.setTime(new Date(2026, 0, 3, 0, 0).getTime());
  console.log("after interval");
  assert.equal(
    readFileSync(`${logPath}.1`, "utf8"),
    "previous run\nrestarted\n"
  );
  assert.equal(readFileSync(logPath, "utf8"), "after interval\n");
});

test("zero disables size rotation and keeps all time-based backups", (t) => {
  mockLocalTime(t, "UTC", [2026, 0, 1, 12, 0]);
  const directory = makeLogDirectory(t);
  const logPath = path.join(directory, "nexent_web.log");
  const { console } = startLogger(directory, {
    env: { LOG_MAX_BYTES: "0", LOG_BACKUP_COUNT: "0" },
  });
  console.log("today");
  truncateSync(logPath, defaultMaxBytes);
  writeFileSync(`${logPath}.1`, "first backup\n");
  writeFileSync(`${logPath}.2`, "older backup\n");

  // A restarted writer still appends if the effective size threshold is disabled.
  const restarted = startLogger(directory, {
    env: { LOG_MAX_BYTES: "0", LOG_BACKUP_COUNT: "0" },
  }).console;
  restarted.log("same day");
  assert.equal(statSync(logPath).size, defaultMaxBytes + "same day\n".length);

  t.mock.timers.setTime(new Date(2026, 0, 2, 0, 0).getTime());
  restarted.log("tomorrow");
  assert.equal(readFileSync(logPath, "utf8"), "tomorrow\n");
  assert.equal(readFileSync(`${logPath}.3`, "utf8"), "older backup\n");
});

test("retains console output when file logging is disabled or unavailable", (t) => {
  const disabled = startLogger("");
  disabled.console.log("ready");
  disabled.console.error("proxy failed");
  assert.equal(disabled.stdout.read(), "ready\n");
  assert.equal(disabled.stderr.read(), "proxy failed\n");

  const unavailable = path.join(makeLogDirectory(t), "file");
  writeFileSync(unavailable, "already a file");
  const failed = startLogger(unavailable);
  failed.console.log("ready");
  failed.console.error("proxy failed");
  assert.equal(failed.stdout.read(), "ready\n");
  assert.match(failed.stderr.read(), /proxy failed\n/);
  assert.equal(
    failed.stderr.read().match(/Could not write Web log file/g)?.length,
    1
  );
});
