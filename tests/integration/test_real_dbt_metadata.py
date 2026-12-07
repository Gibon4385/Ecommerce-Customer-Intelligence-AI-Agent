"""Integration tests verifying Step 1 Metadata Layer against real Gold CSVs and dbt schema."""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest

from analyst_agent.metadata import DbtMetadataLoader, InMemoryMetadataRegistry
from analyst_agent.metadata.__main__ import main as cli_main

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = PROJECT_ROOT / "metadata" / "dbt" / "schema.yml"


@pytest.fixture(scope="module")
def real_registry(gold_test_data: Path) -> InMemoryMetadataRegistry:
    return DbtMetadataLoader().load(dbt_schema_path=SCHEMA_PATH, data_root=gold_test_data)


def test_exact_inventory_counts(real_registry: InMemoryMetadataRegistry) -> None:
    stats = real_registry.summary_stats()
    assert stats.model_count == 14
    assert stats.column_count == 125
    assert stats.dimension_count == 83
    assert stats.metric_count == 49
    assert stats.auto_labeled_metric_count == 41
    assert stats.restricted_column_count == 1

    # Ensure every metric has a non-empty label after auto-fill
    for metric in real_registry.list_metrics():
        assert metric.label.strip() != ""
        assert "${" not in metric.resolved_sql_expr


def test_csv_reconciliation_findings(real_registry: InMemoryMetadataRegistry) -> None:
    report = real_registry.reconciliation_report

    assert len(report.matched_models) == 14
    assert report.missing_csv_models == ()
    assert report.missing_physical_columns_by_model == {}

    # Undocumented 15th CSV detected but excluded from queryable registry
    assert set(report.undocumented_csv_files.keys()) == {"mart_model_explanations"}
    assert real_registry.get_model("mart_model_explanations") is None

    # Extra columns in CSVs accurately tracked
    assert report.undocumented_columns_by_model == {
        "mart_c360_table": (
            "actual_profit",
            "prob_sigmoid",
            "primary_driver",
            "primary_barrier",
        ),
        "mart_lookalike_hashed_email": (
            "segment",
            "recency",
            "frequency",
            "monetary",
            "predicted_profit_90_days",
        ),
    }

    # Case normalization for confidence_A_to_B -> confidence_a_to_b
    assert report.case_mismatches_by_model == {
        "mart_product_affinity": (("confidence_A_to_B", "confidence_a_to_b"),)
    }
    col_upper = real_registry.resolve_column("mart_product_affinity", "confidence_A_to_B")
    col_lower = real_registry.resolve_column("mart_product_affinity", "confidence_a_to_b")
    assert col_upper is not None and col_upper == col_lower
    assert col_upper.physical_name == "confidence_a_to_b"


def test_restricted_and_hidden_columns_excluded_from_ai_context(
    real_registry: InMemoryMetadataRegistry,
) -> None:
    hashed_col = real_registry.resolve_column("mart_lookalike_hashed_email", "hashed_email")
    assert hashed_col is not None and hashed_col.restricted is True

    abandoned_col = real_registry.resolve_column(
        "mart_cart_abandonment_list", "abandoned_product_ids"
    )
    assert (
        abandoned_col is not None
        and abandoned_col.dimension is not None
        and abandoned_col.dimension.hidden is True
    )

    ai_context = real_registry.format_for_ai()
    assert "- `hashed_email`" not in ai_context
    assert "SHA-256 hashed email" not in ai_context
    assert "- `abandoned_product_ids`" not in ai_context
    assert "`sentiment_risk_rate`" in ai_context


def test_all_49_resolved_metric_sql_expressions_execute_in_duckdb(
    real_registry: InMemoryMetadataRegistry,
) -> None:
    """Execute every single resolved metric SQL formula against real CSVs in in-memory DuckDB."""
    con = duckdb.connect(":memory:")
    try:
        for model in real_registry.list_models():
            assert model.source_path is not None
            con.execute(
                f"CREATE VIEW {model.name} AS "
                f"SELECT * FROM read_csv_auto('{model.source_path.as_posix()}', header=true)"
            )

        executed_count = 0
        results_by_metric: dict[str, object] = {}

        for model in real_registry.list_models():
            metrics = model.list_metrics()
            if not metrics:
                continue
            select_list = ", ".join(f'{m.resolved_sql_expr} AS "{m.name}"' for m in metrics)
            query = f"SELECT {select_list} FROM {model.name}"
            row = con.execute(query).fetchone()
            assert row is not None
            for metric, val in zip(metrics, row, strict=True):
                executed_count += 1
                results_by_metric[f"{model.name}.{metric.name}"] = val

        assert executed_count == 49
        assert results_by_metric["mart_c360_table.total_customers"] == 6117
        assert results_by_metric["mart_c360_table.at_risk_customers"] == 475
        assert results_by_metric["mart_c360_table.sentiment_risk_rate"] == pytest.approx(475 / 6117)
        assert results_by_metric["mart_churn_risk_list.total_churn_risk_users"] == 36
    finally:
        con.close()


def test_keyword_search_and_cli_commands(
    real_registry: InMemoryMetadataRegistry,
    capsys: pytest.CaptureFixture[str],
    gold_test_data: Path,
) -> None:
    churn_models = real_registry.search_models(["churn", "risk"], top_k=3)
    assert any(m.name == "mart_churn_risk_list" for m in churn_models)

    code = cli_main(
        [
            "--schema",
            str(SCHEMA_PATH),
            "--data-root",
            str(gold_test_data),
            "--json",
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["summary"]["model_count"] == 14
    assert payload["summary"]["metric_count"] == 49
