// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { expect, it } from "vitest";
import {
  verifiedReply,
  feedbackPayload,
  canPublish,
  validGroups,
} from "@/lib/evolution";
it("binds only completed assistant replies by server run, not by temporary ID or position", () => {
  const saved = {
    role: "assistant" as const,
    message: "same",
    status: "completed" as const,
    message_id: 8,
    source_run_id: "r1",
    reply_revision: 2,
  };
  const messages = [saved, { ...saved, message_id: 9, source_run_id: "r2" }];
  expect(verifiedReply(messages, { runId: "r1" })).toEqual(saved);
  expect(verifiedReply(messages, {})).toBeUndefined();
  expect(
    verifiedReply([{ ...saved, status: "stopped" }], { messageId: 8 })
  ).toBeUndefined();
  expect(
    verifiedReply(messages, { messageId: 8, runId: "r2" })
  ).toBeUndefined();
  const historical = { ...saved, feedback_revision: 0 };
  const identity = { messageId: 8, runId: "r1", saved: historical };
  expect(verifiedReply([messages[1]], identity)).toEqual(historical);
  expect(
    verifiedReply([{ ...saved, reply_revision: 3 }], identity)
  ).toBeUndefined();
  expect(
    verifiedReply([{ ...saved, status: "failed" }], identity)
  ).toBeUndefined();
  expect(verifiedReply([], { ...identity, runId: "other" })).toBeUndefined();
  expect(feedbackPayload(historical, null)).toMatchObject({
    feedback_revision: 0,
    opinion: null,
  });
  expect(feedbackPayload(saved, "N")).not.toHaveProperty("comment");
  expect(feedbackPayload(saved, "N", "")).toEqual({
    message_id: 8,
    reply_revision: 2,
    opinion: "N",
    comment: null,
  });
});
it("requires disjoint joint validation and a matching approved target, never re-creating an unbound skill", () => {
  const groups = {
    positive: [1],
    negative: [2],
    varied_input: [3],
    regression: [4],
  };
  expect(validGroups(groups)).toBeTruthy();
  expect(validGroups({ ...groups, negative: [1] })).toBeFalsy();
  expect(validGroups({ ...groups, regression: [] })).toBeFalsy();
  const candidate = {
    candidate_id: 1,
    content_digest: "abc",
    status: "APPROVED",
    actions: ["publish"],
    approved_target: {
      kind: "workbench_mount",
      conversation_id: 4,
      expected_version: 3,
    },
  } as const;
  expect(canPublish(candidate, 1)).toBe(true);
  expect(canPublish(candidate, 2)).toBe(false);
  expect(canPublish({ ...candidate, release: { skill_id: 8 } }, 1)).toBe(false);
  expect(canPublish({ ...candidate, actions: [] }, 1)).toBe(false);
});
