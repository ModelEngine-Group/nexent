// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useEffect, useMemo, useState } from "react";
import { App, Button, Modal } from "antd";
import { safeUUID } from "@/lib/utils";
import { useTranslation } from "react-i18next";
import { skillLocalDraft, type SkillDraftRecord } from "@/lib/skillLocalDraft";

export interface DraftActions {
  flush: () => Promise<boolean>;
  clear: () => Promise<boolean>;
}

function createDraftController<T>(
  key: string | null,
  events: {
    committed: (time: string | null) => void;
    failed: () => void;
    pending: () => void;
    resumed: (time: string) => void;
  }
) {
  let draftId: string = safeUUID();
  let timer: ReturnType<typeof setTimeout> | undefined;
  let latest: { name: string; data: T } | undefined;
  let generation = 0;
  let inFlight: Promise<boolean> | undefined;
  let mounted = false;
  let written = false;

  const flush = (): Promise<boolean> => {
    clearTimeout(timer);
    timer = undefined;
    if (!latest) return inFlight ?? Promise.resolve(false);
    if (inFlight) return inFlight;
    const current = latest;
    const request = generation;
    const savedAt = new Date().toISOString();
    const write = async () => {
      try {
        if (!key) throw new Error("Missing draft scope");
        await skillLocalDraft.put(key, { ...current, savedAt, draftId });
        written = true;
        if (mounted && request === generation) {
          events.committed(savedAt);
        }
        return true;
      } catch {
        if (mounted && request === generation) {
          events.failed();
        }
        return false;
      } finally {
        if (request === generation) inFlight = undefined;
      }
    };
    inFlight = write();
    return inFlight;
  };
  const queue = (name: string, data: T) => {
    generation++;
    inFlight = undefined;
    latest = { name, data };
    clearTimeout(timer);
    events.pending();
    timer = setTimeout(flush, 1000);
  };
  const clear = async () => {
    const request = ++generation;
    clearTimeout(timer);
    timer = undefined;
    inFlight = undefined;
    try {
      if (key) await skillLocalDraft.remove(key);
      written = false;
      if (request === generation) latest = undefined;
      if (mounted && request === generation) {
        events.committed(null);
      }
      return true;
    } catch {
      if (mounted && request === generation) events.failed();
      return !written;
    }
  };
  return {
    flush,
    clear,
    queue,
    found() {
      written = true;
    },
    resume(record: SkillDraftRecord<T>) {
      draftId = record.draftId;
      latest = { name: record.name, data: record.data };
      events.resumed(record.savedAt);
    },
    mount() {
      mounted = true;
    },
    unmount() {
      mounted = false;
      if (timer) {
        clearTimeout(timer);
        timer = undefined;
      }
    },
    flushPending() {
      if (timer) void flush();
    },
  };
}

export function useSkillLocalDraft<T>(
  key: string | null,
  restore: (draft: T) => void,
  editing = false
) {
  const { t } = useTranslation("common");
  const { message } = App.useApp();
  const [savedAt, setSavedAt] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [pending, setPending] = useState(false);
  const [candidate, setCandidate] = useState<SkillDraftRecord<T>>();
  const [loaded, setLoaded] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  const controller = useMemo(
    () =>
      createDraftController<T>(key, {
        committed(time) {
          setSavedAt(time);
          setFailed(false);
          setPending(false);
          setRevision((v) => v + 1);
        },
        failed() {
          setFailed(true);
          setPending(false);
        },
        pending() {
          setPending(true);
        },
        resumed(time) {
          setSavedAt(time);
        },
      }),
    [key]
  );
  const [previousKey, setPreviousKey] = useState(key);
  if (previousKey !== key) {
    setPreviousKey(key);
    setCandidate(undefined);
    setSavedAt(null);
    setPending(false);
    setFailed(false);
    setLoaded(null);
  }

  useEffect(() => {
    let cancelled = false;
    controller.mount();
    if (key) {
      void skillLocalDraft
        .read<T>(key)
        .then((record) => {
          if (!cancelled && record) {
            controller.found();
            setCandidate(record);
          }
        })
        .catch(() => {
          if (!cancelled) setFailed(true);
        })
        .finally(() => {
          if (!cancelled) setLoaded(key);
        });
    }
    window.addEventListener("pagehide", controller.flushPending);
    return () => {
      cancelled = true;
      window.removeEventListener("pagehide", controller.flushPending);
      controller.flushPending();
      controller.unmount();
    };
  }, [key, controller]);

  const dialog =
    candidate && key === loaded ? (
      <Modal
        open
        centered
        closable={false}
        mask={{ closable: false }}
        keyboard={false}
        title={t("skillDraft.resumeTitle")}
        footer={[
          <Button
            key="fresh"
            onClick={async () => {
              if (await controller.clear()) setCandidate(undefined);
              else message.error(t("skillDraft.clearFailed"));
            }}
          >
            {t(editing ? "skillDraft.useServer" : "skillDraft.new")}
          </Button>,
          <Button
            key="resume"
            autoFocus
            type="primary"
            onClick={() => {
              controller.resume(candidate);
              restore(candidate.data);
              setCandidate(undefined);
            }}
          >
            {t("skillDraft.resume")}
          </Button>,
        ]}
      >
        <p className="break-words">
          {t("skillDraft.resumeText", {
            name: candidate.name || t("skillChat.untitled"),
            time: new Date(candidate.savedAt).toLocaleString(),
          })}
        </p>
        <p className="mt-2 text-muted-foreground">
          {t(editing ? "skillDraft.replaceEdit" : "skillDraft.replaceNew")}
        </p>
      </Modal>
    ) : null;
  const status = failed
    ? t("skillChat.localSaveFailed")
    : pending
      ? t("skillDraft.pending")
      : savedAt
        ? t("skillChat.localSavedAt", {
            time: new Date(savedAt).toLocaleTimeString(),
          })
        : null;
  return {
    ...controller,
    ready: key === loaded && !candidate,
    savedAt,
    failed,
    pending,
    status,
    revision,
    dialog,
  };
}
