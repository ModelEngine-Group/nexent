# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import httpx
import pytest
from nexent.core.tools import deepseek_search_tool as module
from nexent.core.tools.deepseek_search_tool import DeepSeekSearchTool
from nexent.core.utils.observer import ProcessType


def result(score=2, url="https://example.com/article", **extra):
    return {"title": "Title", "url": url, "summary": "Summary", "snippet": "Snippet", "content": "Body",
            "rerank_score": score, "authority": 3, "date": None, **extra}


@pytest.fixture
def wire(mocker):
    client = mocker.patch.object(module.httpx, "Client").return_value.__enter__.return_value
    client.post.return_value = httpx.Response(200, json={"results": [result()]})
    mocker.patch.object(module.time, "sleep")
    return client


def tool(**kwargs):
    return DeepSeekSearchTool(deepseek_api_key="synthetic-key", **kwargs)


@pytest.mark.parametrize("query", ["", "   ", "x" * 121, "😀" * 121, None, 42, "lang:en"])
def test_invalid_query_never_requests(wire, query):
    with pytest.raises(ValueError):
        tool().forward(query)
    wire.post.assert_not_called()


@pytest.mark.parametrize("config", [
    {"max_results": 0}, {"max_results": 51}, {"max_results": True}, {"max_results": 1.5},
    {"only_high_quality": "true"}, {"need_content": 1}, {"max_retries": 3},
    {"timeout_seconds": 0}, {"language": "fr"},
])
def test_invalid_configuration(config):
    with pytest.raises(ValueError):
        tool(**config)


@pytest.mark.parametrize("key", ["", " ", None, 42])
def test_invalid_key(key):
    with pytest.raises(ValueError):
        DeepSeekSearchTool(deepseek_api_key=key)


@pytest.mark.parametrize("only_high_quality", [False, True])
def test_stable_score_order_precedes_citation_assignment(wire, only_high_quality):
    rows = [result(score, f"https://example.com/{title}", title=title) for title, score in (
        ("low", 1), ("tie-first", 2), ("highest", 3), ("tie-second", 2), ("boundary", 1.5),
    )]
    rows.insert(2, result(score="invalid", url="https://example.com/invalid"))
    wire.post.return_value = httpx.Response(200, json={"results": rows})
    observer = Mock()
    search = tool(only_high_quality=only_high_quality, observer=observer)
    titles = ["highest", "tie-first", "tie-second", "boundary"]
    if not only_high_quality:
        titles.append("low")
    for start in (1, len(titles) + 1):
        model = json.loads(search.forward("topic"))
        sources = json.loads(observer.add_message.call_args.args[2])
        indices = list(range(start, start + len(titles)))
        assert [item["title"] for item in model] == titles
        assert [item["title"] for item in sources] == titles
        assert [item["url"] for item in sources] == [f"https://example.com/{title}" for title in titles]
        assert [item["cite_index"] for item in sources] == indices
        assert [item["index"] for item in model] == [f"o{index}" for index in indices]
        assert [item["reference_mark"] for item in model] == [f"[[o{index}]]" for index in indices]


@pytest.mark.parametrize("need_content,extra,expected", [
    (False, {}, "Summary"), (True, {}, "Body"), (True, {"content": ""}, "Summary"),
    (False, {"summary": ""}, "Snippet"), (False, {"summary": "", "snippet": ""}, "Body"),
])
def test_content_fallback(wire, need_content, extra, expected):
    wire.post.return_value = httpx.Response(200, json={"results": [result(**extra)]})
    assert json.loads(tool(need_content=need_content).forward("topic"))[0]["text"] == expected


@pytest.mark.parametrize("body", [{}, {"results": None}, {"results": {}}, {"results": [None]},
                                       {"results": [result(score="2")]}, {"results": [result(url="javascript:alert(1)")]}])
def test_invalid_protocol_is_not_empty_success(wire, body):
    wire.post.return_value = httpx.Response(200, json=body)
    search = tool()
    with pytest.raises(RuntimeError, match="response"):
        search.forward("topic")
    assert search.record_ops == 1
    wire.post.assert_called_once()


@pytest.mark.parametrize("status,retry", [(400, False), (401, False), (402, False), (413, False),
                                         (302, False), (408, True), (429, True), (500, True), (504, True)])
def test_http_error_policy_and_redaction(wire, status, retry, caplog):
    wire.post.return_value = httpx.Response(status, text="synthetic-key PRIVATE RESPONSE")
    observer = Mock()
    search = tool(observer=observer)
    with pytest.raises(RuntimeError) as exc:
        search.forward("topic")
    assert wire.post.call_count == (3 if retry else 1)
    assert "synthetic-key" not in str(exc.value) + caplog.text
    assert "PRIVATE RESPONSE" not in str(exc.value) + caplog.text
    assert search.record_ops == 1
    assert not any(c.args[1] == ProcessType.SEARCH_CONTENT for c in observer.add_message.call_args_list)


def test_retry_then_success_reuses_query(wire):
    wire.post.side_effect = [httpx.ConnectError("synthetic-key"), httpx.Response(200, json={"results": [result()]})]
    assert json.loads(tool().forward("topic"))[0]["index"] == "o1"
    assert len({c.kwargs["json"]["query"] for c in wire.post.call_args_list}) == 1


def test_retry_after_budget(wire):
    wire.post.return_value = httpx.Response(429, headers={"Retry-After": "11"})
    with pytest.raises(RuntimeError):
        tool().forward("topic")
    wire.post.assert_called_once()


def test_metadata_excludes_runtime_context():
    import inspect

    from management.services.tool.catalog import (
        get_local_tools_classes,
        get_local_tools_description_zh,
    )

    assert DeepSeekSearchTool in get_local_tools_classes()
    metadata = get_local_tools_description_zh()["deepseek_search"]
    names = {param["name"] for param in metadata["params"]}
    assert "only_high_quality" in names
    assert "observer" not in names
    assert "language" not in names
    assert names.isdisjoint({"localization", "max_content_chars"})
    quality = next(param for param in metadata["params"] if param["name"] == "only_high_quality")
    assert not quality["description_zh"].startswith("仅优质内容")
    assert inspect.signature(DeepSeekSearchTool.__init__).parameters["max_results"].default.default == 10
    for key in ("description", "description_zh"):
        description = metadata["inputs"]["query"][key]
        for syntax in ("site:", "-site:", "after:", "before:", "lang:"):
            assert syntax in description


def test_invalid_json_is_redacted_and_not_retried(wire):
    wire.post.return_value = httpx.Response(200, text="synthetic-key")
    with pytest.raises(RuntimeError, match="response JSON") as error:
        tool().forward("topic")
    assert "synthetic-key" not in str(error.value)
    wire.post.assert_called_once()
