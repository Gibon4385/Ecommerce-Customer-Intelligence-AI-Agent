"""Database adapter protocol and standardized query result container."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from analyst_agent.metadata.models import ModelMetadata


@dataclass(frozen=True)
class QueryResult:
    """Immutable tabular result returned from a read-only analytical query."""

    columns: tuple[str, ...]
    column_types: tuple[str, ...]
    rows: tuple[tuple[object, ...], ...]
    row_count: int
    truncated: bool
    execution_time_ms: float


class DatabaseAdapter(Protocol):
    """Protocol for read-only analytical database engines."""

    @property
    def dialect(self) -> str: ...

    def register_models(self, models: Sequence[ModelMetadata]) -> None: ...

    def execute_query(self, validated_sql: str, max_rows: int = 1000) -> QueryResult: ...

    def introspect_table(self, table_name: str) -> list[tuple[str, str]]: ...

    def close(self) -> None: ...
