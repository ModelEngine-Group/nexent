# Northbound AIDP knowledge-base list timing

## Environment

- Baseline: `develop` @ `42db9eeb6` (serial per-KB detail calls)
- Fix: `fix-northbound-aidp-kb-detail` @ `849c8ca57` (timing run), follow-ups `3ffdd67af` (multimodal derivation) and `05ad1443d` (mock catalog shape)
- Local stack: `worktrees/deploy` + `backend.http.config_service` + `backend.http.gateway_service`
- AIDP: local mock on `127.0.0.1:30081` (27 KBs; Agent `oiwqjqea` can access 23)
- Endpoint: `GET /nb/v1/agents/oiwqjqea/knowledge-bases`

The catalog cache was warmed before the timed runs, so the numbers below isolate the
per-request work rather than the first AIDP catalog fetch.

## Timing

Five consecutive `curl` runs per version:

| Version | Runs (s) | Average | AIDP per-KB detail calls |
|---|---|---:|---:|
| `42db9eeb6` (baseline) | 0.227, 0.184, 0.185, 0.187, 0.190 | 0.195 | 115 / 5 requests (23/request) |
| `849c8ca57` (fix) | 0.173, 0.150, 0.148, 0.151, 0.198 | 0.164 | 0 |

The local mock answers a detail request in ~1–2 ms, so the wall-clock delta is small.
The structural result is the relevant one: the baseline sends one AIDP detail request
per accessible KB; the fix sends none. On the reported customer environment, each
detail call costs about 88 ms, so the removed calls account for roughly 1.5 s for
17 KBs (about 2.0 s for the 23 KBs used here).

The timed requests were also checked against the AIDP mock log:

- baseline: 115 `GET  kds_id=` lines for 5 requests (23 per request)
- fix: 0 `GET  kds_id=` lines

## Response shape

- Baseline item keys: `chunk_count`, `document_count`, `id`, `is_multimodal`, `name`, `resource_status`
- Fix item keys: `id`, `is_multimodal`, `name`, `resource_status`

`document_count` and `chunk_count` are removed: AIDP's catalog and detail contracts do
not provide either value, so the previous zeros were not real data.

`is_multimodal` uses AIDP's top-level `vlm_model` field: non-empty means a vision model
is configured. The follow-up `3ffdd67af` replaces the earlier `caption_enable` parsing
with this single check; it does not affect the timing or detail-call count above.

## Screenshots

Baseline (`develop` @ `42db9eeb6`):

![Baseline curl timing](01-old-code-curl-timing.jpg)

Fix (`fix-northbound-aidp-kb-detail` @ `849c8ca57`):

![Fix curl timing](02-new-code-curl-timing.jpg)
