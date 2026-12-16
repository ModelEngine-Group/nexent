# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from urllib.parse import parse_qs, urlsplit

import pytest
from contracts.agentos import ModelMetadata
from contracts.agentos_knowledge import (
    KnowledgeLegacyImageRequest,
    KnowledgeSearchHit,
    KnowledgeSearchResult,
    ObjectReference,
)
from contracts.errors.exceptions import RuntimeUpstreamError
from management.services.knowledge_base import hybrid
from management.services.knowledge_base.common import KnowledgeBaseNeedsModelConfigError
from management.services.knowledge_base.image_ticket import open_image_ticket
from nexent.storage.errors import Conflict, DeadlineExceeded, NotFound, ScopeDenied

from infrastructure.agentos_identity import ServicePrincipal


@pytest.fixture
def runtime_search(monkeypatch):
    async def run(_action, method, *args, lane, owner, **kwargs):
        assert lane == "data-process" and owner == hybrid.__name__
        return method(*args, **kwargs)

    monkeypatch.setattr(hybrid, "run_blocking", run)
    reader = Mock()
    client = AsyncMock()
    monkeypatch.setattr("management.services.model.metadata.get_model", client.get_model)
    client.get_model.return_value = ModelMetadata(
        model_id=7, revision="r2", model_type="multi_embedding", display_name=None,
    )
    s = SimpleNamespace(actor=ServicePrincipal("operator", "tenant"), reader=reader, client=client)
    s.resources = {name: {"knowledge_id": key, "index_name": name, "embedding_model_id": 7, "tenant_id": "tenant"}
                   for name, key in (("kb", 1), ("shared", 2))}
    s.reader.knowledge.side_effect = lambda name, actor, **kwargs: s.resources[name]
    text = KnowledgeSearchHit(knowledge_id=1, chunk_id="actual", content="text", score=.9,
        score_kind="runtime.hybrid", score_details={"accurate": 1, "retrieval_highlight_terms": ["text"]},
        public_document={"id": "display-id", "score_details": {"source": 9}, "content": "text"})
    image = KnowledgeSearchHit(knowledge_id=2, chunk_id="picture", content="caption", score=.4,
        score_kind="elasticsearch.cosine", public_document={"id": "picture", "content": "caption"})
    s.client.search_knowledge.return_value = KnowledgeSearchResult(hits=[text], image_hits=[image],
        data_revisions={1: "a" * 64, 2: "b" * 64}, embedding_model={"model_id": 7, "revision": "r2"})
    return s


async def runtime_query(s, **options):
    arguments = {"index_names": ["kb", "shared", "kb"], "query": "query 2", "top_k": 5,
                 "weight_accurate": None} | options
    return await hybrid.search_runtime_hybrid(**arguments, actor=s.actor, reader=s.reader, client=s.client)


async def test_runtime_hybrid_preserves_envelope_and_query_authority(runtime_search):
    s = runtime_search
    result = await runtime_query(s)
    request, user, tenant = s.client.search_knowledge.await_args.args
    assert request.knowledge_ids == [1, 2] and set(request.expected_revisions) == {1, 2}
    assert request.embedding_model.revision == "r2" and request.weight_accurate == .7
    assert request.top_k == 5 and request.split_multimodal_candidates and request.merge_display_ids
    assert request.global_hybrid_candidates and request.include_public_document and request.native_documents
    assert (user, tenant) == (s.actor.user_id, s.actor.tenant_id)
    assert result["results"] == [
        {"id": "display-id", "index": "kb", "content": "text", "score": .9,
         "score_details": {"source": 9, "accurate": 1, "retrieval_highlight_terms": ["text"]}},
        {"id": "picture", "index": "shared", "content": "caption", "score": .4},
    ]
    assert result["total"] == 2 and result["query_time_ms"] >= 0
    s.client.invoke_model.assert_not_awaited()


@pytest.mark.parametrize("northbound", [False, True])
async def test_native_image_uses_reader_bound_ticket_without_disclosing_storage_reference(runtime_search, monkeypatch, northbound):
    from contracts.constants import environment

    s = runtime_search
    monkeypatch.setattr(environment, "JWT_SECRET", "test-image-ticket-secret")
    monkeypatch.setattr(environment, "NORTHBOUND_EXTERNAL_URL", "https://gateway.example")
    image = s.client.search_knowledge.return_value.image_hits[0]
    image.file_id, image.file_version = "f" * 32, 4
    image.image_ref = ObjectReference(space="files", key="cleanse/private/photo.png", version="etag:v2", sha256="a" * 64)
    result = await hybrid.search_runtime_hybrid(["kb", "shared"], "picture", s.actor, top_k=5,
        weight_accurate=None, reader=s.reader, client=s.client, northbound=northbound)
    document = result["results"][1]
    url = document["metadata"]["image_url"]
    assert image.image_ref.key not in str(document)
    token = parse_qs(urlsplit(url).query)["presigned_url" if northbound else "ticket"][0]
    claims = open_image_ticket(token, s.actor, northbound=northbound)
    assert claims.image_ref == image.image_ref and claims.file_id == image.file_id
    with pytest.raises(ScopeDenied):
        open_image_ticket(token, ServicePrincipal("other", s.actor.tenant_id), northbound=northbound)


async def test_runtime_hybrid_uses_first_model_for_mixed_collections(runtime_search):
    s = runtime_search
    s.resources["shared"]["embedding_model_id"] = 8
    result = await runtime_query(s)
    request, user, tenant = s.client.search_knowledge.await_args.args
    assert request.first_collection_embedding and request.embedding_model.model_id == 7
    assert request.knowledge_ids == [1, 2] and set(request.expected_revisions) == {1, 2}
    assert (user, tenant) == (s.actor.user_id, s.actor.tenant_id)
    assert result["total"] == 2
    s.client.get_model.assert_awaited_once_with(7, user_id=user, tenant_id=tenant)


@pytest.mark.parametrize("status,error", [(403, ScopeDenied), (409, Conflict)])
async def test_runtime_hybrid_redacts_remote_errors_without_legacy_replay(runtime_search, status, error):
    s = runtime_search
    s.client.search_knowledge.side_effect = RuntimeUpstreamError(status, b"private", {})
    with pytest.raises(error):
        await runtime_query(s)
    s.client.search_knowledge.assert_awaited_once()


async def test_northbound_cutover_uses_agentos_without_constructing_elasticsearch(monkeypatch):
    from management.services.knowledge_base import common, names
    from management.services.northbound.service import search_hybrid_for_northbound

    monkeypatch.setattr(names, "resolve_search_index_names", AsyncMock(return_value=["resolved"]))
    legacy = Mock()
    monkeypatch.setattr(common, "get_vector_db_core", legacy)
    runtime = AsyncMock(return_value={"results": [], "total": 0})
    monkeypatch.setattr(hybrid, "search_runtime_hybrid", runtime)
    ctx = SimpleNamespace(user_id="operator", tenant_id="tenant")
    payload = SimpleNamespace(index_names=["requested"], query="query", weight_accurate=.5, top_k=5)

    assert await search_hybrid_for_northbound(ctx, payload) == {"results": [], "total": 0}
    runtime.assert_awaited_once_with(["resolved"], "query", ServicePrincipal("operator", "tenant"),
                                     top_k=5, weight_accurate=.5, northbound=True)
    legacy.assert_not_called()


@pytest.mark.parametrize(("query", "weight", "expected"), [
    ("query", None, .5), ("query 42", None, .7), ("query", 0, 0), ("query", 1, 1),
])
async def test_runtime_search_keeps_public_query_weight(runtime_search, query, weight, expected):
    await runtime_query(runtime_search, query=query, weight_accurate=weight)
    assert runtime_search.client.search_knowledge.await_args.args[0].weight_accurate == expected

@pytest.mark.parametrize("arguments", [
    {"query": " "}, {"index_names": []}, {"top_k": 0}, {"weight_accurate": 1.1},
])
async def test_invalid_search_never_reaches_runtime(runtime_search, arguments):
    with pytest.raises(ValueError):
        await runtime_query(runtime_search, **arguments)
    runtime_search.reader.knowledge.assert_not_called()
    runtime_search.client.get_model.assert_not_awaited()
    runtime_search.client.search_knowledge.assert_not_awaited()


@pytest.mark.parametrize("fault", ["missing", "gone", "wrong-modality"])
async def test_missing_binding_retains_configuration_error(runtime_search, fault):
    s = runtime_search
    if fault == "missing":
        s.resources["kb"]["embedding_model_id"] = None
    elif fault == "gone":
        s.client.get_model.side_effect = NotFound()
    else:
        s.client.get_model.return_value.model_type = "chat"
    with pytest.raises(KnowledgeBaseNeedsModelConfigError) as error:
        await runtime_query(s)
    assert error.value.index_name == "kb"
    s.client.search_knowledge.assert_not_awaited()


async def test_timed_out_search_is_not_replayed(runtime_search):
    s = runtime_search
    s.client.search_knowledge.side_effect = TimeoutError
    with pytest.raises(DeadlineExceeded):
        await runtime_query(s)
    s.client.search_knowledge.assert_awaited_once()


async def test_northbound_passes_original_actor_and_handles_unresolved_name(monkeypatch):
    from contracts.knowledge import HybridSearchRequest
    from management.services.knowledge_base import names
    from management.services.northbound.service import search_hybrid_for_northbound

    lookup = AsyncMock(return_value=["mapped", "raw"])
    monkeypatch.setattr(names, "resolve_search_index_names", lookup)
    search = AsyncMock(return_value={"results": [], "total": 0})
    monkeypatch.setattr(hybrid, "search_runtime_hybrid", search)
    payload = HybridSearchRequest(index_names=["name", "raw"], query="query", top_k=5)
    ctx = SimpleNamespace(user_id="key-user", tenant_id="asset-tenant")

    assert await search_hybrid_for_northbound(ctx, payload) == {"results": [], "total": 0}
    lookup.assert_awaited_once_with(["name", "raw"], ServicePrincipal("key-user", "asset-tenant"))
    search.assert_awaited_once_with(["mapped", "raw"], "query", ServicePrincipal("key-user", "asset-tenant"),
                                    top_k=5, weight_accurate=payload.weight_accurate, northbound=True)


async def test_historical_runtime_image_uses_actor_bound_ticket_with_existing_response(runtime_search, monkeypatch):
    from contracts.constants import environment

    s = runtime_search
    monkeypatch.setattr(environment, "JWT_SECRET", "legacy-image-test")
    loc = dict(knowledge_id=2, chunk_key="real-old-id", index_uuid="index-uuid", sequence=4, primary_term=1)
    response = s.client.search_knowledge.return_value
    response.image_hits = [KnowledgeSearchHit(knowledge_id=2, chunk_id="display-id", filename="archive.pptx",
        content="redacted", score=.5, score_kind="legacy.hybrid", legacy_image=loc, location={"page_number": 2})]
    pinned = KnowledgeLegacyImageRequest(**loc, image_ref=ObjectReference(space="files",
        key="images_in_attachments/secret.png", version="etag:revision", sha256="a" * 64))
    pin = Mock(return_value=pinned)
    monkeypatch.setattr(hybrid, "pin_legacy_image", pin)
    for northbound in (False, True):
        result = await hybrid.search_runtime_hybrid(["kb", "shared"], "query", s.actor, top_k=5,
            weight_accurate=None, reader=s.reader, client=s.client, northbound=northbound)
        image = result["results"][1]
        url = image["metadata"]["image_url"]
        field = "presigned_url" if northbound else "ticket"
        ticket, = parse_qs(urlsplit(url).query)[field]
        assert open_image_ticket(ticket, s.actor, northbound=northbound) == pinned
        assert "images_in_attachments/secret.png" not in str(image)
        assert '"page_number": 2' in image["content"]
    assert pin.call_args.args[1] == s.actor
