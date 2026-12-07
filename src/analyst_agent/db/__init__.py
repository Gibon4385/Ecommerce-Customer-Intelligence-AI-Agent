"""Public exports for the Database Layer."""

from analyst_agent.db.base import DatabaseAdapter, QueryResult
from analyst_agent.db.duckdb_adapter import DuckDBAdapter

__all__ = [
    "DatabaseAdapter",
    "DuckDBAdapter",
    "QueryResult",
]
