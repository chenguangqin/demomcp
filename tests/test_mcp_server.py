from __future__ import annotations

import pytest

from mcp_server import DataStore, validate_read_only_sql


@pytest.fixture
def store(tmp_path):
    datasets_dir = tmp_path / "datasets"
    datasets_dir.mkdir()
    (datasets_dir / "orders.csv").write_text(
        "order_id,region,amount\n"
        "1,east,10\n"
        "2,west,20\n"
        "3,east,30\n"
    )
    return DataStore(datasets_dir)


def test_discovers_and_describes_tables(store):
    assert store.list_tables()["tables"][0]["table_name"] == "orders"

    description = store.describe_table("orders")
    assert [column["name"] for column in description["columns"]] == [
        "order_id",
        "region",
        "amount",
    ]
    assert len(description["sample_data"]) == 3


def test_runs_read_only_query_and_truncates(store):
    result = store.query_data(
        "SELECT order_id, amount FROM orders ORDER BY order_id",
        max_rows=2,
    )

    assert result["columns"] == ["order_id", "amount"]
    assert result["data"] == [(1, 10), (2, 20)]
    assert result["row_count"] == 2
    assert result["truncated"] is True


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM orders",
        "SELECT * FROM orders; SELECT 1",
        "SELECT * FROM read_csv_auto('/tmp/private.csv')",
        "INSTALL httpfs",
    ],
)
def test_rejects_unsafe_sql(sql):
    with pytest.raises(ValueError):
        validate_read_only_sql(sql)


def test_accepts_select_and_read_only_cte():
    assert validate_read_only_sql("SELECT 1;") == "SELECT 1"
    assert (
        validate_read_only_sql("WITH totals AS (SELECT 1 AS n) SELECT n FROM totals")
        == "WITH totals AS (SELECT 1 AS n) SELECT n FROM totals"
    )


def test_duckdb_external_access_is_disabled(store):
    result = store.query_data("SELECT * FROM read_text('/etc/passwd')")

    assert "error" in result
    assert "disabled by configuration" in result["error"].lower()
