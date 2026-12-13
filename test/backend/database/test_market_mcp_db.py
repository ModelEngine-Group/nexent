# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Unit tests for backend/management/db/mcp/market.py
"""

from test.common.contract_stubs import install_business_constant_stubs
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../backend"))

import pytest
from unittest.mock import MagicMock, patch

# Mock consts
consts_mock = MagicMock()
consts_mock.const = MagicMock()
consts_mock.const.MINIO_ENDPOINT = "http://localhost:9000"
consts_mock.const.MINIO_ACCESS_KEY = "test_access_key"
consts_mock.const.MINIO_SECRET_KEY = "test_secret_key"
consts_mock.const.MINIO_REGION = "us-east-1"
consts_mock.const.MINIO_DEFAULT_BUCKET = "test-bucket"
consts_mock.const.POSTGRES_HOST = "localhost"
consts_mock.const.POSTGRES_USER = "test_user"
consts_mock.const.NEXENT_POSTGRES_PASSWORD = "test_password"
consts_mock.const.POSTGRES_DB = "test_db"
consts_mock.const.POSTGRES_PORT = 5432
sys.modules['consts'] = consts_mock
sys.modules['contracts.constants.environment'] = consts_mock.const
install_business_constant_stubs(consts_mock.const)

# Mock infrastructure.rdb.client
def _as_dict(obj):
    """Convert an object to a dict, handling both real objects and MagicMock."""
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj
    return {k: v for k, v in obj.__dict__.items() if not k.startswith('_')}


client_mock = MagicMock()
client_mock.get_db_session = MagicMock()
client_mock.as_dict = _as_dict
client_mock.filter_property = MagicMock(side_effect=lambda data, model: data)
sys.modules['infrastructure.rdb.client'] = client_mock
sys.modules["infrastructure.object_storage.client"] = sys.modules["infrastructure.rdb.client"]
from test.common.database_stubs import install_serialization_stub
install_serialization_stub(sys.modules["infrastructure.rdb.client"])
from test.common.database_stubs import install_serialization_stub
install_serialization_stub(sys.modules["infrastructure.rdb.client"])

# Mock Column helper for SQLAlchemy-style model comparisons
class _MockColumn:
    """Mock SQLAlchemy column supporting comparison operators."""
    __slots__ = ()
    def __eq__(self, other): return MagicMock()
    def __ne__(self, other): return MagicMock()
    def __lt__(self, other): return MagicMock()
    def __gt__(self, other): return MagicMock()
    def __le__(self, other): return MagicMock()
    def __ge__(self, other): return MagicMock()
    def __add__(self, other): return MagicMock()
    def __radd__(self, other): return MagicMock()
    def __hash__(self): return 0
    def is_(self, other): return MagicMock()
    def desc(self): return MagicMock()
    def ilike(self, key): return True
    def any(self, val): return MagicMock()


class _MockMcpMarketRecord:
    """Mock ORM model for McpMarketRecord."""

    def __init__(self, **kwargs):
        for k, v in kwargs.items():
            setattr(self, k, v)


for _col in [
    'market_id', 'mcp_name', 'tenant_id', 'user_id', 'delete_flag',
    'description', 'tags', 'transport_type', 'download_count',
    'mcp_server', 'registry_json', 'config_json', 'source',
    'created_by', 'updated_by',
    'review_status', 'submitted_by', 'source_mcp_id',
    'group_ids', 'ingroup_permission',
]:
    setattr(_MockMcpMarketRecord, _col, _MockColumn())

# Preserve real SQL expression semantics for conditional review metadata writes.
from sqlalchemy import column, DateTime, Integer, String, Text
for _name, _type in {
    "review_status": String, "submitted_user_id": String, "submitted_at": DateTime,
    "submit_description": Text, "review_comment": Text, "submission_revision": Integer,
    "published_at": DateTime,
}.items():
    setattr(_MockMcpMarketRecord, _name, column(_name, _type))

db_models_mock = MagicMock()
db_models_mock.McpMarketRecord = _MockMcpMarketRecord
sys.modules['management.db.models'] = db_models_mock

from management.db.mcp.market import get_mcp_market_records, get_mcp_market_tag_stats, create_mcp_market_record, get_mcp_market_record_by_id, check_mcp_market_name_exists, update_mcp_market_record, delete_mcp_market_record_by_id, list_mcp_market_records_by_tenant_and_user, increment_mcp_market_download_count, get_mcp_market_tag_stats_by_tenant, _apply_group_permission_filter, update_mcp_market_status, list_mcp_market_records_by_status

# Override as_dict in the module to avoid MagicProxy descriptor bug in mock 3.15.1
from management.db.mcp import market as _market_mcp_db_mod
_market_mcp_db_mod.as_dict = _as_dict


class MockQuery:
    """Fluent mock for SQLAlchemy query chains."""

    def __init__(self, return_rows=None):
        self._filter_kwargs = {}
        self._order_calls = []
        self._limit_val = None
        self._return_rows = return_rows or []

    def filter(self, *args, **kwargs):
        return self

    def filter_by(self, *args, **kwargs):
        return self

    def order_by(self, *args):
        self._order_calls.append(args)
        return self

    def limit(self, val):
        self._limit_val = val
        return self

    def all(self):
        return self._return_rows

    def first(self):
        return self._return_rows[0] if self._return_rows else None

    def update(self, values):
        # Mock — no real update needed in unit tests
        pass

    def add(self, instance):
        # Mock — no real DB add needed in unit tests
        pass

    def flush(self):
        # Mock — no real DB flush needed in unit tests
        pass

    def __getattr__(self, name):
        return self


class MockSession:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def query(self, *args):
        return self

    def add(self, instance):
        pass

    def flush(self):
        # Mock — no real DB flush needed in unit tests
        pass

    def filter(self, *args, **kwargs):
        return self

    def filter_by(self, *args, **kwargs):
        return self

    def order_by(self, *args):
        return self

    def limit(self, val):
        return self

    def all(self):
        return []

    def first(self):
        return None

    def update(self, values):
        pass

    def __getattr__(self, name):
        return lambda *args, **kwargs: self


class TestGetMcpMarketRecords:
    """Test get_mcp_market_records with cursor pagination."""

    def test_filters_deployment_before_counting_and_paging(self, monkeypatch):
        from sqlalchemy.dialects.postgresql import dialect

        monkeypatch.setattr(_MockMcpMarketRecord, "config_json", column("config_json"))
        monkeypatch.setattr(_MockMcpMarketRecord, "transport_type", column("transport_type"))
        session = MagicMock()
        query = session.query.return_value
        query.filter.return_value = query
        query.count.return_value = 0
        query.order_by.return_value.offset.return_value.limit.return_value.all.return_value = []
        monkeypatch.setattr(
            _market_mcp_db_mod, "get_db_session",
            lambda: MagicMock(__enter__=MagicMock(return_value=session)),
        )

        result = get_mcp_market_records(tenant_id="tenant-a", deployment_type="api", page=2)

        predicate = query.filter.call_args.args[0].compile(dialect=dialect())
        assert "jsonb_typeof" in str(predicate)
        assert "CASE WHEN" in str(predicate)
        assert "openapi" in predicate.params.values()
        assert {} in predicate.params.values()
        assert list(predicate.params.values())[-1] == "api"
        call_names = [item[0] for item in query.mock_calls]
        assert max(index for index, name in enumerate(call_names) if name == "filter") < call_names.index("count")
        assert result["total"] == 0

    @patch('management.db.mcp.market.get_db_session')
    def test_no_records(self, mock_session):
        session = MockSession()
        session.all = lambda: []
        session.limit = lambda x: session
        mock_session.return_value = session
        result = get_mcp_market_records(tenant_id="tid")
        assert result["count"] == 0

    @patch('management.db.mcp.market.get_db_session')
    def test_with_records(self, mock_session):
        row = MagicMock()
        row.market_id = 1
        row.mcp_name = "svc1"
        row.delete_flag = "N"

        session = MockSession()
        session.all = lambda: [row]
        session.limit = lambda x: session
        session.order_by = lambda *a: session
        mock_session.return_value = session

        result = get_mcp_market_records(tenant_id="tid")
        assert result["count"] == 1

    @patch('management.db.mcp.market.get_db_session')
    def test_cursor_pagination(self, mock_session):
        rows = []
        for i in range(5, 0, -1):
            r = MagicMock()
            r.market_id = i
            r.mcp_name = f"svc{i}"
            r.delete_flag = "N"
            rows.append(r)

        session = MockSession()
        session.all = lambda: rows
        session.limit = lambda x: MockQuery(rows[:x])
        session.order_by = lambda *a: session
        mock_session.return_value = session

        result = get_mcp_market_records(tenant_id="tid", cursor="3", limit=2)
        assert result["count"] <= 2

    @patch('management.db.mcp.market.get_db_session')
    def test_page_pagination_returns_total_and_page(self, mock_session):
        rows = []
        for market_id in (4, 3):
            row = MagicMock()
            row.market_id = market_id
            row.mcp_name = f"svc{market_id}"
            row.delete_flag = "N"
            rows.append(row)

        query = MockQuery(rows)
        query.count = lambda: 5
        query.offset = lambda value: query
        session = MockSession()
        session.query = lambda *args: query
        mock_session.return_value = session

        result = get_mcp_market_records(tenant_id="tid", page=2, limit=2)

        assert result["count"] == 2
        assert result["total"] == 5
        assert result["page"] == 2


class TestCreateMcpMarketRecord:
    """Test create_mcp_market_record."""

    @patch('management.db.mcp.market.get_db_session')
    @patch('management.db.mcp.market.filter_property', side_effect=lambda d, m: d)
    def test_create(self, mock_filter, mock_get_session):
        session = MockSession()
        session.add = MagicMock(side_effect=lambda obj: setattr(obj, 'market_id', 42))
        session.flush = MagicMock()
        session.query = MagicMock(return_value=MockSession())
        mock_get_session.return_value = session

        result = create_mcp_market_record(
            mcp_data={"mcp_name": "svc1"},
            tenant_id="tid", user_id="uid",
        )
        assert result == 42


class TestGetMcpMarketRecordById:
    """Test get_mcp_market_record_by_id."""

    @patch('management.db.mcp.market.get_db_session')
    def test_found(self, mock_session):
        row = MagicMock()
        row.market_id = 1
        row.mcp_name = "svc1"
        row.delete_flag = "N"

        session = MockSession()
        session.first = lambda: row
        mock_session.return_value = session

        result = get_mcp_market_record_by_id(1)
        assert result is not None
        assert result.get("market_id") == 1

    @patch('management.db.mcp.market.get_db_session')
    def test_not_found(self, mock_session):
        session = MockSession()
        session.first = lambda: None
        mock_session.return_value = session

        result = get_mcp_market_record_by_id(999)
        assert result is None


class TestCheckMcpMarketNameExists:
    """Test check_mcp_market_name_exists."""

    @patch('management.db.mcp.market.get_db_session')
    def test_name_exists(self, mock_session):
        session = MockSession()
        session.first = lambda: MagicMock()
        mock_session.return_value = session

        assert check_mcp_market_name_exists("existing", "tid") is True

    @patch('management.db.mcp.market.get_db_session')
    def test_name_not_exists(self, mock_session):
        session = MockSession()
        session.first = lambda: None
        mock_session.return_value = session

        assert check_mcp_market_name_exists("new", "tid") is False


class TestUpdateMcpMarketRecord:
    """Test update_mcp_market_record."""

    @patch('management.db.mcp.market.get_db_session')
    def test_update_partial_fields(self, mock_session):
        session = MockSession()
        session.update = MagicMock()
        mock_session.return_value = session

        update_mcp_market_record(
            market_id=1, user_id="uid",
            mcp_name="new-name", description="new-desc",
        )

    @patch('management.db.mcp.market.get_db_session')
    def test_update_all_fields(self, mock_session):
        session = MockSession()
        session.update = MagicMock()
        mock_session.return_value = session

        update_mcp_market_record(
            market_id=1, user_id="uid",
            mcp_name="n", description="d", tags=["a"],
            registry_json={"key": "v"}, mcp_server="http://srv",
            config_json={"cfg": "val"}, transport_type="url",
        )

    @patch('management.db.mcp.market.get_db_session')
    def test_update_with_shared_fields(self, mock_session):
        """Test update_mcp_market_record with shared_fields."""
        session = MockSession()
        session.update = MagicMock()
        mock_session.return_value = session

        update_mcp_market_record(
            market_id=1, user_id="uid",
            shared_fields={"serverUrl": True, "authorizationToken": False},
        )

    @patch('management.db.mcp.market.get_db_session')
    def test_update_with_group_permissions(self, mock_session):
        """Test update_mcp_market_record with group_ids and ingroup_permission."""
        session = MockSession()
        session.update = MagicMock()
        mock_session.return_value = session

        update_mcp_market_record(
            market_id=1, user_id="uid",
            group_ids="2,4",
            ingroup_permission="EDIT",
        )

    @patch('management.db.mcp.market.get_db_session')
    def test_update_with_content(self, mock_session):
        """Test update_mcp_market_record persists listing content/note."""
        session = MockSession()
        session.update = MagicMock()
        mock_session.return_value = session

        update_mcp_market_record(
            market_id=1, user_id="uid",
            content="please review this listing",
        )
        update_fields = session.update.call_args[0][0]
        assert update_fields["content"] == "please review this listing"


class TestApplyGroupPermissionFilter:
    """Test _apply_group_permission_filter directly with mocked or_."""

    @patch('management.db.mcp.market.or_')
    def test_without_user_groups(self, mock_or):
        """_apply_group_permission_filter should build 3 conditions when user_group_ids is empty."""
        from management.db.mcp.market import _apply_group_permission_filter
        query = MagicMock()
        result = _apply_group_permission_filter(query, "uid", [])
        # filter should be called once with or_ result
        assert query.filter.called

    @patch('management.db.mcp.market.or_')
    def test_with_user_groups(self, mock_or):
        """_apply_group_permission_filter should handle user_group_ids provided."""
        from management.db.mcp.market import _apply_group_permission_filter
        query = MagicMock()
        result = _apply_group_permission_filter(query, "uid", [2, 4])
        assert query.filter.called

    def test_without_user_id_skipped(self):
        """get_mcp_market_records should skip filter when user_id is None."""
        from management.db.mcp.market import get_mcp_market_records
        with patch('management.db.mcp.market.get_db_session') as mock_session:
            session = MockSession()
            mock_session.return_value = session
            result = get_mcp_market_records(tenant_id="tid")
            assert result is not None

    @patch('management.db.mcp.market.or_')
    def test_with_user_id_and_groups(self, mock_or):
        """get_mcp_market_records should apply filter when user_id and user_group_ids provided."""
        from management.db.mcp.market import get_mcp_market_records
        with patch('management.db.mcp.market.get_db_session') as mock_session:
            session = MockSession()
            mock_session.return_value = session
            result = get_mcp_market_records(
                tenant_id="tid", user_id="uid", user_group_ids=[2, 4],
            )
            assert result is not None


class TestDeleteMcpMarketRecord:
    """Test delete_mcp_market_record_by_id (soft delete)."""

    @patch('management.db.mcp.market.get_db_session')
    def test_soft_delete(self, mock_session):
        session = MockSession()
        session.update = MagicMock()
        mock_session.return_value = session

        delete_mcp_market_record_by_id(market_id=1, user_id="uid")


class TestListMcpMarketRecordsByTenantAndUser:
    """Test list_mcp_market_records_by_tenant_and_user."""

    @patch('management.db.mcp.market.get_db_session')
    def test_list(self, mock_session):
        row = MagicMock()
        row.market_id = 1
        row.tenant_id = "tid"
        row.user_id = "uid"
        session = MockSession()
        session.all = lambda: [row]
        session.order_by = lambda *a: session
        mock_session.return_value = session

        result = list_mcp_market_records_by_tenant_and_user("tid", "uid")
        assert len(result) == 1

    @patch('management.db.mcp.market.get_db_session')
    def test_empty(self, mock_session):
        session = MockSession()
        session.all = lambda: []
        session.order_by = lambda *a: session
        mock_session.return_value = session

        result = list_mcp_market_records_by_tenant_and_user("tid", "uid")
        assert len(result) == 0


class TestIncrementMcpMarketDownloadCount:
    """Test increment_mcp_market_download_count."""

    @patch('management.db.mcp.market.get_db_session')
    def test_increment(self, mock_session):
        session = MockSession()
        session.update = MagicMock()
        mock_session.return_value = session

        increment_mcp_market_download_count(1)


class TestGetMcpMarketTagStats:
    """Test get_mcp_market_tag_stats."""

    @patch('management.db.mcp.market.get_db_session')
    def test_tag_stats(self, mock_session):
        row = MagicMock()
        row.tag = "python"
        row.count = 5
        session = MockSession()
        session.all = lambda: [row]
        mock_session.return_value = session

        result = get_mcp_market_tag_stats()
        assert len(result) == 1
        assert result[0]["tag"] == "python"

    @patch('management.db.mcp.market.get_db_session')
    def test_tag_stats_empty(self, mock_session):
        session = MockSession()
        session.all = lambda: []
        mock_session.return_value = session

        result = get_mcp_market_tag_stats()
        assert len(result) == 0


class TestGetMcpMarketTagStatsByTenant:
    """Test get_mcp_market_tag_stats_by_tenant."""

    @patch('management.db.mcp.market.get_db_session')
    def test_tag_stats_scoped(self, mock_session):
        row = MagicMock()
        row.tag = "python"
        row.count = 3
        session = MockSession()
        session.all = lambda: [row]
        mock_session.return_value = session

        result = get_mcp_market_tag_stats_by_tenant("tid")
        assert len(result) == 1


class TestUpdateMcpMarketStatus:
    """Test update_mcp_market_status."""

    @patch('management.db.mcp.market.get_db_session')
    def test_update_status_only(self, mock_session):
        session = MockSession()
        session.update = MagicMock()
        session.first = lambda: MagicMock()
        mock_session.return_value = session

        update_mcp_market_status(
            market_id=1, user_id="uid", review_status="shared",
        )

    @patch('management.db.mcp.market.get_db_session')
    def test_update_status_with_submitter(self, mock_session):
        session = MockSession()
        session.update = MagicMock()
        session.first = lambda: MagicMock()
        mock_session.return_value = session

        update_mcp_market_status(
            market_id=1, user_id="uid", review_status="pending_review",
            submitted_by="user@example.com",
        )

    @patch('management.db.mcp.market.get_db_session')
    def test_update_status_with_content(self, mock_session):
        session = MockSession()
        session.update = MagicMock()
        session.first = lambda: MagicMock()
        mock_session.return_value = session

        update_mcp_market_status(
            market_id=1, user_id="uid", review_status="rejected",
            content="needs more documentation",
        )
        update_fields = session.update.call_args[0][0]
        assert update_fields["content"] == "needs more documentation"
        assert update_fields["review_status"] == "rejected"


class TestListMcpMarketRecordsByStatus:
    """Test list_mcp_market_records_by_status."""

    @patch('management.db.mcp.market.get_db_session')
    def test_empty(self, mock_session):
        session = MockSession()
        session.all = lambda: []
        session.limit = lambda x: session
        mock_session.return_value = session

        result = list_mcp_market_records_by_status(review_status="pending_review")
        assert result["count"] == 0

    @patch('management.db.mcp.market.get_db_session')
    def test_with_records(self, mock_session):
        row = MagicMock()
        row.market_id = 1
        row.mcp_name = "svc1"
        row.delete_flag = "N"
        row.review_status = "pending_review"
        row.transport_type = "url"
        row.tags = ["test"]

        session = MockSession()
        session.all = lambda: [row]
        session.limit = lambda x: session
        session.order_by = lambda *a: session
        mock_session.return_value = session

        result = list_mcp_market_records_by_status(
            tenant_id="tid", review_status="pending_review",
        )
        assert result["count"] == 1

    @patch('management.db.mcp.market.get_db_session')
    def test_cursor_pagination(self, mock_session):
        rows = [MagicMock() for i in range(3)]
        for i, r in enumerate(rows, start=1):
            r.market_id = i
            r.mcp_name = f"svc{i}"
            r.delete_flag = "N"

        def all_fn():
            return rows

        def limit_fn(val):
            q = MockQuery(rows[:val])
            q.all = lambda: rows[:val]
            return q

        session = MockSession()
        session.all = all_fn
        session.limit = limit_fn
        session.order_by = lambda *a: session
        mock_session.return_value = session

        result = list_mcp_market_records_by_status(
            review_status="pending_review", cursor="2", limit=2,
        )

    @patch('management.db.mcp.market.get_db_session')
    def test_filter_by_transport(self, mock_session):
        row = MagicMock()
        row.market_id = 1
        row.mcp_name = "svc1"
        row.delete_flag = "N"
        row.review_status = "shared"
        row.transport_type = "container"
        row.tags = ["ai"]

        session = MockSession()
        session.all = lambda: [row]
        session.limit = lambda x: session
        session.order_by = lambda *a: session
        mock_session.return_value = session

        result = list_mcp_market_records_by_status(
            review_status="shared", transport_type="container",
        )
        assert result["count"] == 1

    @patch('management.db.mcp.market.get_db_session')
    def test_filter_by_search(self, mock_session):
        row = MagicMock()
        row.market_id = 1
        row.mcp_name = "my-service"
        row.delete_flag = "N"
        row.review_status = "shared"
        row.transport_type = "url"
        row.tags = ["python"]

        session = MockSession()
        session.all = lambda: [row]
        session.limit = lambda x: session
        session.order_by = lambda *a: session
        mock_session.return_value = session

        result = list_mcp_market_records_by_status(
            review_status="shared", search="my-service",
        )
        assert result["count"] == 1

    @patch('management.db.mcp.market.get_db_session')
    def test_filter_by_tag(self, mock_session):
        row = MagicMock()
        row.market_id = 1
        row.mcp_name = "svc1"
        row.delete_flag = "N"
        row.review_status = "shared"
        row.transport_type = "url"
        row.tags = ["python"]

        session = MockSession()
        session.all = lambda: [row]
        session.limit = lambda x: session
        session.order_by = lambda *a: session
        mock_session.return_value = session

        result = list_mcp_market_records_by_status(
            review_status="shared", tag="python",
        )
        assert result["count"] == 1

    @patch('management.db.mcp.market.get_db_session')
    def test_invalid_cursor(self, mock_session):
        row = MagicMock()
        row.market_id = 1
        row.mcp_name = "svc1"
        row.delete_flag = "N"

        session = MockSession()
        session.all = lambda: [row]
        session.limit = lambda x: session
        session.order_by = lambda *a: session
        mock_session.return_value = session

        result = list_mcp_market_records_by_status(
            review_status="shared", cursor="invalid",
        )
        assert result["count"] == 1
