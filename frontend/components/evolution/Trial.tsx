// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { Alert, Button, Flex, Input, Modal } from "antd";
import {
  useEvolutionError,
  useEvolutionText,
} from "@/hooks/evolution/useEvolution";
import { evolutionService } from "@/services/evolutionService";
import type { EvolutionCandidate, TrialInput } from "@/types/evolution";

export function Trial({
  candidate,
  label,
}: {
  candidate: EvolutionCandidate;
  label?: string;
}) {
  const [open, show] = useState(false);
  const e = useEvolutionText();
  const fail = useEvolutionError();
  const [query, setQuery] = useState("");
  const [refs, setRefs] = useState("");
  const [history, setHistory] = useState<NonNullable<TrialInput["history"]>>(
    []
  );
  const request = useMutation({
    mutationFn: (body: TrialInput) => evolutionService.trial(candidate, body),
    retry: false,
  });
  const ready =
    query.trim() &&
    history.every((row) => row.query.trim() && row.answer.trim());
  const run = () => {
    const attachments = refs
      .split("\n")
      .map((s) => s.trim())
      .filter(Boolean);
    request.mutate({
      inputs: {
        query,
        ...(attachments.length ? { attachment_refs: attachments } : {}),
      },
      history,
    });
  };
  return (
    <>
      <Button type={label ? "primary" : "default"} onClick={() => show(true)}>
        {label ?? e("trial")}
      </Button>
      {open && (
        <Modal
          open
          width={820}
          title={label ?? e("trial")}
          onCancel={() => show(false)}
          footer={null}
        >
          <Flex vertical gap={12}>
            <Alert type="info" title={e("trialHint")} />
            {history.map((row, i) => (
              <Flex gap={8} key={i}>
                {(["query", "answer"] as const).map((k) => (
                  <Input.TextArea
                    key={k}
                    disabled={request.isPending}
                    placeholder={e(k === "query" ? "trialQuery" : "answer")}
                    value={row[k]}
                    onChange={(ev) => {
                      request.reset();
                      setHistory(
                        history.map((r, n) =>
                          n === i ? { ...r, [k]: ev.target.value } : r
                        )
                      );
                    }}
                  />
                ))}
                <Button
                  disabled={request.isPending}
                  onClick={() => {
                    request.reset();
                    setHistory(history.filter((_, n) => n !== i));
                  }}
                >
                  {e("removeRow")}
                </Button>
              </Flex>
            ))}
            <Button
              disabled={request.isPending || history.length >= 50}
              onClick={() => {
                request.reset();
                setHistory([...history, { query: "", answer: "" }]);
              }}
            >
              {e("addTurn")}
            </Button>
            <Input.TextArea
              disabled={request.isPending}
              aria-label={e("trialQuery")}
              placeholder={e("trialQuery")}
              value={query}
              onChange={(ev) => {
                request.reset();
                setQuery(ev.target.value);
              }}
            />
            <Input.TextArea
              disabled={request.isPending}
              placeholder={e("attachmentRefs")}
              value={refs}
              onChange={(ev) => {
                request.reset();
                setRefs(ev.target.value);
              }}
            />
            <Button
              type="primary"
              loading={request.isPending}
              disabled={!ready}
              onClick={run}
            >
              {e("runTrial")}
            </Button>
            {request.error && (
              <Alert type="error" title={fail(request.error)} />
            )}
            {request.data && (
              <div className="grid grid-cols-2 gap-4">
                {(["baseline", "candidate"] as const).map((side) => {
                  const row = request.data[side];
                  return (
                    <div key={side} className="min-w-0">
                      <strong>
                        {e(side === "baseline" ? "baseline" : "after")}
                      </strong>
                      <p className="whitespace-pre-wrap break-words">
                        {row.answer}
                      </p>
                      <div>
                        {e("attemptRuns")} {row.agent_runs} · {e("modelCalls")}{" "}
                        {row.model_calls} · {row.duration_ms} ms
                      </div>
                      <div>
                        {e("group.tool")} · {row.tools.join(" → ") || "—"}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </Flex>
        </Modal>
      )}
    </>
  );
}
