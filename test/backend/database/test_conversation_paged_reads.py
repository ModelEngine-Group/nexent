# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from contextlib import nullcontext
from types import SimpleNamespace
from typing import NamedTuple
from unittest.mock import Mock

import pytest
from sqlalchemy.dialects import postgresql

from contracts.errors.exceptions import ConversationNotFoundError
from management.db.conversation import repository


class QuestionPosition(NamedTuple):
    turn_key: int
    message_index: int | None


@pytest.fixture
def session(mocker):
    connection = Mock()
    mocker.patch.object(repository, "get_db_session", return_value=nullcontext(connection))
    return connection


def _predicate(statement):
    compiled = statement.whereclause.compile(dialect=postgresql.dialect())
    return str(compiled), list(compiled.params.values())


def _row(**values):
    return SimpleNamespace(_mapping=values, **values)


def _projected_history(session, message_ids):
    rows = Mock()
    rows.all.return_value = [
        _row(message_id=message_id, units=None) for message_id in message_ids
    ]
    conversation = _row(conversation_id=7, create_time=1000)
    session.execute.side_effect = [Mock(first=lambda: conversation), rows]


@pytest.mark.parametrize(
    "cursor,turns,bounds,next_turn",
    [(None, [13, 12, 11], [12, 13], 12), (12, [11], [11, 11], None), (0, [], [[]], None)],
    ids=["first-page", "last-page", "exhausted"],
)
def test_history_page_reads_complete_turns_and_scopes_sources(session, cursor, turns, bounds, next_turn):
    selected = [message_id for turn in reversed(turns[:2]) for message_id in (2 * turn, 2 * turn + 1)]
    _projected_history(session, selected)
    search = [_row(message_id=selected[0], source_title="Saved source")] if selected else []
    image = [_row(message_id=selected[-1], image_url="saved.png")] if selected else []
    session.scalars.side_effect = [
        Mock(all=lambda: turns), Mock(all=lambda: search), Mock(all=lambda: image),
    ]

    history = repository.get_conversation_history(7, "owner", turn_limit=2, before_turn=cursor)

    assert [message["message_id"] for message in history["message_records"]] == selected
    assert history["next_before_turn"] == next_turn
    keys, *sources = [call.args[0] for call in session.scalars.call_args_list]
    compiled_keys = str(keys.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
    assert "SELECT DISTINCT coalesce(" in compiled_keys
    assert compiled_keys.endswith("LIMIT 3")
    _, key_filters = _predicate(keys)
    assert key_filters == ([7, "N"] if cursor is None else [7, "N", cursor])
    projection = session.execute.call_args.args[0]
    sql, filters = _predicate(projection)
    assert filters == [7, "N", *bounds]
    if turns:
        assert "BETWEEN" in sql
        assert [_predicate(stmt)[1] for stmt in sources] == [[7, "N", selected]] * 2
        assert history["search_records"] == [{"message_id": selected[0], "source_title": "Saved source"}]
        assert history["image_records"] == [{"message_id": selected[-1], "image_url": "saved.png"}]
    else:
        assert not sources
        assert history["search_records"] == history["image_records"] == []


@pytest.mark.parametrize(
    "older,newer,bounds,cursors",
    [
        ([20, 18], [22, 23], [18, 23], (None, None)),
        ([], [22], [21, 22], (None, None)),
        ([20], [], [20, 21], (None, None)),
        ([20, 19, 18, 17, 16], [22, 23, 24, 25, 26], [17, 25], (17, 25)),
    ],
)
def test_history_window_bounds_respect_conversation_edges(session, older, newer, bounds, cursors):
    _projected_history(session, [43, 44])
    session.scalar.return_value = 21
    session.scalars.side_effect = [
        Mock(all=lambda: older), Mock(all=lambda: newer), Mock(all=list), Mock(all=list),
    ]

    history = repository.get_conversation_history(7, "owner", around_message_id=43)

    assert (history["next_before_turn"], history["next_after_turn"]) == cursors
    assert _predicate(session.scalar.call_args.args[0])[1] == [7, "N", 43, "user"]
    older_query, newer_query = [call.args[0] for call in session.scalars.call_args_list[:2]]
    assert " < " in _predicate(older_query)[0] and " > " in _predicate(newer_query)[0]
    for query in (older_query, newer_query):
        assert list(query.compile(dialect=postgresql.dialect()).params.values())[-2:] == [21, 5]
    assert _predicate(session.execute.call_args.args[0])[1] == [7, "N", *bounds]


@pytest.mark.parametrize("turns,bounds,next_turn", [([8, 10, 14], [8, 10], 10), ([8], [8, 8], None), ([], [[]], None)])
def test_history_page_reads_newer_turns_in_forward_order(session, turns, bounds, next_turn):
    _projected_history(session, [])
    session.scalars.return_value.all.return_value = turns

    history = repository.get_conversation_history(7, "owner", turn_limit=2, after_turn=7)

    assert history["next_after_turn"] == next_turn
    assert "next_before_turn" not in history
    query = session.scalars.call_args.args[0]
    predicate, filters = _predicate(query)
    assert " > " in predicate and filters == [7, "N", 7]
    assert " ASC" in str(query.compile(dialect=postgresql.dialect()))
    assert _predicate(session.execute.call_args.args[0])[1] == [7, "N", *bounds]


def test_history_window_requires_an_active_user_anchor(session):
    _projected_history(session, [])
    session.scalar.return_value = None

    assert repository.get_conversation_history(7, "owner", around_message_id=43) is None
    session.execute.assert_called_once()
    session.scalars.assert_not_called()


def test_linked_reply_read_limits_messages_and_related_sources(session):
    _projected_history(session, [42])
    session.scalars.return_value.all.return_value = []

    history = repository.get_conversation_history(7, "owner", assistant_message_id=42)

    assert [message["message_id"] for message in history["message_records"]] == [42]
    assert "next_before_turn" not in history
    assert _predicate(session.execute.call_args.args[0])[1] == [7, "N", 42, "assistant"]
    assert [_predicate(call.args[0])[1] for call in session.scalars.call_args_list] == [[7, "N", [42]]] * 2


@pytest.mark.parametrize("before", [None, 21])
def test_directory_returns_bounded_ordered_summaries(session, before):
    rows = [
        SimpleNamespace(message_id=23, turn_position=11, summary="a" * 161, create_time=1000.5, has_attachment=False),
        SimpleNamespace(message_id=21, turn_position=10, summary=None, create_time=None, has_attachment=True),
        SimpleNamespace(message_id=19, turn_position=9),
    ]
    session.execute.return_value.all.return_value = rows if before is None else rows[:2]

    items, boundary = repository.list_conversation_questions(7, "owner", limit=2, before=before)

    assert items == [
        {"message_id": 21, "summary": "", "create_time": None, "has_attachment": True},
        {"message_id": 23, "summary": "a" * 159 + "…", "create_time": 1000, "has_attachment": False},
    ]
    assert boundary == (10 if before is None else None)
    statement = session.execute.call_args.args[0]
    sql, filters = _predicate(statement)
    assert "EXISTS" in sql
    assert filters == ([7, "N", "user", 7, "owner", "N"] + ([] if before is None else [before]))
    compiled = statement.compile(dialect=postgresql.dialect())
    assert "DISTINCT ON (" in str(compiled)
    assert list(compiled.params.values())[-1] == 3


@pytest.mark.parametrize("stored", [None, "Short reply", "a" * 401], ids=["absent", "short", "truncated"])
def test_question_preview_queries_only_one_active_completed_reply(session, stored):
    session.execute.return_value.first.return_value = QuestionPosition(21, 42)
    session.scalar.return_value = stored

    excerpt = repository.get_conversation_question_preview(7, "owner", 43)

    assert excerpt == ("a" * 399 + "…" if stored == "a" * 401 else stored or "")
    sql, filters = _predicate(session.execute.call_args.args[0])
    assert "EXISTS" in sql and filters == [7, "N", "user", 7, "owner", "N", 43]
    reply_query = session.scalar.call_args.args[0]
    assert _predicate(reply_query)[1] == [7, "N", "assistant", "completed", "completed", 21]
    compiled = reply_query.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    sql = " ".join(str(compiled).split())
    assert "message_content, 401)" in sql
    assert sql.endswith("message_id DESC LIMIT 1")


@pytest.mark.parametrize("question", [None, QuestionPosition(2**31 + 43, None)], ids=["missing", "legacy"])
def test_question_preview_does_not_query_a_reply_for_missing_or_unpositioned_questions(session, question):
    session.execute.return_value.first.return_value = question

    if question is None:
        with pytest.raises(ConversationNotFoundError, match="Question not found"):
            repository.get_conversation_question_preview(7, "owner", 43)
    else:
        assert repository.get_conversation_question_preview(7, "owner", 43) == ""
    session.scalar.assert_not_called()
