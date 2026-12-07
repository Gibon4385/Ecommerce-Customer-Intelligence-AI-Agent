"""In-memory, kernel-locked DuckDB database adapter for Gold Layer CSVs."""

from __future__ import annotations

import time
from collections.abc import Sequence
from types import TracebackType

import duckdb

from analyst_agent.db.base import QueryResult
from analyst_agent.exceptions import DatabaseExecutionError, SQLValidationError
from analyst_agent.metadata.models import ModelMetadata
from analyst_agent.sql.validator import SQLValidator


class DuckDBAdapter:
    """Loads registered Gold CSVs into in-memory DuckDB and locks external access."""

    def __init__(
        self,
        validator: SQLValidator | None = None,
        lock_external_access: bool = True,
    ) -> None:
        self._con = duckdb.connect(":memory:")
        self._validator = validator
        self._lock_external_access = lock_external_access
        self._is_locked = False
        self._registered_tables: set[str] = set()

    @property
    def dialect(self) -> str:
        return "duckdb"

    @property
    def is_locked(self) -> bool:
        return self._is_locked

    def __enter__(self) -> DuckDBAdapter:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()

    def register_models(self, models: Sequence[ModelMetadata]) -> None:
        """Load verified, non-restricted columns from CSVs into RAM, then lock filesystem."""
        if self._is_locked:
            raise DatabaseExecutionError(
                "Cannot register additional models after DuckDB configuration has been locked."
            )

        for model in models:
            if model.source_path is None or not model.source_path.is_file():
                raise DatabaseExecutionError(
                    f"Physical CSV file missing for registered dbt model {model.name!r}: "
                    f"{model.source_path}"
                )

            visible_cols = model.list_columns(include_restricted=False)
            if not visible_cols:
                continue

            projected = ", ".join(_quote_ident(col.physical_name) for col in visible_cols)
            quoted_table = _quote_ident(model.name)

            try:
                self._con.execute(
                    f"CREATE OR REPLACE TABLE {quoted_table} AS "
                    f"SELECT {projected} FROM read_csv_auto(?, header=true)",
                    [model.source_path.as_posix()],
                )
            except duckdb.Error as exc:
                raise DatabaseExecutionError(
                    f"Failed to load CSV for model {model.name!r}: {exc}"
                ) from exc

            self._registered_tables.add(model.name.lower())

        if self._lock_external_access:
            try:
                self._con.execute("SET enable_external_access = false")
                self._con.execute("SET lock_configuration = true")
                self._is_locked = True
            except duckdb.Error as exc:
                raise DatabaseExecutionError(
                    f"Failed to lock DuckDB external access configuration: {exc}"
                ) from exc

    def execute_query(self, validated_sql: str, max_rows: int = 1000) -> QueryResult:
        """Validate (if validator attached) and execute a read-only SQL query."""
        if max_rows <= 0:
            raise DatabaseExecutionError(f"max_rows must be positive, got {max_rows}")

        sql_to_run = validated_sql
        if self._validator is not None:
            check = self._validator.validate(validated_sql, max_rows=max_rows)
            if not check.is_valid or check.sanitized_sql is None:
                joined_errors = "; ".join(check.errors)
                raise SQLValidationError(f"SQL validation failed: {joined_errors}")
            sql_to_run = check.sanitized_sql

        start = time.perf_counter()
        try:
            cursor = self._con.execute(sql_to_run)
            description = cursor.description or []
            col_names = tuple(str(col_desc[0]) for col_desc in description)
            col_types = tuple(str(col_desc[1]) for col_desc in description)
            fetched = cursor.fetchmany(max_rows + 1)
        except duckdb.Error as exc:
            raise DatabaseExecutionError(f"DuckDB execution error: {exc}") from exc
        elapsed_ms = (time.perf_counter() - start) * 1000.0

        truncated = len(fetched) > max_rows
        final_rows = tuple(tuple(row) for row in fetched[:max_rows])

        return QueryResult(
            columns=col_names,
            column_types=col_types,
            rows=final_rows,
            row_count=len(final_rows),
            truncated=truncated,
            execution_time_ms=round(elapsed_ms, 3),
        )

    def introspect_table(self, table_name: str) -> list[tuple[str, str]]:
        """Return (column_name, duckdb_type) pairs for an in-memory registered table."""
        if table_name.strip().lower() not in self._registered_tables:
            raise DatabaseExecutionError(
                f"Table {table_name!r} is not registered in DuckDBAdapter."
            )
        quoted = _quote_ident(table_name.strip())
        try:
            rows = self._con.execute(f"DESCRIBE {quoted}").fetchall()
        except duckdb.Error as exc:
            raise DatabaseExecutionError(
                f"Failed to introspect table {table_name!r}: {exc}"
            ) from exc
        return [(str(r[0]), str(r[1])) for r in rows]

    def close(self) -> None:
        self._con.close()


def _quote_ident(identifier: str) -> str:
    escaped = identifier.replace('"', '""')
    return f'"{escaped}"'
