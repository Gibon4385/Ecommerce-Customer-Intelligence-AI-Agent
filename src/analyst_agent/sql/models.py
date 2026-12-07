"""Immutable validation result models for the SQL Safety Layer."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SQLValidationResult:
    """Outcome of validating and sanitizing a candidate SQL query."""

    is_valid: bool
    sanitized_sql: str | None
    referenced_models: tuple[str, ...] = ()
    referenced_columns: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
