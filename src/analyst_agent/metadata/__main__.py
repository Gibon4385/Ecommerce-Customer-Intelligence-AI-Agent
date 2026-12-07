"""Command-line inspection utility for the Step 1 Technical Metadata Layer."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from analyst_agent.exceptions import MetadataError
from analyst_agent.metadata.loader import DbtMetadataLoader
from analyst_agent.metadata.registry import InMemoryMetadataRegistry


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m analyst_agent.metadata",
        description="Inspect loaded dbt metadata, CSV reconciliation, and AI schema context.",
    )
    parser.add_argument(
        "--schema",
        type=Path,
        default=Path("metadata/dbt/schema.yml"),
        help="Path to dbt v2 schema.yml (default: metadata/dbt/schema.yml)",
    )
    parser.add_argument(
        "--data-root",
        type=Path,
        default=Path("data/3_marts"),
        help="Path to Gold Layer CSV directory (default: data/3_marts)",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=None,
        help="Inspect a single dbt model in detail",
    )
    parser.add_argument(
        "--search",
        nargs="+",
        default=None,
        help="Search relevant models by one or more keywords",
    )
    parser.add_argument(
        "--ai-context",
        action="store_true",
        help="Print the verified schema context block formatted for the AI Agent",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Output summary and reconciliation report as JSON",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    data_root: Path | None = args.data_root if args.data_root.exists() else None
    loader = DbtMetadataLoader()
    try:
        registry = loader.load(dbt_schema_path=args.schema, data_root=data_root)
    except MetadataError as exc:
        print(f"[MetadataError] {exc}", file=sys.stderr)
        return 1

    if args.as_json:
        _print_json(registry)
        return 0

    if args.ai_context:
        model_filter = [args.model] if args.model else None
        print(registry.format_for_ai(model_names=model_filter))
        return 0

    if args.search:
        matches = registry.search_models(args.search, top_k=5)
        print(f"Search keywords: {args.search}")
        print(f"Matched {len(matches)} model(s):")
        for idx, model in enumerate(matches, start=1):
            print(f"  {idx}. {model.name} — {model.description}")
        return 0

    if args.model:
        return _print_single_model(registry, args.model)

    _print_overview(registry)
    return 0


def _print_overview(registry: InMemoryMetadataRegistry) -> None:
    stats = registry.summary_stats()
    report = registry.reconciliation_report

    print("=== Metadata Registry Summary ===")
    print(f"  Models loaded             : {stats.model_count}")
    print(f"  Total columns             : {stats.column_count}")
    print(f"  Dimensions                : {stats.dimension_count}")
    print(f"  Metrics                   : {stats.metric_count}")
    print(f"  Auto-labeled metrics      : {stats.auto_labeled_metric_count}")
    print(f"  Restricted columns        : {stats.restricted_column_count}")

    print("\n=== Physical CSV Reconciliation ===")
    print(f"  Matched CSV models        : {len(report.matched_models)}")
    print(f"  Missing CSV models        : {len(report.missing_csv_models)}")
    if report.undocumented_csv_files:
        undoc_names = ", ".join(sorted(report.undocumented_csv_files.keys()))
        print(f"  Undocumented CSV files    : {undoc_names}")
    if report.undocumented_columns_by_model:
        print("  Extra CSV columns (not in dbt schema):")
        for m_name, cols in report.undocumented_columns_by_model.items():
            print(f"    - {m_name}: {list(cols)}")
    if report.case_mismatches_by_model:
        print("  Column case normalizations (dbt -> physical CSV):")
        for m_name, pairs in report.case_mismatches_by_model.items():
            for dbt_col, csv_col in pairs:
                print(f"    - {m_name}: {dbt_col} -> {csv_col}")

    print("\n=== Registered Gold Models ===")
    for model in registry.list_models():
        dim_count = len(model.list_dimensions())
        met_count = len(model.list_metrics())
        col_count = len(model.columns)
        print(
            f"  - {model.name:<32} "
            f"(cols={col_count:>2}, dims={dim_count:>2}, metrics={met_count:>2})"
        )


def _print_single_model(registry: InMemoryMetadataRegistry, model_name: str) -> int:
    model = registry.get_model(model_name)
    if model is None:
        print(f"Model not found: {model_name!r}", file=sys.stderr)
        return 1

    print(f"=== Model: {model.name} ===")
    print(f"Description : {model.description}")
    print(f"CSV Path    : {model.source_path}")
    print(f"Primary Key : {model.primary_key_columns() or 'None declared in dbt tests'}")
    if model.undocumented_physical_columns:
        print(f"Undocumented CSV Columns: {list(model.undocumented_physical_columns)}")

    print("\nColumns:")
    for col in model.list_columns(include_restricted=True):
        flags: list[str] = []
        if col.name != col.physical_name:
            flags.append(f"dbt_name={col.name}")
        if col.dimension is not None:
            flags.append(f"dim:{col.dimension.data_type}")
            if col.dimension.hidden:
                flags.append("hidden")
        if col.restricted:
            flags.append("RESTRICTED")
        flag_str = f" [{', '.join(flags)}]" if flags else ""
        print(f"  - {col.physical_name}{flag_str}: {col.description}")

    metrics = model.list_metrics()
    if metrics:
        print("\nResolved Metrics:")
        for m in metrics:
            label_tag = "" if m.has_explicit_label else " (auto-label)"
            print(f"  - {m.name} [{m.label}{label_tag}] ({m.agg_type})")
            print(f"      template : {m.raw_sql_template}")
            print(f"      SQL expr : {m.resolved_sql_expr}")

    return 0


def _print_json(registry: InMemoryMetadataRegistry) -> None:
    stats = registry.summary_stats()
    report = registry.reconciliation_report
    payload = {
        "summary": {
            "model_count": stats.model_count,
            "column_count": stats.column_count,
            "dimension_count": stats.dimension_count,
            "metric_count": stats.metric_count,
            "auto_labeled_metric_count": stats.auto_labeled_metric_count,
            "restricted_column_count": stats.restricted_column_count,
        },
        "reconciliation": {
            "matched_models": list(report.matched_models),
            "missing_csv_models": list(report.missing_csv_models),
            "undocumented_csv_files": {k: str(v) for k, v in report.undocumented_csv_files.items()},
            "undocumented_columns_by_model": {
                k: list(v) for k, v in report.undocumented_columns_by_model.items()
            },
            "case_mismatches_by_model": {
                k: [list(pair) for pair in v] for k, v in report.case_mismatches_by_model.items()
            },
        },
    }
    print(json.dumps(payload, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    raise SystemExit(main())
