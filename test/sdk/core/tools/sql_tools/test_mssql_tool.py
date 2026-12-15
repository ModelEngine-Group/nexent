# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Unit tests for mssql_tool module.
"""
from unittest.mock import MagicMock, patch

import pytest

from sdk.nexent.core.tools.sql_tools.mssql_tool import MsSqlTool
from sdk.nexent.core.utils.tools_common_message import ToolCategory, ToolSign


class TestClassAttributes:
    """Test MsSqlTool class-level attributes."""

    def test_name(self):
        assert MsSqlTool.name == "mssql_database"

    def test_description_type(self):
        assert isinstance(MsSqlTool.description, str)
        assert "SQL Server" in MsSqlTool.description

    def test_description_contains_security_info(self):
        assert "DROP DATABASE" in MsSqlTool.description
        assert "WHERE" in MsSqlTool.description

    def test_description_zh_type(self):
        assert isinstance(MsSqlTool.description_zh, str)
        assert "Microsoft SQL Server" in MsSqlTool.description_zh

    def test_inputs_has_sql(self):
        assert "sql" in MsSqlTool.inputs
        assert MsSqlTool.inputs["sql"]["required"] is True

    def test_inputs_has_parameters(self):
        assert "parameters" in MsSqlTool.inputs
        assert MsSqlTool.inputs["parameters"]["nullable"] is True

    def test_inputs_has_max_rows(self):
        assert "max_rows" in MsSqlTool.inputs
        assert MsSqlTool.inputs["max_rows"]["default"] == 0

    def test_inputs_has_timeout(self):
        assert "timeout" in MsSqlTool.inputs
        assert MsSqlTool.inputs["timeout"]["default"] == 10

    def test_output_type(self):
        assert MsSqlTool.output_type == "string"

    def test_category(self):
        assert MsSqlTool.category == ToolCategory.DATABASE.value

    def test_tool_sign(self):
        assert MsSqlTool.tool_sign == ToolSign.DATABASE_OPERATION.value


class TestInit:
    """Test MsSqlTool initialization."""

    def test_db_type(self):
        tool = MsSqlTool(host="localhost", user="sa", password="pwd", database="db")
        assert tool.db_type == "mssql"

    def test_tool_name(self):
        tool = MsSqlTool(host="localhost", user="sa", password="pwd", database="db")
        assert tool.tool_name == "mssql_database"

    def test_default_port_property(self):
        tool = MsSqlTool(host="localhost", user="sa", password="pwd", database="db")
        assert tool.default_port == 1433

class TestPreprocessSql:
    """Test _preprocess_sql method."""

    def test_multiple_limits(self):
        tool = MsSqlTool(host="localhost", user="sa", password="pwd", database="db")
        sql = tool._preprocess_sql("SELECT * FROM a LIMIT 5; SELECT * FROM b LIMIT 10")
        assert sql.count("TOP") == 2


class TestConvertParamsForMssql:
    """Test _convert_params_for_mssql method."""

    def test_single_param(self):
        tool = MsSqlTool(host="localhost", user="sa", password="pwd", database="db")
        sql, params = tool._convert_params_for_mssql("SELECT * FROM users WHERE id = ?", [42])
        assert sql == "SELECT * FROM users WHERE id = @p1"
        assert params == {"@p1": 42}

class TestAddLimitClause:
    """Test _add_limit_clause method."""

    def test_removes_semicolon(self):
        tool = MsSqlTool(host="localhost", user="sa", password="pwd", database="db")
        result = tool._add_limit_clause("SELECT name FROM users;", 10)
        assert "subquery" in result

    def test_zero_rows_no_change(self):
        tool = MsSqlTool(host="localhost", user="sa", password="pwd", database="db")
        sql = "SELECT name FROM users"
        assert tool._add_limit_clause(sql, 0) == sql

class TestExecuteQuery:
    """Test _execute_query method with mocked database.

    The code calls conn.cursor() directly (no context manager), so we set
    mock_conn.cursor.return_value = mock_cursor.
    """

    @patch("sdk.nexent.core.tools.sql_tools.mssql_tool.pymssql")
    def test_execute_query_with_params(self, mock_pymssql):
        mock_cursor = MagicMock()
        mock_cursor.fetchmany.return_value = [{"id": 1, "name": "Alice"}]

        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_pymssql.connect.return_value = mock_conn

        tool = MsSqlTool(host="localhost", user="sa", password="pwd", database="db")
        rows, columns = tool._execute_query("SELECT * FROM users WHERE id = @p1", {"@p1": 1}, 10, 5)

        assert columns == ["id", "name"]
        assert rows == [[1, "Alice"]]
        mock_cursor.execute.assert_called_once()

    @patch("sdk.nexent.core.tools.sql_tools.mssql_tool.pymssql")
    def test_execute_query_closes_conn_on_exception(self, mock_pymssql):
        mock_cursor = MagicMock()
        mock_cursor.execute.side_effect = Exception("DB error")

        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_pymssql.connect.return_value = mock_conn

        tool = MsSqlTool(host="localhost", user="sa", password="pwd", database="db")
        with pytest.raises(Exception):
            tool._execute_query("SELECT * FROM users", None, 10, 5)

        mock_conn.close.assert_called()


class TestForward:
    """Test forward method."""

    @patch("sdk.nexent.core.tools.sql_tools.mssql_tool.pymssql")
    def test_forward_security_error(self, mock_pymssql):
        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = []

        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_pymssql.connect.return_value = mock_conn

        mock_observer = MagicMock()
        mock_observer.lang = "en"
        tool = MsSqlTool(host="localhost", user="sa", password="pwd", database="db", observer=mock_observer)
        result = tool.forward("DROP DATABASE production")

        import json
        data = json.loads(result)
        assert data["status"] == "error"
        assert "SQL SECURITY BLOCK" in data["message"]

    @patch("sdk.nexent.core.tools.sql_tools.mssql_tool.pymssql")
    def test_forward_update_without_where(self, mock_pymssql):
        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = []

        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_pymssql.connect.return_value = mock_conn

        mock_observer = MagicMock()
        mock_observer.lang = "en"
        tool = MsSqlTool(host="localhost", user="sa", password="pwd", database="db", observer=mock_observer)
        result = tool.forward("UPDATE users SET name = 'test'")

        import json
        data = json.loads(result)
        assert data["status"] == "error"
        assert "MISSING_WHERE" in data["message"]

    @patch("sdk.nexent.core.tools.sql_tools.mssql_tool.pymssql")
    def test_forward_with_none_max_rows(self, mock_pymssql):
        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = []

        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_pymssql.connect.return_value = mock_conn

        mock_observer = MagicMock()
        mock_observer.lang = "en"
        tool = MsSqlTool(host="localhost", user="sa", password="pwd", database="db", observer=mock_observer)
        result = tool.forward("SELECT 1", max_rows=None)

        import json
        data = json.loads(result)
        assert data["status"] == "success"

    @patch("sdk.nexent.core.tools.sql_tools.mssql_tool.pymssql")
    def test_forward_db_exception(self, mock_pymssql):
        mock_pymssql.connect.side_effect = Exception("Connection refused")

        mock_observer = MagicMock()
        mock_observer.lang = "en"
        tool = MsSqlTool(host="localhost", user="sa", password="pwd", database="db", observer=mock_observer)
        result = tool.forward("SELECT 1")

        import json
        data = json.loads(result)
        assert data["status"] == "error"
        assert "Connection refused" in data["message"]
