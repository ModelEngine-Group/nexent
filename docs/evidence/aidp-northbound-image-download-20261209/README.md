# Northbound AIDP image download

## Environment

- Feature branch: `feat/aidp-northbound-image-download` @ `16ea332994d9749a20b62802978984e8ff28d84e`
- Local stack: `worktrees/deploy` checked out at the same commit, with
  `backend.http.config_service` (5010), `backend.http.runtime_service` (5014) and
  `backend.http.gateway_service` (5013, API-key auth enabled). AIDP mock on
  `127.0.0.1:30081`; PostgreSQL/Redis/Elasticsearch/MinIO from Docker.
- The image route is a new gate and is exposed only as
  `/nb/v1/knowledge-bases/{kb_id}/images/{image_id}/download?source=aidp`.

## Result

### Gate download (current code)

`GET /nb/v1/knowledge-bases/aidp-kb-faq/images/1008_00000000-0000-4000-8000-000000000008.png/download?source=aidp`
with a northbound API key returned:

```text
download HTTP 200 bytes=326 type=image/png
PNG image: 96 x 96, 326 bytes, magic=89504e470d0a1a0a
```

The API key is masked as `***` in the screenshot:

![Northbound gate image download](02-gate-image-download.png)

### Chat link (pre-gate reference)

The earlier chat → URL → download run was taken before the gate migration and
used the legacy `/api/nb/v1/...` path. It is retained only as a reference; it is
**not** gate evidence:

![Pre-gate northbound chat and image download](01-northbound-chat-image-download.png)

The local test PostgreSQL lost its model/agent data after the gate migration
(only `schema_migrations` remained), so a fresh chat run at the gate path could
not be completed in this session. The SDK URL generation is covered by
`test/ext_components/aidp/test_aidp_search_tool.py`; the gate route is covered by
`test/backend/management/test_northbound_image_gate.py`.

## Checks

- `test/backend/management/test_northbound_image_gate.py`: 12 passed;
  `backend/management/api/northbound_gates/knowledge.py` 100% line and branch coverage
  (40 statements, 2 branches, 0 missed); shared `northbound_gates/errors.py` 100%
  (18 statements, 6 branches, 0 missed)
- `test/backend/app/test_northbound_app.py`, `test/backend/runtime/test_conversation_ingress.py`,
  `test/backend/runtime/test_public_northbound_chat.py`, `test/backend/gateway/test_exposure.py`,
  `test/backend/management/test_gateway_layout.py`, plus the gate file: 311 passed (combined)
- other northbound gates, dark launches, lifecycle, exposure and layout: 185 passed
- `test/ext_components/aidp/test_aidp_search_tool.py`: 74 passed
- `python scripts/generate_exposure_registry.py --check`: snapshot fresh
  (706 rows, 30 gate rows)

## Notes

- `source=aidp` is implemented. `source=local` is reserved and currently returns `501`.
- The image URL is model-facing only; ordinary page runs do not receive
  `northbound_api_image_download_url`.
- The runtime native snapshot carries `northbound_run`, so the existing
  original-file download link and the new image link are both generated on the
  gateway → Runtime northbound path.
