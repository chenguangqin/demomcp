# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "mcp>=1.9.0,<2",
#     "duckdb>=1.1.0",
# ]
# ///

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any

import duckdb
from mcp.server.fastmcp import FastMCP

from dataset_utils import EXPECTED_DATASETS, ensure_datasets

ROOT_DIR = Path(__file__).resolve().parent
DEFAULT_DATASETS_DIR = ROOT_DIR / "datasets"
MAX_QUERY_ROWS = 500

_SAFE_IDENTIFIER = re.compile(r"[^a-zA-Z0-9_]")
_READ_ONLY_QUERY = re.compile(r"^\s*(SELECT|WITH)\b", re.IGNORECASE)
_DENIED_SQL = re.compile(
    r"\b("
    r"ATTACH|CALL|COPY|CREATE|DELETE|DETACH|DROP|EXPORT|IMPORT|"
    r"INSERT|INSTALL|LOAD|MERGE|PRAGMA|TRUNCATE|UPDATE|VACUUM|"
    r"READ_CSV|READ_CSV_AUTO|READ_JSON|READ_PARQUET|GLOB|"
    r"HTTPFS|POSTGRES_SCAN|SQLITE_SCAN"
    r")\b",
    re.IGNORECASE,
)


def log_startup(message: str) -> None:
    print(f"[demomcp] {message}", file=sys.stderr, flush=True)


def sanitize_table_name(filename: str) -> str:
    """Convert a CSV filename to a DuckDB-safe table name."""
    return _SAFE_IDENTIFIER.sub("_", Path(filename).stem)


def validate_read_only_sql(sql: str) -> str:
    """Validate the narrow read-only SQL subset exposed by this demo server."""
    statement = sql.strip()
    if statement.endswith(";"):
        statement = statement[:-1].strip()

    if not statement:
        raise ValueError("SQL must not be empty")
    if ";" in statement:
        raise ValueError("Only one SQL statement is allowed")
    if not _READ_ONLY_QUERY.match(statement):
        raise ValueError("Only SELECT queries and read-only CTEs are allowed")
    if _DENIED_SQL.search(statement):
        raise ValueError("The query contains a disallowed operation or external data source")
    return statement


class DataStore:
    """Owns the in-memory DuckDB connection used by the MCP tools."""

    def __init__(self, datasets_dir: Path) -> None:
        self.datasets_dir = datasets_dir
        self.conn = duckdb.connect(":memory:")
        self.table_mapping: dict[str, str] = {}
        self._load_csv_files()
        self.conn.execute("SET enable_external_access = false")

    @staticmethod
    def _quote_identifier(identifier: str) -> str:
        return f'"{identifier.replace(chr(34), chr(34) * 2)}"'

    def _load_csv_files(self) -> None:
        if not self.datasets_dir.exists():
            return

        for csv_file in sorted(self.datasets_dir.glob("*.csv")):
            table_name = sanitize_table_name(csv_file.name)
            quoted_table = self._quote_identifier(table_name)
            escaped_path = str(csv_file.resolve()).replace("'", "''")
            try:
                self.conn.execute(
                    f"CREATE TABLE {quoted_table} AS "
                    f"SELECT * FROM read_csv_auto('{escaped_path}')"
                )
                self.table_mapping[table_name] = str(csv_file.resolve())
                row_count = self.conn.execute(
                    f"SELECT COUNT(*) FROM {quoted_table}"
                ).fetchone()[0]
                column_count = self.conn.execute(
                    """
                    SELECT COUNT(*)
                    FROM information_schema.columns
                    WHERE table_name = ?
                    """,
                    [table_name],
                ).fetchone()[0]
                log_startup(
                    f"Loaded table '{table_name}': "
                    f"{row_count:,} rows, {column_count} columns"
                )
            except Exception as exc:
                print(f"Error loading {csv_file}: {exc}", file=sys.stderr)

    def list_tables(self) -> dict[str, Any]:
        return {
            "tables": [
                {"table_name": name, "csv_file": path}
                for name, path in sorted(self.table_mapping.items())
            ]
        }

    def describe_table(self, table_name: str) -> dict[str, Any]:
        if table_name not in self.table_mapping:
            return {"error": f"Table '{table_name}' not found"}

        quoted_table = self._quote_identifier(table_name)
        try:
            schema = self.conn.execute(f"DESCRIBE {quoted_table}").fetchall()
            sample = self.conn.execute(
                f"SELECT * FROM {quoted_table} LIMIT 3"
            ).fetchall()
            return {
                "table_name": table_name,
                "columns": [{"name": row[0], "type": row[1]} for row in schema],
                "sample_data": sample,
            }
        except Exception as exc:
            return {"error": str(exc)}

    def query_data(self, sql: str, max_rows: int = 200) -> dict[str, Any]:
        try:
            statement = validate_read_only_sql(sql)
            row_limit = max(1, min(max_rows, MAX_QUERY_ROWS))
            cursor = self.conn.execute(statement)
            rows = cursor.fetchmany(row_limit + 1)
            columns = [description[0] for description in cursor.description]
            truncated = len(rows) > row_limit
            return {
                "columns": columns,
                "data": rows[:row_limit],
                "row_count": min(len(rows), row_limit),
                "truncated": truncated,
                "max_rows": row_limit,
            }
        except Exception as exc:
            return {"error": str(exc)}

    def get_table_stats(self, table_name: str) -> dict[str, Any]:
        if table_name not in self.table_mapping:
            return {"error": f"Table '{table_name}' not found"}

        quoted_table = self._quote_identifier(table_name)
        try:
            row_count = self.conn.execute(
                f"SELECT COUNT(*) FROM {quoted_table}"
            ).fetchone()[0]
            column_count = self.conn.execute(
                """
                SELECT COUNT(*)
                FROM information_schema.columns
                WHERE table_name = ?
                """,
                [table_name],
            ).fetchone()[0]
            return {
                "table_name": table_name,
                "row_count": row_count,
                "column_count": column_count,
                "csv_file": self.table_mapping[table_name],
            }
        except Exception as exc:
            return {"error": str(exc)}


def build_store() -> DataStore:
    datasets_dir = Path(os.environ.get("DATASETS_DIR", DEFAULT_DATASETS_DIR))
    if datasets_dir == DEFAULT_DATASETS_DIR:
        missing = [
            name for name in EXPECTED_DATASETS if not (datasets_dir / name).is_file()
        ]
        if missing:
            log_startup(
                f"Extracting {len(missing)} dataset file(s) from datasets.zip"
            )
        ensure_datasets(ROOT_DIR / "datasets.zip", datasets_dir)
    log_startup(f"Loading CSV files from {datasets_dir.resolve()}")
    data_store = DataStore(datasets_dir)
    log_startup(f"Data ready: {len(data_store.table_mapping)} table(s) loaded")
    return data_store


mcp = FastMCP("DuckDB CSV Server")
store = build_store()


@mcp.tool(description="列出所有可用的数据表。查询前先用它发现数据范围。")
def list_tables() -> dict[str, Any]:
    """List available tables and their source CSV files."""
    return store.list_tables()


@mcp.tool(description="获取指定表的字段、字段类型和三行样例数据。")
def describe_table(table_name: str) -> dict[str, Any]:
    """Describe one table before writing SQL against it."""
    return store.describe_table(table_name)


@mcp.tool(
    description=(
        "执行一条只读 DuckDB SQL 查询。仅允许 SELECT/只读 CTE；"
        "max_rows 可设为 1-500，默认 200。"
    )
)
def query_data(sql: str, max_rows: int = 200) -> dict[str, Any]:
    """Execute one bounded read-only SQL query."""
    return store.query_data(sql, max_rows)


@mcp.tool(description="获取指定表的行数、列数和来源文件。")
def get_table_stats(table_name: str) -> dict[str, Any]:
    """Return basic size metadata for one table."""
    return store.get_table_stats(table_name)


if __name__ == "__main__":
    log_startup("Starting MCP server with stdio transport")
    mcp.run(transport="stdio")
