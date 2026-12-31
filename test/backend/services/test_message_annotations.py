# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Structured reply annotations: contracts, persistence and history merging."""

import importlib
import json
from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest

from infrastructure.rdb import conversation_message_write
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from contracts.conversation.messages import (
    ANNOTATION_COMMENT_MAX_CHARS,
    ANNOTATION_MAX_COUNT,
    ANNOTATION_QUOTED_TEXT_MAX_CHARS,
    ANNOTATION_SOURCE_EXCERPT_MAX_CHARS,
    format_annotations_for_llm,
    normalize_message_annotations,
    parse_message_annotation_unit,
)

ANNOTATION = {
    'quoted_text': 'quoted reply text',
    'comment': 'note',
    'source_excerpt': 'reply intro',
}

LEGACY_ANNOTATION = dict(ANNOTATION, context_before='Redis shares the cache.', context_after='Consider expiration.')


def test_normalize_validates_trims_and_drops_unusable_entries():
    annotations = normalize_message_annotations([
        ANNOTATION,
        {'quoted_text': '   '},
        {'quoted_text': ''},
        {'comment': 'no quote'},
        'not-a-dict',
        {'quoted_text': 'keep', 'comment': '   ', 'source_excerpt': '  '},
    ])

    assert annotations is not None
    assert [item.quoted_text for item in annotations] == [
        'quoted reply text', 'keep',
    ]
    assert annotations[1].comment is None
    assert annotations[1].source_excerpt is None


@pytest.mark.parametrize('raw', [None, 'text', {}, 42])
def test_normalize_rejects_non_list_payloads(raw):
    assert normalize_message_annotations(raw) is None


def test_normalize_returns_none_when_nothing_usable_remains():
    assert normalize_message_annotations([{'quoted_text': ' '}]) is None


def test_normalize_applies_defensive_caps():
    oversized = {
        'quoted_text': 'q' * (ANNOTATION_QUOTED_TEXT_MAX_CHARS + 10),
        'comment': 'c' * (ANNOTATION_COMMENT_MAX_CHARS + 10),
        'source_excerpt': 's' * (ANNOTATION_SOURCE_EXCERPT_MAX_CHARS + 10),
    }

    truncated = normalize_message_annotations([oversized])

    assert truncated is not None
    assert len(truncated[0].quoted_text) == ANNOTATION_QUOTED_TEXT_MAX_CHARS
    assert len(truncated[0].comment) == ANNOTATION_COMMENT_MAX_CHARS
    assert len(truncated[0].source_excerpt) == ANNOTATION_SOURCE_EXCERPT_MAX_CHARS

    many = [dict(oversized, quoted_text=f'quote {index}')
            for index in range(ANNOTATION_MAX_COUNT + 3)]
    capped = normalize_message_annotations(many)

    assert capped is not None
    assert len(capped) == ANNOTATION_MAX_COUNT


def test_format_without_annotations_returns_text_unchanged():
    assert format_annotations_for_llm('why stop?', None) == 'why stop?'
    assert format_annotations_for_llm('why stop?', []) == 'why stop?'


def test_legacy_context_is_ignored_even_when_malformed():
    normalized = normalize_message_annotations([{
        'quoted_text': 'selected',
        'context_before': 'x' * 250 + ' nearest',
        'context_after': 'nearest ' + 'y' * 250,
    }])
    assert normalized[0].model_dump() == {'quoted_text': 'selected', 'comment': None, 'source_excerpt': None}
    malformed = normalize_message_annotations([{'quoted_text': 'q', 'context_before': {}, 'context_after': 42}])
    assert malformed[0].quoted_text == 'q'
    legacy = normalize_message_annotations([{'quoted_text': 'legacy', 'source_excerpt': 'intro'}])
    assert 'context_before' not in legacy[0].model_dump()
    assert format_annotations_for_llm('', legacy) == '1. Quote:\n> legacy'


def test_format_ignores_legacy_context_and_keeps_source_label_ui_only():
    merged = format_annotations_for_llm('why?', normalize_message_annotations([LEGACY_ANNOTATION]))
    assert merged == (
        '1. Quote:\n> quoted reply text\n'
        'Comment: note\n\n---\n\nwhy?'
    )
    assert 'reply intro' not in merged


def test_format_merges_blocks_comment_and_source_into_user_text():
    annotations = normalize_message_annotations([
        {'quoted_text': 'line one\nline two', 'comment': 'skip this',
         'source_excerpt': 'reply intro'},
    ])

    merged = format_annotations_for_llm('why stop?', annotations)

    assert merged == ('1. Quote:\n'
                      '> line one\n> line two\n'
                      'Comment: skip this\n\n---\n\nwhy stop?')


def test_format_joins_multiple_blocks_and_skips_empty_fields():
    annotations = normalize_message_annotations([
        {'quoted_text': 'first', 'comment': 'note'},
        {'quoted_text': 'second'},
    ])

    merged = format_annotations_for_llm('follow-up', annotations)

    assert merged == ('1. Quote:\n> first\nComment: note\n\n'
                      '2. Quote:\n> second\n\n---\n\nfollow-up')


def test_format_annotation_only_send_keeps_blocks_without_separator():
    annotations = normalize_message_annotations([{'quoted_text': 'only quote'}])

    assert format_annotations_for_llm('', annotations) == '1. Quote:\n> only quote'


def test_parse_unit_round_trips_and_rejects_invalid_payloads():
    annotations = normalize_message_annotations([ANNOTATION])
    payload = json.dumps([item.model_dump(mode='json') for item in annotations])

    parsed = parse_message_annotation_unit(payload)
    assert parsed is not None and len(parsed) == 1
    assert parsed[0].quoted_text == 'quoted reply text'

    assert parse_message_annotation_unit(None) is None
    assert parse_message_annotation_unit('{malformed') is None
    assert parse_message_annotation_unit(json.dumps([{'quoted_text': ''}])) is None


def test_parse_legacy_units_never_restores_context_to_model_input():
    parsed = parse_message_annotation_unit(json.dumps([LEGACY_ANNOTATION]))
    assert parsed[0].model_dump() == ANNOTATION
    assert format_annotations_for_llm('', parsed) == '1. Quote:\n> quoted reply text\nComment: note'


def test_agent_request_retains_structured_annotations():
    from contracts.agent.requests import AgentRequest
    request = AgentRequest(query='why stop?', conversation_id=1, annotations=[ANNOTATION])

    assert request.annotations[0].comment == 'note'
    dumped = request.model_dump()
    assert dumped['annotations'][0]['source_excerpt'] == 'reply intro'


def test_service_passes_annotations_to_atomic_message_save(monkeypatch):
    from contracts.agent.requests import AgentRequest
    from management.services.conversation import service

    captured = []
    monkeypatch.setattr(
        service, 'append_conversation_user_message',
        lambda conversation_id, content, files, user_id, **kwargs: (
            captured.append({'content': content, **kwargs}) or (20, 0)
        ),
    )
    request = AgentRequest(query='why stop?', conversation_id=1, history=[], edited_from_message_id=10,
                           annotations=[ANNOTATION, {'quoted_text': ' '}])
    service.save_conversation_user(request, 'owner', 'tenant')

    assert captured[0]['content'] == 'why stop?'
    assert captured[0]['edited_from_message_id'] == 10
    # The unusable second entry is dropped by normalization.
    assert [item.model_dump(mode='json') for item in captured[0]['annotations']] == [ANNOTATION]
    assert request._runtime_user_message_id == 20
    assert request._runtime_user_message_index == 0


def test_history_returns_annotations_without_replacing_readable_text(monkeypatch):
    from management.services.conversation import service

    annotations = normalize_message_annotations([ANNOTATION])
    payload = json.dumps([item.model_dump(mode='json') for item in annotations])
    record = {'message_id': 20, 'message_index': 2, 'role': 'user',
              'message_content': 'why stop?', 'status': 'completed',
              'units': [
                  {'unit_type': 'message_annotations', 'unit_content': payload},
                  {'unit_type': 'message_annotations', 'unit_content': '{bad'},
              ],
              'minio_files': []}
    history = {'conversation_id': 1, 'create_time': 0, 'message_records': [record],
               'search_records': [], 'image_records': []}
    monkeypatch.setattr(service, 'get_conversation_history', lambda *args: history)

    item = service.get_conversation_history_service(1, 'owner')[0]['message'][0]

    assert item['message'] == 'why stop?'
    assert item['annotations'] == [ANNOTATION]


@pytest.fixture
def message_db(monkeypatch):
    monkeypatch.setattr(
        'nexent.storage.storage_client_factory.create_storage_client_from_config',
        lambda *_: MagicMock(),
    )
    module = importlib.import_module('management.db.conversation.repository')
    engine = create_engine('sqlite://', poolclass=StaticPool)
    with engine.begin() as connection:
        connection.exec_driver_sql("ATTACH DATABASE ':memory:' AS nexent")
        connection.exec_driver_sql(
            'CREATE TABLE nexent.conversation_record_t '
            '(conversation_id INTEGER PRIMARY KEY, created_by TEXT, delete_flag TEXT)')
        connection.exec_driver_sql(
            'CREATE TABLE nexent.conversation_message_t '
            '(message_id INTEGER PRIMARY KEY, conversation_id INTEGER, message_index INTEGER, '
            'message_role TEXT, message_source TEXT, message_content TEXT, minio_files TEXT, '
            'opinion_flag TEXT, status TEXT, delete_flag TEXT, created_by TEXT, updated_by TEXT, '
            'create_time DATETIME, update_time DATETIME)')
        connection.exec_driver_sql(
            'CREATE TABLE nexent.conversation_message_unit_t '
            '(unit_id INTEGER PRIMARY KEY, conversation_id INTEGER, message_id INTEGER, '
            'unit_index INTEGER, unit_type TEXT, unit_content TEXT, unit_status TEXT, '
            'tool_call_id TEXT, invocation_id TEXT, '
            'delete_flag TEXT, created_by TEXT, updated_by TEXT, create_time DATETIME, '
            'update_time DATETIME)')
        connection.exec_driver_sql("INSERT INTO nexent.conversation_record_t VALUES (1, 'owner', 'N')")

    monkeypatch.setattr(module, 'get_db_session',
                        _session_factory(engine))
    monkeypatch.setattr(module, '_get_user_tenant', lambda _: {'tenant_id': 'tenant'})
    monkeypatch.setattr(conversation_message_write, 'enforce_conversation_turn_limit', lambda **kwargs: None)
    monkeypatch.setattr(conversation_message_write, 'touch_conversation_activity', lambda *args: None)

    def insert_message(message_id, index, role, content, status='completed', deleted='N'):
        with engine.begin() as connection:
            connection.execute(text(
                'INSERT INTO nexent.conversation_message_t '
                '(message_id, conversation_id, message_index, message_role, '
                'message_content, status, delete_flag) '
                'VALUES (:id, 1, :idx, :role, :body, :status, :deleted)'),
                {'id': message_id, 'idx': index, 'role': role, 'body': content,
                 'status': status, 'deleted': deleted})

    def insert_unit(unit_id, message_id, unit_type, content, status='completed', deleted='N'):
        with engine.begin() as connection:
            connection.execute(text(
                'INSERT INTO nexent.conversation_message_unit_t '
                '(unit_id, message_id, conversation_id, unit_index, unit_type, '
                'unit_content, unit_status, delete_flag) '
                'VALUES (:id, :mid, 1, :idx, :kind, :body, :status, :deleted)'),
                {'id': unit_id, 'mid': message_id, 'idx': unit_id, 'kind': unit_type,
                 'body': content, 'status': status, 'deleted': deleted})

    yield module, insert_message, insert_unit, engine
    engine.dispose()


def _session_factory(engine):
    @contextmanager
    def session():
        with Session(engine) as current, current.begin():
            yield current

    return session



def test_reserved_turn_persists_annotations_in_the_same_transaction(message_db, monkeypatch):
    module, _, _, engine = message_db
    monkeypatch.setattr(module, '_lock_conversation_limit_scope', lambda *args: None)
    message_id, index = module.append_conversation_user_message(
        1, 'why stop?', [], 'owner', annotations=normalize_message_annotations([ANNOTATION]),
    )
    assert index == 0
    with Session(engine) as session:
        row = session.execute(text(
            'SELECT message_content FROM nexent.conversation_message_t WHERE message_id = :id'
        ), {'id': message_id}).one()
        unit = session.execute(text(
            'SELECT unit_content FROM nexent.conversation_message_unit_t '
            'WHERE message_id = :id AND unit_type = :kind'
        ), {'id': message_id, 'kind': 'message_annotations'}).one()
    assert row.message_content == 'why stop?'
    assert json.loads(unit.unit_content) == [ANNOTATION]


@pytest.mark.parametrize('annotations', [None, []])
def test_reserved_turn_without_annotations_has_no_structured_unit(message_db, monkeypatch, annotations):
    module, _, _, engine = message_db
    monkeypatch.setattr(module, '_lock_conversation_limit_scope', lambda *args: None)
    message_id, _ = module.append_conversation_user_message(1, 'plain', [], 'owner', annotations=annotations)
    with Session(engine) as session:
        assert session.scalar(text(
            'SELECT count(*) FROM nexent.conversation_message_unit_t WHERE message_id = :id'
        ), {'id': message_id}) == 0


def test_reserved_turn_rejects_another_owner_before_annotation_write(message_db, monkeypatch):
    module, _, _, engine = message_db
    monkeypatch.setattr(module, '_lock_conversation_limit_scope', lambda *args: None)
    with pytest.raises(module.ConversationNotFoundError):
        module.append_conversation_user_message(1, 'forged', [], 'other', annotations=[ANNOTATION])
    with Session(engine) as session:
        assert session.scalar(text('SELECT count(*) FROM nexent.conversation_message_unit_t')) == 0


def test_create_message_persists_annotations_as_structured_unit(message_db):
    module, _, _, engine = message_db

    message_id = module.create_conversation_message({
        'conversation_id': 1, 'message_idx': 0, 'role': 'user',
        'content': 'why stop?', 'annotations': [ANNOTATION],
    }, 'owner')

    with engine.begin() as connection:
        rows = connection.execute(text(
            'SELECT unit_type, unit_content FROM nexent.conversation_message_unit_t '
            'WHERE message_id = :mid'), {'mid': message_id}).fetchall()
    assert len(rows) == 1
    assert rows[0][0] == 'message_annotations'
    assert json.loads(rows[0][1]) == [ANNOTATION]


def test_create_message_skips_annotation_unit_for_assistant_rows(message_db):
    module, _, _, engine = message_db

    message_id = module.create_conversation_message({
        'conversation_id': 1, 'message_idx': 1, 'role': 'assistant',
        'content': 'answer', 'annotations': [ANNOTATION],
    }, 'owner')

    with engine.begin() as connection:
        count = connection.execute(text(
            'SELECT COUNT(*) FROM nexent.conversation_message_unit_t '
            'WHERE message_id = :mid'), {'mid': message_id}).scalar()
    assert count == 0


def test_historical_turns_merge_annotations_into_model_facing_text(message_db):
    module, insert_message, insert_unit, _ = message_db
    annotations = normalize_message_annotations([ANNOTATION])
    payload = json.dumps([item.model_dump(mode='json') for item in annotations])

    insert_message(1, 0, 'user', 'why stop?')
    insert_message(2, 1, 'assistant', 'because of the quota')
    insert_unit(1, 1, 'message_annotations', payload)
    insert_message(3, 2, 'user', 'then raise it')

    turns = module.get_historical_context(1, 3, 'owner', 'tenant')['conversation_turns']

    assert len(turns) == 1
    assert turns[0]['user_message'] == (
        '1. Quote:\n'
        '> quoted reply text\n'
        'Comment: note\n\n---\n\nwhy stop?'
    )
    assert turns[0]['assistant_final_answer'] == 'because of the quota'


def test_historical_turns_ignore_deleted_annotation_units(message_db):
    module, insert_message, insert_unit, _ = message_db
    insert_message(1, 0, 'user', 'why stop?')
    insert_message(2, 1, 'assistant', 'because of the quota')
    insert_unit(1, 1, 'message_annotations', json.dumps([ANNOTATION]), deleted='Y')
    insert_message(3, 2, 'user', 'then raise it')

    turns = module.get_historical_context(1, 3, 'owner', 'tenant')['conversation_turns']

    assert turns[0]['user_message'] == 'why stop?'


@pytest.mark.parametrize("payload", ["{bad", None, "true", "0", "-1", '"17"'])
def test_history_ignores_invalid_edit_origin_without_losing_question(monkeypatch, payload):
    from management.services.conversation import service

    record = {
        "message_id": 20, "message_index": 2, "role": "user", "message_content": "updated",
        "status": "completed", "minio_files": [],
        "units": [{"unit_type": "message_edit_origin", "unit_content": payload}],
    }
    history = {"conversation_id": 1, "create_time": 0, "message_records": [record],
               "search_records": [], "image_records": []}
    monkeypatch.setattr(service, "get_conversation_history", lambda *args: history)

    item = service.get_conversation_history_service(1, "owner")[0]["message"][0]

    assert item["message"] == "updated"
    assert "edited_from_message_id" not in item


def test_edit_origin_round_trip_and_invalid_target(message_db, monkeypatch):
    from management.services.conversation import service

    module, _, _, engine = message_db
    monkeypatch.setattr(module, '_lock_conversation_limit_scope', lambda *args: None)
    original, _ = module.append_conversation_user_message(1, 'hello', [], 'owner')
    edited, index = module.append_conversation_user_message(
        1, 'how are you?', [], 'owner', edited_from_message_id=original,
    )
    with Session(engine) as session:
        units = session.execute(text(
            'SELECT unit_type, unit_content FROM nexent.conversation_message_unit_t WHERE message_id = :id'
        ), {'id': edited}).mappings().all()
    record = {'message_id': edited, 'message_index': index, 'role': 'user',
              'message_content': 'how are you?', 'status': 'completed', 'units': units, 'minio_files': []}
    history = {'conversation_id': 1, 'create_time': 0, 'message_records': [record],
               'search_records': [], 'image_records': []}
    monkeypatch.setattr(service, 'get_conversation_history', lambda *args: history)
    item = service.get_conversation_history_service(1, 'owner')[0]['message'][0]
    assert item['edited_from_message_id'] == original
    assert item['message'] == 'how are you?'
    with pytest.raises(conversation_message_write.AppException):
        module.append_conversation_user_message(1, 'bad', [], 'owner', edited_from_message_id=999)


@pytest.mark.parametrize('params', [
    {}, {'conversation_id': 1, 'retry_user_message_id': 1}, {'conversation_id': 1, 'resume_message_id': 2},
])
def test_edit_requires_a_new_turn_in_an_existing_conversation(params):
    from contracts.agent.requests import AgentRequest

    with pytest.raises(ValueError, match='Editing requires'):
        AgentRequest(query='edited', edited_from_message_id=1, **params)
