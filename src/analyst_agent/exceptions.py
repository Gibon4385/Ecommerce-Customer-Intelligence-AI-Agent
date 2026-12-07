"""Core exception hierarchy for the AI Data Analyst Agent."""


class AnalystAgentError(Exception):
    """Base exception for all analyst_agent errors."""


class MetadataError(AnalystAgentError):
    """Raised when dbt technical metadata is invalid, inconsistent, or contains cyclic metrics."""


class ContextValidationError(AnalystAgentError):
    """Raised when business context files fail schema or cross-reference validation."""


class SQLValidationError(AnalystAgentError):
    """Raised when a candidate SQL query violates read-only or allowlist safety rules."""


class DatabaseExecutionError(AnalystAgentError):
    """Raised when query execution fails in the underlying database adapter."""
