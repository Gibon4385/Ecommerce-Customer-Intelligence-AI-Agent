"""Loader and validator for dbt v2 schema YAML and physical CSV headers."""

from __future__ import annotations

import csv
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import yaml

from analyst_agent.exceptions import MetadataError
from analyst_agent.metadata.models import (
    VALID_DIMENSION_TYPES,
    VALID_METRIC_AGG_TYPES,
    ColumnMetadata,
    DimensionDataType,
    DimensionDef,
    MetricAggType,
    MetricDef,
    ModelMetadata,
    ReconciliationReport,
)
from analyst_agent.metadata.registry import InMemoryMetadataRegistry

_TEMPLATE_VAR_PATTERN = re.compile(r"\$\{([^}]+)\}")

DEFAULT_RESTRICTED_COLUMN_NAMES: frozenset[str] = frozenset(
    {
        "hashed_email",
        "email",
        "phone",
        "phone_number",
        "ssn",
        "password_hash",
    }
)

_KNOWN_ACRONYMS: frozenset[str] = frozenset(
    {"id", "ids", "ltv", "arpu", "rfm", "edm", "kpi", "vip", "vvip", "ml", "sql", "url"}
)


@dataclass(frozen=True)
class _RawMetricSpec:
    name: str
    model_name: str
    source_column: str
    label: str
    has_explicit_label: bool
    agg_type: MetricAggType
    raw_sql_template: str
    number_format: str | None


class DbtMetadataLoader:
    """Loads dbt v2 schema YAML and optionally reconciles it with physical CSV tables."""

    def __init__(
        self,
        restricted_column_names: Iterable[str] | None = None,
        strict_physical_columns: bool = True,
    ) -> None:
        names = (
            DEFAULT_RESTRICTED_COLUMN_NAMES
            if restricted_column_names is None
            else frozenset(name.strip().lower() for name in restricted_column_names)
        )
        self._restricted_column_names = names
        self._strict_physical_columns = strict_physical_columns

    def load(
        self, dbt_schema_path: Path, data_root: Path | None = None
    ) -> InMemoryMetadataRegistry:
        """Parse dbt schema YAML, resolve metric expressions, and reconcile physical CSVs."""
        if not dbt_schema_path.is_file():
            raise MetadataError(f"dbt schema file does not exist: {dbt_schema_path}")

        try:
            with dbt_schema_path.open("r", encoding="utf-8") as handle:
                raw_doc = yaml.safe_load(handle)
        except yaml.YAMLError as exc:
            raise MetadataError(f"Invalid YAML syntax in {dbt_schema_path}: {exc}") from exc

        if not isinstance(raw_doc, Mapping):
            raise MetadataError(
                f"Expected top-level mapping in {dbt_schema_path}, got {type(raw_doc).__name__}"
            )

        version = raw_doc.get("version")
        if version is not None and version != 2:
            raise MetadataError(f"Unsupported dbt schema version: {version!r} (expected 2)")

        raw_models = raw_doc.get("models")
        if not isinstance(raw_models, list):
            raise MetadataError("dbt schema YAML must contain a 'models' list")

        csv_inventory = _discover_csv_headers(data_root) if data_root is not None else {}

        models: list[ModelMetadata] = []
        seen_models: set[str] = set()

        matched_models: list[str] = []
        missing_csv_models: list[str] = []
        undocumented_columns_by_model: dict[str, tuple[str, ...]] = {}
        missing_physical_columns_by_model: dict[str, tuple[str, ...]] = {}
        case_mismatches_by_model: dict[str, tuple[tuple[str, str], ...]] = {}

        for raw_model in raw_models:
            if not isinstance(raw_model, Mapping):
                raise MetadataError("Each entry in 'models' must be a mapping")

            model_name = _require_non_empty_str(raw_model, "name", context="model")
            model_key = model_name.lower()
            if model_key in seen_models:
                raise MetadataError(f"Duplicate dbt model definition: {model_name!r}")
            seen_models.add(model_key)

            csv_entry = csv_inventory.get(model_key)
            source_path = csv_entry[0] if csv_entry is not None else None
            physical_headers = csv_entry[1] if csv_entry is not None else None

            if data_root is not None:
                if csv_entry is not None:
                    matched_models.append(model_name)
                else:
                    missing_csv_models.append(model_name)

            parsed_model, extra_cols, missing_cols, case_diffs = self._parse_model(
                raw_model=raw_model,
                model_name=model_name,
                source_path=source_path,
                physical_headers=physical_headers,
            )
            models.append(parsed_model)

            if extra_cols:
                undocumented_columns_by_model[model_name] = extra_cols
            if missing_cols:
                missing_physical_columns_by_model[model_name] = missing_cols
            if case_diffs:
                case_mismatches_by_model[model_name] = case_diffs

        undocumented_csv_files: dict[str, Path] = {}
        if data_root is not None:
            for stem_lower, (csv_path, _) in sorted(csv_inventory.items()):
                if stem_lower not in seen_models:
                    undocumented_csv_files[csv_path.stem] = csv_path

        report = ReconciliationReport(
            matched_models=tuple(matched_models),
            missing_csv_models=tuple(missing_csv_models),
            undocumented_csv_files=undocumented_csv_files,
            undocumented_columns_by_model=undocumented_columns_by_model,
            missing_physical_columns_by_model=missing_physical_columns_by_model,
            case_mismatches_by_model=case_mismatches_by_model,
        )
        return InMemoryMetadataRegistry(models=models, reconciliation_report=report)

    def _parse_model(
        self,
        raw_model: Mapping[str, Any],
        model_name: str,
        source_path: Path | None,
        physical_headers: tuple[str, ...] | None,
    ) -> tuple[
        ModelMetadata,
        tuple[str, ...],
        tuple[str, ...],
        tuple[tuple[str, str], ...],
    ]:
        description = str(raw_model.get("description") or "").strip()
        raw_columns = raw_model.get("columns") or []
        if not isinstance(raw_columns, list):
            raise MetadataError(f"Model {model_name!r}: 'columns' must be a list")

        physical_by_lower: dict[str, str] = {}
        if physical_headers is not None:
            for header in physical_headers:
                header_key = header.lower()
                if header_key in physical_by_lower:
                    raise MetadataError(
                        f"CSV for model {model_name!r} has duplicate column header: {header!r}"
                    )
                physical_by_lower[header_key] = header

        seen_col_keys: set[str] = set()
        prelim_columns: list[
            tuple[str, str, str, tuple[str, ...], DimensionDef | None, bool, bool]
        ] = []
        raw_metrics_by_col: dict[str, list[_RawMetricSpec]] = {}
        all_raw_metrics: dict[str, _RawMetricSpec] = {}
        col_physical_lookup: dict[str, str] = {}

        missing_physical_cols: list[str] = []
        case_mismatches: list[tuple[str, str]] = []

        for raw_col in raw_columns:
            if not isinstance(raw_col, Mapping):
                raise MetadataError(f"Model {model_name!r}: each column entry must be a mapping")

            col_name = _require_non_empty_str(
                raw_col, "name", context=f"model {model_name!r} column"
            )
            col_key = col_name.lower()
            if col_key in seen_col_keys:
                raise MetadataError(
                    f"Model {model_name!r}: duplicate column definition {col_name!r}"
                )
            seen_col_keys.add(col_key)

            exists_in_physical = True
            physical_name = col_name
            if physical_headers is not None:
                matched_header = physical_by_lower.get(col_key)
                if matched_header is None:
                    exists_in_physical = False
                    missing_physical_cols.append(col_name)
                    if self._strict_physical_columns:
                        raise MetadataError(
                            f"Model {model_name!r}: dbt column {col_name!r} is missing from "
                            f"physical CSV {source_path}"
                        )
                else:
                    physical_name = matched_header
                    if matched_header != col_name:
                        case_mismatches.append((col_name, matched_header))

            col_physical_lookup[col_key] = physical_name
            col_desc = str(raw_col.get("description") or "").strip()
            tests = _parse_test_names(
                raw_col.get("tests"), model_name=model_name, col_name=col_name
            )
            meta_block = _extract_meta_block(raw_col)

            restricted = (
                bool(meta_block.get("restricted", False))
                or col_key in self._restricted_column_names
            )

            dimension = _parse_dimension(
                meta_block.get("dimension"),
                model_name=model_name,
                col_name=col_name,
                physical_name=physical_name,
            )

            col_metric_specs = _parse_raw_metrics(
                meta_block.get("metrics"),
                model_name=model_name,
                source_column=physical_name,
            )
            for spec in col_metric_specs:
                metric_key = spec.name.lower()
                if metric_key in all_raw_metrics:
                    raise MetadataError(
                        f"Model {model_name!r}: duplicate metric name {spec.name!r}"
                    )
                all_raw_metrics[metric_key] = spec
            raw_metrics_by_col[col_key] = col_metric_specs

            prelim_columns.append(
                (
                    col_key,
                    col_name,
                    col_desc,
                    tests,
                    dimension,
                    restricted,
                    exists_in_physical,
                )
            )

        resolved_metrics = _resolve_model_metrics(
            model_name=model_name,
            raw_metrics=all_raw_metrics,
            col_physical_lookup=col_physical_lookup,
        )

        columns_dict: dict[str, ColumnMetadata] = {}
        for (
            col_key,
            col_name,
            col_desc,
            tests,
            dimension,
            restricted,
            exists_in_physical,
        ) in prelim_columns:
            col_metrics = tuple(
                resolved_metrics[spec.name.lower()] for spec in raw_metrics_by_col[col_key]
            )
            columns_dict[col_key] = ColumnMetadata(
                name=col_name,
                physical_name=col_physical_lookup[col_key],
                description=col_desc,
                tests=tests,
                dimension=dimension,
                metrics=col_metrics,
                restricted=restricted,
                exists_in_physical=exists_in_physical,
            )

        extra_physical_cols: tuple[str, ...] = ()
        if physical_headers is not None:
            extra_physical_cols = tuple(
                h for h in physical_headers if h.lower() not in seen_col_keys
            )

        model_metadata = ModelMetadata(
            name=model_name,
            description=description,
            source_path=source_path,
            columns=columns_dict,
            undocumented_physical_columns=extra_physical_cols,
        )
        return (
            model_metadata,
            extra_physical_cols,
            tuple(missing_physical_cols),
            tuple(case_mismatches),
        )


def _discover_csv_headers(data_root: Path) -> dict[str, tuple[Path, tuple[str, ...]]]:
    """Recursively scan data_root for CSV files and read their header rows."""
    if not data_root.is_dir():
        raise MetadataError(f"Data root directory does not exist: {data_root}")

    inventory: dict[str, tuple[Path, tuple[str, ...]]] = {}
    for csv_path in sorted(data_root.rglob("*.csv")):
        stem_key = csv_path.stem.lower()
        if stem_key in inventory:
            existing_path = inventory[stem_key][0]
            raise MetadataError(
                f"Ambiguous CSV table stem {csv_path.stem!r}: found at both "
                f"{existing_path} and {csv_path}"
            )
        try:
            with csv_path.open("r", encoding="utf-8", newline="") as handle:
                reader = csv.reader(handle)
                headers = next(reader, None)
        except OSError as exc:
            raise MetadataError(f"Failed to read CSV file {csv_path}: {exc}") from exc

        if not headers:
            raise MetadataError(f"CSV file has no header row: {csv_path}")

        cleaned_headers = tuple(h.strip() for h in headers)
        inventory[stem_key] = (csv_path, cleaned_headers)

    return inventory


def _extract_meta_block(raw_col: Mapping[str, Any]) -> Mapping[str, Any]:
    """Extract meta dictionary from either dbt v2 config.meta or legacy column meta."""
    config_obj = raw_col.get("config")
    if isinstance(config_obj, Mapping):
        config_meta = config_obj.get("meta")
        if isinstance(config_meta, Mapping):
            return config_meta
    direct_meta = raw_col.get("meta")
    if isinstance(direct_meta, Mapping):
        return direct_meta
    return {}


def _parse_test_names(raw_tests: Any, model_name: str, col_name: str) -> tuple[str, ...]:
    if raw_tests is None:
        return ()
    if not isinstance(raw_tests, list):
        raise MetadataError(f"Model {model_name!r}, column {col_name!r}: 'tests' must be a list")
    parsed: list[str] = []
    for item in raw_tests:
        if isinstance(item, str):
            parsed.append(item.strip())
        elif isinstance(item, Mapping) and len(item) == 1:
            test_key = next(iter(item.keys()))
            parsed.append(str(test_key).strip())
    return tuple(parsed)


def _parse_dimension(
    raw_dim: Any,
    model_name: str,
    col_name: str,
    physical_name: str,
) -> DimensionDef | None:
    if raw_dim is None:
        return None
    if not isinstance(raw_dim, Mapping):
        raise MetadataError(
            f"Model {model_name!r}, column {col_name!r}: 'dimension' must be a mapping"
        )

    raw_type = str(raw_dim.get("type") or "string").strip().lower()
    if raw_type not in VALID_DIMENSION_TYPES:
        raise MetadataError(
            f"Model {model_name!r}, column {col_name!r}: unsupported dimension type {raw_type!r}"
        )

    explicit_label = raw_dim.get("label")
    label = (
        str(explicit_label).strip()
        if explicit_label is not None and str(explicit_label).strip()
        else _humanize_identifier(col_name)
    )

    raw_intervals = raw_dim.get("time_intervals") or []
    if not isinstance(raw_intervals, list):
        raise MetadataError(
            f"Model {model_name!r}, column {col_name!r}: 'time_intervals' must be a list"
        )
    time_intervals = tuple(str(iv).strip().upper() for iv in raw_intervals if str(iv).strip())

    raw_colors = raw_dim.get("colors") or {}
    if not isinstance(raw_colors, Mapping):
        raise MetadataError(
            f"Model {model_name!r}, column {col_name!r}: 'colors' must be a mapping"
        )
    colors = {str(k): str(v) for k, v in raw_colors.items()}

    hidden = bool(raw_dim.get("hidden", False))

    return DimensionDef(
        name=col_name,
        column_name=physical_name,
        label=label,
        data_type=cast(DimensionDataType, raw_type),
        time_intervals=time_intervals,
        colors=colors,
        hidden=hidden,
    )


def _parse_raw_metrics(
    raw_metrics: Any,
    model_name: str,
    source_column: str,
) -> list[_RawMetricSpec]:
    if raw_metrics is None:
        return []
    if not isinstance(raw_metrics, Mapping):
        raise MetadataError(
            f"Model {model_name!r}, column {source_column!r}: 'metrics' must be a mapping"
        )

    specs: list[_RawMetricSpec] = []
    for raw_name, raw_def in raw_metrics.items():
        metric_name = str(raw_name).strip()
        if not metric_name:
            raise MetadataError(
                f"Model {model_name!r}, column {source_column!r}: empty metric name"
            )
        if not isinstance(raw_def, Mapping):
            raise MetadataError(
                f"Model {model_name!r}, metric {metric_name!r}: definition must be a mapping"
            )

        raw_type = str(raw_def.get("type") or "").strip().lower()
        if raw_type not in VALID_METRIC_AGG_TYPES:
            raise MetadataError(
                f"Model {model_name!r}, metric {metric_name!r}: "
                f"unsupported metric type {raw_type!r}"
            )

        raw_sql = str(raw_def.get("sql") or f"${{{source_column}}}").strip()
        raw_label = raw_def.get("label")
        has_explicit = raw_label is not None and bool(str(raw_label).strip())
        label = str(raw_label).strip() if has_explicit else _humanize_identifier(metric_name)

        raw_format = raw_def.get("format")
        number_format = str(raw_format).strip() if raw_format is not None else None

        specs.append(
            _RawMetricSpec(
                name=metric_name,
                model_name=model_name,
                source_column=source_column,
                label=label,
                has_explicit_label=has_explicit,
                agg_type=cast(MetricAggType, raw_type),
                raw_sql_template=raw_sql,
                number_format=number_format,
            )
        )

    return specs


def _resolve_model_metrics(
    model_name: str,
    raw_metrics: Mapping[str, _RawMetricSpec],
    col_physical_lookup: Mapping[str, str],
) -> dict[str, MetricDef]:
    """Resolve ${...} column and sibling-metric references with cycle detection."""
    resolved: dict[str, MetricDef] = {}
    visiting: list[str] = []

    def resolve_one(metric_key: str) -> MetricDef:
        if metric_key in resolved:
            return resolved[metric_key]

        if metric_key in visiting:
            cycle_chain = " -> ".join([*visiting, metric_key])
            raise MetadataError(
                f"Model {model_name!r}: cyclic metric dependency detected ({cycle_chain})"
            )

        spec = raw_metrics[metric_key]
        visiting.append(metric_key)

        ref_cols: list[str] = []
        ref_metrics: list[str] = []

        def replace_token(match: re.Match[str]) -> str:
            token = match.group(1).strip()
            if token.startswith("TABLE."):
                token = token.removeprefix("TABLE.").strip()
            token_key = token.lower()

            if token_key in col_physical_lookup:
                phys_col = col_physical_lookup[token_key]
                if phys_col not in ref_cols:
                    ref_cols.append(phys_col)
                return phys_col

            if token_key in raw_metrics:
                sub_metric = resolve_one(token_key)
                if sub_metric.name not in ref_metrics:
                    ref_metrics.append(sub_metric.name)
                for transitive_col in sub_metric.referenced_columns:
                    if transitive_col not in ref_cols:
                        ref_cols.append(transitive_col)
                return f"({sub_metric.resolved_sql_expr})"

            raise MetadataError(
                f"Model {model_name!r}, metric {spec.name!r}: unknown reference "
                f"'${{{token}}}' (not a column or metric in {model_name!r})"
            )

        inner_sql = _TEMPLATE_VAR_PATTERN.sub(replace_token, spec.raw_sql_template)

        if ref_metrics and spec.agg_type != "number":
            raise MetadataError(
                f"Model {model_name!r}, metric {spec.name!r}: metric referencing other "
                f"metrics ({ref_metrics}) must use type 'number', got {spec.agg_type!r}"
            )

        sql_expr = _wrap_aggregation(spec.agg_type, inner_sql)
        visiting.pop()

        metric_def = MetricDef(
            name=spec.name,
            model_name=spec.model_name,
            source_column=spec.source_column,
            label=spec.label,
            has_explicit_label=spec.has_explicit_label,
            agg_type=spec.agg_type,
            raw_sql_template=spec.raw_sql_template,
            resolved_sql_expr=sql_expr,
            referenced_columns=tuple(ref_cols),
            referenced_metrics=tuple(ref_metrics),
            number_format=spec.number_format,
        )
        resolved[metric_key] = metric_def
        return metric_def

    for key in raw_metrics:
        resolve_one(key)

    return resolved


def _wrap_aggregation(agg_type: MetricAggType, inner_sql: str) -> str:
    if agg_type == "sum":
        return f"SUM({inner_sql})"
    if agg_type == "average":
        return f"AVG({inner_sql})"
    if agg_type == "count_distinct":
        return f"COUNT(DISTINCT {inner_sql})"
    if agg_type == "count":
        return f"COUNT({inner_sql})"
    if agg_type == "min":
        return f"MIN({inner_sql})"
    if agg_type == "max":
        return f"MAX({inner_sql})"
    return inner_sql


def _humanize_identifier(identifier: str) -> str:
    """Turn a snake_case identifier into a clean human-readable label."""
    parts = [part for part in identifier.strip().split("_") if part]
    words: list[str] = []
    for part in parts:
        lower = part.lower()
        if lower in _KNOWN_ACRONYMS:
            words.append(lower.upper())
        else:
            words.append(part.capitalize())
    return " ".join(words) if words else identifier


def _require_non_empty_str(mapping: Mapping[str, Any], key: str, context: str) -> str:
    val = mapping.get(key)
    if not isinstance(val, str) or not val.strip():
        raise MetadataError(f"Missing or empty required string '{key}' in {context}")
    return val.strip()
