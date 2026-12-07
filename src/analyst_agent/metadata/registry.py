"""Read-only registry for querying dbt models, columns, dimensions, and metrics."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Protocol

from analyst_agent.metadata.models import (
    ColumnMetadata,
    MetadataSummaryStats,
    MetricDef,
    ModelMetadata,
    ReconciliationReport,
)


class MetadataRegistry(Protocol):
    """Protocol for read-only access to technical metadata."""

    @property
    def reconciliation_report(self) -> ReconciliationReport: ...

    def list_models(self) -> list[ModelMetadata]: ...

    def get_model(self, model_name: str) -> ModelMetadata | None: ...

    def resolve_column(self, model_name: str, column_name: str) -> ColumnMetadata | None: ...

    def list_metrics(self, model_name: str | None = None) -> list[MetricDef]: ...

    def get_metric(self, metric_name: str, model_name: str | None = None) -> MetricDef | None: ...

    def search_models(self, keywords: Sequence[str], top_k: int = 5) -> list[ModelMetadata]: ...

    def format_for_ai(
        self,
        model_names: Sequence[str] | None = None,
        include_hidden: bool = False,
        include_restricted: bool = False,
    ) -> str: ...

    def summary_stats(self) -> MetadataSummaryStats: ...


class InMemoryMetadataRegistry:
    """Domain-agnostic in-memory implementation of MetadataRegistry."""

    def __init__(
        self,
        models: Sequence[ModelMetadata],
        reconciliation_report: ReconciliationReport | None = None,
    ) -> None:
        self._models_by_key: dict[str, ModelMetadata] = {
            model.name.lower(): model for model in models
        }
        self._reconciliation_report = reconciliation_report or ReconciliationReport()

    @property
    def reconciliation_report(self) -> ReconciliationReport:
        return self._reconciliation_report

    def list_models(self) -> list[ModelMetadata]:
        return list(self._models_by_key.values())

    def get_model(self, model_name: str) -> ModelMetadata | None:
        return self._models_by_key.get(model_name.strip().lower())

    def resolve_column(self, model_name: str, column_name: str) -> ColumnMetadata | None:
        model = self.get_model(model_name)
        if model is None:
            return None
        return model.columns.get(column_name.strip().lower())

    def list_metrics(self, model_name: str | None = None) -> list[MetricDef]:
        if model_name is not None:
            model = self.get_model(model_name)
            return model.list_metrics() if model is not None else []

        all_metrics: list[MetricDef] = []
        for model in self._models_by_key.values():
            all_metrics.extend(model.list_metrics())
        return all_metrics

    def get_metric(self, metric_name: str, model_name: str | None = None) -> MetricDef | None:
        target = metric_name.strip().lower()
        candidates = self.list_metrics(model_name=model_name)
        for metric in candidates:
            if metric.name.lower() == target:
                return metric
        return None

    def search_models(self, keywords: Sequence[str], top_k: int = 5) -> list[ModelMetadata]:
        """Rank models deterministically by keyword matches across names, columns, and metrics."""
        normalized_terms: list[str] = []
        for raw_kw in keywords:
            for token in re.split(r"[\s,;/]+", raw_kw.strip().lower()):
                if token:
                    normalized_terms.append(token)

        if not normalized_terms:
            return self.list_models()[: max(top_k, 0)]

        scored: list[tuple[int, int, ModelMetadata]] = []
        for index, model in enumerate(self._models_by_key.values()):
            score = _score_model(model, normalized_terms)
            if score > 0:
                # Negative index preserves declaration order on ties when sorting descending
                scored.append((score, -index, model))

        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [item[2] for item in scored[: max(top_k, 0)]]

    def format_for_ai(
        self,
        model_names: Sequence[str] | None = None,
        include_hidden: bool = False,
        include_restricted: bool = False,
    ) -> str:
        """Render clean, verified schema context suitable for an AI Agent prompt."""
        if model_names is None:
            selected_models = self.list_models()
        else:
            selected_models = []
            for name in model_names:
                found = self.get_model(name)
                if found is not None:
                    selected_models.append(found)

        blocks: list[str] = []
        for model in selected_models:
            visible_cols: list[ColumnMetadata] = []
            for col in model.list_columns(include_restricted=include_restricted):
                if not include_hidden and col.dimension is not None and col.dimension.hidden:
                    continue
                visible_cols.append(col)

            if not visible_cols:
                continue

            lines: list[str] = [
                f"### Model: `{model.name}`",
                f"Description: {model.description or 'No description provided.'}",
            ]
            pk_cols = model.primary_key_columns()
            if pk_cols:
                lines.append(f"Primary Key / Grain: {', '.join(f'`{c}`' for c in pk_cols)}")

            lines.append("Columns:")
            for col in visible_cols:
                meta_tags: list[str] = []
                if col.dimension is not None:
                    dim_info = (
                        f"dimension({col.dimension.data_type}, label='{col.dimension.label}')"
                    )
                    if col.dimension.time_intervals:
                        intervals = "/".join(col.dimension.time_intervals)
                        dim_info += f", intervals=[{intervals}]"
                    meta_tags.append(dim_info)
                if col.restricted:
                    meta_tags.append("RESTRICTED")
                tag_suffix = f" [{'; '.join(meta_tags)}]" if meta_tags else ""
                lines.append(f"  - `{col.physical_name}`{tag_suffix}: {col.description}")

            metrics = model.list_metrics()
            if metrics:
                lines.append("Verified Metrics (use these exact SQL expressions):")
                for metric in metrics:
                    fmt_note = f" (format: {metric.number_format})" if metric.number_format else ""
                    lines.append(
                        f"  - `{metric.name}` ({metric.label}){fmt_note}: "
                        f"`{metric.resolved_sql_expr}`"
                    )

            blocks.append("\n".join(lines))

        return "\n\n".join(blocks)

    def summary_stats(self) -> MetadataSummaryStats:
        model_count = len(self._models_by_key)
        column_count = 0
        dimension_count = 0
        metric_count = 0
        auto_labeled_metric_count = 0
        restricted_column_count = 0

        for model in self._models_by_key.values():
            for col in model.columns.values():
                column_count += 1
                if col.restricted:
                    restricted_column_count += 1
                if col.dimension is not None:
                    dimension_count += 1
                for metric in col.metrics:
                    metric_count += 1
                    if not metric.has_explicit_label:
                        auto_labeled_metric_count += 1

        return MetadataSummaryStats(
            model_count=model_count,
            column_count=column_count,
            dimension_count=dimension_count,
            metric_count=metric_count,
            auto_labeled_metric_count=auto_labeled_metric_count,
            restricted_column_count=restricted_column_count,
        )


def _score_model(model: ModelMetadata, terms: Sequence[str]) -> int:
    """Compute a deterministic relevance score for a model against search terms."""
    score = 0
    model_name_l = model.name.lower()
    model_desc_l = model.description.lower()

    for term in terms:
        if term in model_name_l:
            score += 6
        if term in model_desc_l:
            score += 4

        for col in model.columns.values():
            if col.restricted:
                continue
            if term in col.physical_name.lower() or term in col.name.lower():
                score += 3
            elif term in col.description.lower():
                score += 1

            if col.dimension is not None and term in col.dimension.label.lower():
                score += 2

            for metric in col.metrics:
                if term in metric.name.lower() or term in metric.label.lower():
                    score += 3

    return score
