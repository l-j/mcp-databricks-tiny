from __future__ import annotations

import pytest

import databricks_mcp_server as server


class DummyCursor:
    def __init__(self, description=None, rows=None):
        self.description = description or []
        self._rows = rows or []
        self.executed = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, query: str) -> None:
        self.executed.append(query)

    def fetchmany(self, max_rows: int):
        return self._rows[:max_rows]

    def fetchone(self):
        return self._rows[0] if self._rows else None


class DummyConnection:
    def __init__(self, cursor: DummyCursor):
        self._cursor = cursor

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def cursor(self) -> DummyCursor:
        return self._cursor


def test_validate_identifier_rejects_statement_shaped_input() -> None:
    with pytest.raises(ValueError, match="simple identifier"):
        server._validate_identifier("main; DROP TABLE x", "catalog/db")


def test_validate_full_name_requires_exactly_three_parts() -> None:
    with pytest.raises(ValueError, match="exactly catalog.schema.table"):
        server._validate_full_name("prod_unum.external")


def test_run_query_readonly_blocks_write_keyword() -> None:
    with pytest.raises(ValueError, match="non-read-only keyword"):
        server.run_query_readonly("SELECT 1; DROP TABLE foo")


def test_list_schemas_rejects_invalid_catalog_before_connect(monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected_connect():
        raise AssertionError("_connect() should not be called for invalid identifiers")

    monkeypatch.setattr(server, "_connect", unexpected_connect)

    with pytest.raises(ValueError, match="simple identifier"):
        server.list_schemas("main --")


def test_list_tables_executes_expected_query(monkeypatch: pytest.MonkeyPatch) -> None:
    cursor = DummyCursor(description=[("database",), ("tableName",), ("isTemporary",)], rows=[])

    def fake_connect():
        return DummyConnection(cursor)

    monkeypatch.setattr(server, "_connect", fake_connect)

    server.list_tables("prod_unum", "external")

    assert cursor.executed == ["SHOW TABLES IN prod_unum.external"]


def test_describe_table_rejects_comment_suffix(monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected_connect():
        raise AssertionError("_connect() should not be called for invalid identifiers")

    monkeypatch.setattr(server, "_connect", unexpected_connect)

    with pytest.raises(ValueError, match="simple identifier"):
        server.describe_table("prod_unum.external.events_vw --")


def test_cap_rows_uses_hard_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "DEFAULT_MAX_ROWS", 100)
    monkeypatch.setattr(server, "HARD_MAX_ROWS", 250)

    assert server._cap_rows(9999) == 250


def test_healthcheck_reports_config_warnings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "CONFIG_WARNINGS", ["Invalid integer for DBX_DEFAULT_MAX_ROWS"])
    monkeypatch.setattr(server, "_WARMUP_INFLIGHT", False)
    monkeypatch.setattr(server, "_WARMUP_LAST_OK", None)
    monkeypatch.setattr(server, "_WARMUP_LAST_ERROR", None)

    result = server.healthcheck(probe=False)

    assert result["config_warnings"] == ["Invalid integer for DBX_DEFAULT_MAX_ROWS"]


def test_connect_uses_access_token_when_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABRICKS_SERVER_HOSTNAME", "adb-1.1.azuredatabricks.net")
    monkeypatch.setenv("DATABRICKS_HTTP_PATH", "/sql/1.0/warehouses/abc")
    monkeypatch.setenv("DATABRICKS_TOKEN", "tok")
    captured = {}
    monkeypatch.setattr(server.sql, "connect", lambda **kw: captured.update(kw))

    server._connect()

    assert captured["access_token"] == "tok"
    assert "credentials_provider" not in captured


def test_connect_uses_sdk_config_without_token(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeConfig:
        host = "https://adb-2.2.azuredatabricks.net"

        def authenticate(self):
            return {"Authorization": "Bearer cli"}

    monkeypatch.delenv("DATABRICKS_TOKEN", raising=False)
    monkeypatch.delenv("DATABRICKS_SERVER_HOSTNAME", raising=False)
    monkeypatch.setenv("DATABRICKS_HTTP_PATH", "/sql/1.0/warehouses/abc")
    monkeypatch.setattr(server, "_sdk_config", lambda: FakeConfig())
    captured = {}
    monkeypatch.setattr(server.sql, "connect", lambda **kw: captured.update(kw))

    server._connect()

    assert captured["server_hostname"] == "adb-2.2.azuredatabricks.net"
    assert captured["credentials_provider"]()() == {"Authorization": "Bearer cli"}
