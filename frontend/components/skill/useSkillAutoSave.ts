// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useEffect, useMemo, useState } from "react";

interface SaveTask {
  conflict: boolean;
  submit: () => Promise<boolean | undefined>;
  clearBackup: () => Promise<boolean>;
  backup: () => Promise<boolean>;
}

type SaveStatus =
  | "conflict"
  | "idle"
  | "pending"
  | "saving"
  | "failed"
  | "saved";

// A newer snapshot replaces pending work. Only one update may reach the
// server at a time, even when Ctrl+S and closing race a background request.
function createQueue(notify: (state: SaveStatus) => void) {
  let latest: SaveTask | undefined;
  let running: Promise<boolean> | undefined;
  let submitting: SaveTask | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let active = true;
  let changed = false;
  let paused = false;

  const flush = async (approved?: SaveTask): Promise<boolean> => {
    clearTimeout(timer);
    if (!active || paused) return false;
    if (running) {
      if (submitting === latest) return running;
      const waiting = latest;
      await running;
      if (!active || paused || latest !== waiting) return false;
      return flush();
    }
    if (!latest) return true;
    const task = latest;
    // Approval applies only to this snapshot, never to subsequent edits.
    if (task.conflict && approved !== task) return false;
    submitting = task;
    notify("saving");
    const run = async () => {
      const saved = await task.submit();
      if (saved) changed = true;
      if (!active || latest !== task || paused) return false;
      if (saved) await task.clearBackup();
      else await task.backup();
      if (!active || latest !== task || paused) return false;
      if (saved) latest = undefined;
      notify(saved ? "saved" : task.conflict ? "conflict" : "failed");
      return Boolean(saved);
    };
    running = run().finally(() => {
      running = undefined;
      submitting = undefined;
    });
    return running;
  };
  return {
    flush: () => flush(),
    hasConflict: () => Boolean(latest?.conflict),
    async overwrite(confirm: () => Promise<boolean>) {
      const task = latest;
      if (!task?.conflict || !(await confirm()) || latest !== task)
        return false;
      return flush(task);
    },
    hasWork: () => Boolean(latest || running),
    changed: () => changed,
    saving: () => Boolean(running),
    schedule(task: SaveTask | undefined) {
      clearTimeout(timer);
      paused = false;
      latest = task;
      if (!task) {
        notify(changed ? "saved" : "idle");
        return;
      }
      if (task.conflict) {
        notify("conflict");
        return;
      }
      notify("pending");
      timer = setTimeout(() => void flush(), 1000);
    },
    pause() {
      clearTimeout(timer);
      paused = true;
    },
    mount() {
      active = true;
    },
    stop() {
      clearTimeout(timer);
      active = false;
    },
  };
}

export function useSkillAutoSave(skillId: number | null) {
  const [status, setStatus] = useState<SaveStatus>("idle");
  const [time, setTime] = useState("");
  const [revision, setRevision] = useState(0);
  const [previousId, setPreviousId] = useState(skillId);
  if (previousId !== skillId) {
    setPreviousId(skillId);
    setStatus("idle");
    setTime("");
  }
  const queue = useMemo(
    () =>
      createQueue((state) => {
        if (skillId === null) return;
        setStatus(state);
        if (state === "saved") setTime(new Date().toLocaleTimeString());
        if (state === "saved" || state === "idle") setRevision((v) => v + 1);
      }),
    [skillId]
  );
  useEffect(() => {
    queue.mount();
    return () => queue.stop();
  }, [queue]);
  return { queue, status, time, revision };
}
