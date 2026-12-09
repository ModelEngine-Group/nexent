# Northbound AIDP image download

## Environment

- Feature branch: `feat/aidp-northbound-image-download` @ `73d5a1656c10c535864da48e024aca9dca452e63`
- Local stack: `worktrees/deploy` checked out at the same commit, with
  `backend.http.config_service` (5010), `backend.http.runtime_service` (5014) and
  `backend.http.gateway_service` (5013, API-key auth enabled). PostgreSQL, Redis,
  Elasticsearch and MinIO ran from Docker.
- AIDP: local mock on `127.0.0.1:30081`. The seeded image chunk in
  `aidp-kb-faq` uses the live ViewImage locator
  `aidp-kb-faq/ViewImage/1008_00000000-0000-4000-8000-000000000008.png`; the mock
  serves it as a 96 x 96 PNG through `GET .../ViewImage/{file_id}`.
- Agent: `oiwqjqea` (published, AIDP knowledge source). The run passed
  `aidp_search.kds_list=["aidp-kb-faq"]` and `multi_modal=true` through the
  northbound `tool_params` override.
- Prompt: *"Use the AIDP knowledge base to find the liver medical image
  (肝脏医学影像). Return only the exact northbound_api_image_download_url for that
  image, no other text."*

## Result

The northbound chat returned HTTP 200, and the final answer contained the exact
request-scoped URL:

```text
http://localhost:5013/api/nb/v1/knowledge-bases/aidp-kb-faq/images/1008_00000000-0000-4000-8000-000000000008.png/download?source=aidp
```

Downloading that URL with the same northbound API key returned HTTP 200,
`Content-Type: image/png`, 326 bytes:

```text
download HTTP 200 time=0.245255s bytes=326 type=image/png
PNG image: 96 x 96, 326 bytes, magic=89504e470d0a1a0a
```

The terminal transcript is `01-northbound-chat-image-download.png` (the API key is
masked as `***`; the real local test key is not part of this repository):

![Northbound chat and image download](01-northbound-chat-image-download.png)

## Checks

- `test/backend/app/test_northbound_app.py`
- `test/backend/runtime/test_conversation_ingress.py`
- `test/backend/runtime/test_public_northbound_chat.py`
- `test/backend/gateway/test_exposure.py`
- `test/backend/management/test_gateway_layout.py`

All 343 tests passed in the combined run.

- `test/ext_components/aidp/test_aidp_search_tool.py`: 81 passed.
- `python scripts/generate_exposure_registry.py --check`: snapshot fresh
  (707 rows, 29 gate rows).

## Notes

- `source=aidp` is implemented. `source=local` is reserved for Nexent local
  knowledge bases and currently returns `501`.
- The image URL is model-facing only: ordinary page runs do not receive
  `northbound_api_image_download_url`.
- The runtime native snapshot now forwards `northbound_run`, so the existing
  request-scoped AIDP download base is available in northbound chat.
