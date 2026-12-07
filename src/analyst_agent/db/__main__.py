"""Command-line inspection and live verification tool for Step 2 (Context, SQL & DuckDB)."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from analyst_agent.context import YamlBusinessContextLoader
from analyst_agent.db import DuckDBAdapter
from analyst_agent.exceptions import AnalystAgentError
from analyst_agent.metadata import DbtMetadataLoader
from analyst_agent.sql import AstSQLValidator


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m analyst_agent.db",
        description=(
            "Inspect registered in-memory DuckDB tables, validate Business Context YAMLs, "
            "or test safe/unsafe SQL queries against the Step 2 guardrails."
        ),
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
        "--context-dir",
        type=Path,
        default=Path("metadata/business_context"),
        help="Path to optional business context directory (default: metadata/business_context)",
    )
    parser.add_argument(
        "--include-drafts",
        action="store_true",
        help="Include draft_pending_clarification KPIs when inspecting business context",
    )
    parser.add_argument(
        "--validate-only",
        type=str,
        default=None,
        metavar="SQL",
        help="Validate a SQL string without executing it and print the AST check result",
    )
    parser.add_argument(
        "--query",
        type=str,
        default=None,
        metavar="SQL",
        help="Validate and execute a read-only SQL query against in-memory Gold CSVs",
    )
    parser.add_argument(
        "--max-rows",
        type=int,
        default=20,
        help="Maximum rows allowed/returned for --validate-only or --query (default: 20)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        meta_reg = DbtMetadataLoader().load(dbt_schema_path=args.schema, data_root=args.data_root)
        ctx_reg = YamlBusinessContextLoader(verified_only=not args.include_drafts).load(
            context_dir=args.context_dir, metadata_registry=meta_reg
        )
        meta_reg = ctx_reg.query_metadata(meta_reg)
        validator = AstSQLValidator(meta_reg)
    except AnalystAgentError as exc:
        print(f"[{type(exc).__name__}] {exc}", file=sys.stderr)
        return 1

    if args.validate_only is not None:
        res = validator.validate(args.validate_only, max_rows=args.max_rows)
        if res.is_valid:
            print("=== SQL VALIDATION: PASSED ===")
            print(f"Referenced models  : {list(res.referenced_models)}")
            print(f"Referenced columns : {list(res.referenced_columns)}")
            print(f"Sanitized SQL      :\n{res.sanitized_sql}")
            return 0
        print("=== SQL VALIDATION: BLOCKED ===", file=sys.stderr)
        for err in res.errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    try:
        with DuckDBAdapter(validator=validator) as adapter:
            adapter.register_models([m for m in meta_reg.list_models() if m.source_path])

            if args.query is not None:
                result = adapter.execute_query(args.query, max_rows=args.max_rows)
                print(
                    f"=== Query Result ({result.row_count} row(s), "
                    f"{result.execution_time_ms:.2f} ms, "
                    f"kernel_locked={adapter.is_locked}) ==="
                )
                print(" | ".join(result.columns))
                print("-" * max(40, len(" | ".join(result.columns))))
                for row in result.rows:
                    print(" | ".join(str(v) for v in row))
                return 0

            print("=== Step 2 Status Overview ===")
            print(f"  DuckDB dialect          : {adapter.dialect}")
            print(f"  Filesystem lock active  : {adapter.is_locked}")
            print(f"  Registered tables       : {len(meta_reg.list_models())}")
            print(
                f"  Business Context status : "
                f"{'Empty (Graceful Fallback)' if ctx_reg.is_empty() else 'Loaded'}"
            )
            if not ctx_reg.is_empty():
                print(f"    - Goals      : {len(ctx_reg.list_goals())}")
                print(f"    - KPIs       : {len(ctx_reg.list_kpis())}")
                print(f"    - Rules      : {len(ctx_reg.list_rules())}")
                print(f"    - Guidelines : {len(ctx_reg.list_guidelines())}")

            print("\n=== In-Memory DuckDB Table Columns (Restricted & Extra Columns Stripped) ===")
            for model in meta_reg.list_models():
                cols = adapter.introspect_table(model.name)
                col_summary = ", ".join(f"{name}:{dtype}" for name, dtype in cols[:4])
                more = f", ... (+{len(cols) - 4} more)" if len(cols) > 4 else ""
                print(f"  - {model.name:<32} [{len(cols):>2} cols] {col_summary}{more}")
    except AnalystAgentError as exc:
        print(f"[{type(exc).__name__}] {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
