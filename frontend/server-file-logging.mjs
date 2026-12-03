// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  appendFileSync,
  mkdirSync,
  readdirSync,
  renameSync,
  statSync,
  unlinkSync,
} from "node:fs";
import path from "node:path";

const logFileName = "nexent_web.log";
const backupPrefix = `${logFileName}.`;

function integerSetting(value, fallback) {
  const text = value?.trim();
  if (!text || !/^[+-]?\d+$/.test(text)) return fallback;
  const valueAsNumber = Number(text);
  return Number.isSafeInteger(valueAsNumber) ? valueAsNumber : fallback;
}

function nextMidnight(timestamp, interval) {
  const date = new Date(timestamp);
  date.setDate(date.getDate() + interval);
  return date.setHours(0, 0, 0, 0);
}

export function installServerFileLogging(
  logDirectory,
  { stdout, stderr, env = process.env } = process
) {
  if (!logDirectory) return;

  const interval = Math.max(1, integerSetting(env.LOG_ROTATION_INTERVAL, 1));
  const maxFileBytes = integerSetting(env.LOG_MAX_BYTES, 50 * 1024 * 1024);
  const backupCount = integerSetting(env.LOG_BACKUP_COUNT, 30);
  const logPath = path.join(logDirectory, logFileName);
  const writeDiagnostic = stderr.write.bind(stderr);
  let bytesInFile;
  let rolloverAt;
  let hasFileError = false;

  function rotate(now) {
    const backups = [];
    for (const entry of readdirSync(logDirectory, { withFileTypes: true })) {
      if (!entry.isFile() || !entry.name.startsWith(backupPrefix)) continue;
      const suffix = entry.name.slice(backupPrefix.length);
      if (!/^[1-9]\d*$/.test(suffix)) continue;
      const index = Number(suffix);
      if (Number.isSafeInteger(index)) backups.push(index);
    }
    for (const index of backups.sort((left, right) => right - left)) {
      const backupPath = `${logPath}.${index}`;
      if (backupCount > 0 && index >= backupCount) unlinkSync(backupPath);
      else renameSync(backupPath, `${logPath}.${index + 1}`);
    }
    renameSync(logPath, `${logPath}.1`);
    bytesInFile = 0;
    rolloverAt = nextMidnight(now, interval);
  }

  function writeFileCopy(chunk, encoding) {
    try {
      const data =
        typeof chunk === "string"
          ? Buffer.from(
              chunk,
              typeof encoding === "string" ? encoding : undefined
            )
          : Buffer.from(chunk.buffer, chunk.byteOffset, chunk.byteLength);
      if (data.length === 0) return;

      const now = Date.now();
      if (bytesInFile === undefined) {
        mkdirSync(logDirectory, { recursive: true });
        const file = statSync(logPath, { throwIfNoEntry: false });
        bytesInFile = file?.size ?? 0;
        const modifiedAt = file?.mtimeMs ?? now;
        const startedAt = bytesInFile
          ? Math.min(file?.birthtimeMs || modifiedAt, modifiedAt, now)
          : now;
        rolloverAt = nextMidnight(startedAt, interval);
      }
      if (now >= rolloverAt) rotate(now);

      const chunkLimit = maxFileBytes > 0 ? maxFileBytes : data.length;
      for (let offset = 0; offset < data.length; offset += chunkLimit) {
        const piece = data.subarray(offset, offset + chunkLimit);
        if (maxFileBytes > 0 && bytesInFile + piece.length > maxFileBytes) {
          rotate(now);
        }
        appendFileSync(logPath, piece);
        bytesInFile += piece.length;
      }
      hasFileError = false;
    } catch (error) {
      bytesInFile = undefined;
      if (!hasFileError) {
        hasFileError = true;
        writeDiagnostic(`Could not write Web log file: ${error.message}\n`);
      }
    }
  }

  for (const stream of [stdout, stderr]) {
    const write = stream.write;
    stream.write = function (chunk, ...args) {
      const result = write.call(this, chunk, ...args);
      writeFileCopy(chunk, args[0]);
      return result;
    };
  }
}
