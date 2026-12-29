# PR #4750 — pending first-turn switch-back race: before / after

Captured with headless Chromium, viewport 1440x900, zh-CN, light theme, the same
local test account/tenant (`test@huawei.com`), 智能体对话 → agent `test副本` →
model `deepseek-v4.1-flash`.

## Scenario (same Playwright script for both captures)

1. Send the first message in a new 智能体对话.
2. When the conversation id appears, switch to a history conversation (`你好`).
3. Switch back while the first turn is still pending: `GET /api/conversation/{id}`
   returns `first_turn_pending: true` and `message` contains only the user message.
4. Hold the next conversation-detail request for 8 s so that it observes the already
   completed turn (`messages: 2`, both `completed`, no live `streaming_message`),
   then let the UI settle.

Both runs use `e2e-race-pause.cjs`: the `nexent-runtime` container is paused across
steps 2–3 to keep the pending state, and is resumed before the delayed detail
response is released.

## Revisions

- **Before**: `origin/develop` baseline `cf114ca371` (the existing Docker deployment;
  the files this PR changes were verified identical to `cf114ca371`).
- **After**: `fix/tianzhou-1230-assigned-issues` @ `e098ee2fcf` (production build of
  the PR branch; same gateway and database).

## Result

- **Before** — after the race only the user message is shown: DOM has 1 message and
  no assistant message, while the server detail already has the completed assistant
  answer (`messages: 2`, completed/completed). Reloading shows both messages
  (`before/history-switch-after-reload-1440x900-zh.png`).
- **After** — after the same race the user message and the completed assistant answer
  are both rendered (DOM: 2 messages, 1 user + 1 assistant) without a reload.

The PR head `6e619d02f2` (original empty-repository guard) still reproduced the
missing answer in this race because the pending detail already contains the user
message. Follow-up commit `e098ee2fcf` imports persisted messages whenever the
refreshed detail has more messages than the runtime.

## Files

- `before/history-switch-race-1440x900-zh.png` — baseline, after the race.
- `before/history-switch-after-reload-1440x900-zh.png` — baseline, after a reload.
- `after/history-switch-race-1440x900-zh.png` — PR branch at `e098ee2fcf`, after the race.
