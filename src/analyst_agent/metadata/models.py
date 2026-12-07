"""Immutable data models for technical metadata and CSV reconciliation."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

DimensionDataType = Literal["string", "number", "date", "boolean"]
MetricAggType = Literal["count_distinct", "sum", "average", "min", "max", "count", "number"]

VALID_DIMENSION_TYPES: frozenset[str] = frozenset({"string", "number", "date", "boolean"})
VALID_METRIC_AGG_TYPES: frozenset[str] = frozenset(
    {"count_distinct", "sum", "average", "min", "max", "count", "number"}
)


@dataclass(frozen=True)
class DimensionDef:
    """Semantic dimension definition extracted from a dbt column's meta block."""

    name: str
    column_name: str
    label: str
    data_type: DimensionDataType
    time_intervals: tuple[str, ...] = ()
    colors: dict[str, str] = field(default_factory=dict)
    hidden: bool = False


@dataclass(frozen=True)
class MetricDef:
    """Pre-defined metric with its resolved SQL aggregation expression."""

    name: str
    model_name: str
    source_column: str
    label: str
    has_explicit_label: bool
    agg_type: MetricAggType
    raw_sql_template: str
    resolved_sql_expr: str
    referenced_columns: tuple[str, ...] = ()
    referenced_metrics: tuple[str, ...] = ()
    number_format: str | None = None


@dataclass(frozen=True)
class ColumnMetadata:
    """Technical and semantic definition for a single column in a dbt model."""

    name: str
    physical_name: str
    description: str
    tests: tuple[str, ...] = ()
    dimension: DimensionDef | None = None
    metrics: tuple[MetricDef, ...] = ()
    restricted: bool = False
    exists_in_physical: bool = True

    @property
    def is_primary_key_candidate(self) -> bool:
        """Return True when dbt tests mark this column as both unique and not_null."""
        test_set = set(self.tests)
        return "unique" in test_set and "not_null" in test_set


@dataclass(frozen=True)
class ModelMetadata:
    """Complete metadata representation of a single Gold Layer dbt model."""

    name: str
    description: str
    source_path: Path | None
    columns: dict[str, ColumnMetadata]
    undocumented_physical_columns: tuple[str, ...] = ()

    def list_columns(self, include_restricted: bool = True) -> list[ColumnMetadata]:
        """Return columns in declaration order, optionally filtering restricted columns."""
        if include_restricted:
            return list(self.columns.values())
        return [col for col in self.columns.values() if not col.restricted]

    def list_dimensions(self, include_hidden: bool = True) -> list[DimensionDef]:
        """Return all dimensions defined on this model's columns."""
        dims: list[DimensionDef] = []
        for col in self.columns.values():
            if col.restricted or col.dimension is None:
                continue
            if not include_hidden and col.dimension.hidden:
                continue
            dims.append(col.dimension)
        return dims

    def list_metrics(self) -> list[MetricDef]:
        """Return all metrics defined on this model's columns."""
        metrics: list[MetricDef] = []
        for col in self.columns.values():
            if col.restricted:
                continue
            metrics.extend(col.metrics)
        return metrics

    def primary_key_columns(self) -> list[str]:
        """Return physical column names marked with both unique and not_null tests."""
        return [col.physical_name for col in self.columns.values() if col.is_primary_key_candidate]


@dataclass(frozen=True)
class ReconciliationReport:
    """Summary of reconciling dbt schema definitions against physical CSV files."""

    matched_models: tuple[str, ...] = ()
    missing_csv_models: tuple[str, ...] = ()
    undocumented_csv_files: dict[str, Path] = field(default_factory=dict)
    undocumented_columns_by_model: dict[str, tuple[str, ...]] = field(default_factory=dict)
    missing_physical_columns_by_model: dict[str, tuple[str, ...]] = field(default_factory=dict)
    case_mismatches_by_model: dict[str, tuple[tuple[str, str], ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class MetadataSummaryStats:
    """Aggregate counts across a loaded MetadataRegistry."""

    model_count: int
    column_count: int
    dimension_count: int
    metric_count: int
    auto_labeled_metric_count: int
    restricted_column_count: int
