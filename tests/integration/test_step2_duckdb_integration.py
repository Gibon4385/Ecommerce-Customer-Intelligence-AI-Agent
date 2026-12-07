"""Integration tests for DuckDBAdapter + AstSQLValidator on real Gold Layer CSVs."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from analyst_agent.db import DuckDBAdapter
from analyst_agent.db.__main__ import main as db_cli_main
from analyst_agent.exceptions import DatabaseExecutionError, SQLValidationError
from analyst_agent.metadata import DbtMetadataLoader, InMemoryMetadataRegistry
from analyst_agent.sql import AstSQLValidator

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = PROJECT_ROOT / "metadata" / "dbt" / "schema.yml"
DATA_ROOT = PROJECT_ROOT / "data" / "3_marts"


@pytest.fixture(scope="module")
def meta_registry(gold_test_data: Path) -> InMemoryMetadataRegistry:
    return DbtMetadataLoader().load(dbt_schema_path=SCHEMA_PATH, data_root=gold_test_data)


@pytest.fixture(scope="module")
def locked_adapter(
    meta_registry: InMemoryMetadataRegistry,
) -> Iterator[DuckDBAdapter]:
    validator = AstSQLValidator(meta_registry)
    adapter = DuckDBAdapter(validator=validator, lock_external_access=True)
    adapter.register_models(meta_registry.list_models())
    yield adapter
    adapter.close()


def test_defense_in_depth_strips_restricted_and_undocumented_columns_in_ram(
    locked_adapter: DuckDBAdapter,
) -> None:
    assert locked_adapter.is_locked is True

    # mart_lookalike_hashed_email CSV has 7 cols (incl. hashed_email), RAM table has ONLY user_id
    hashed_cols = [
        col_name for col_name, _ in locked_adapter.introspect_table("mart_lookalike_hashed_email")
    ]
    assert hashed_cols == ["user_id"]

    # mart_c360_table CSV has 22 cols, RAM table has ONLY the 18 verified dbt columns
    c360_cols = [col_name for col_name, _ in locked_adapter.introspect_table("mart_c360_table")]
    assert len(c360_cols) == 18
    assert "actual_profit" not in c360_cols
    assert "primary_driver" not in c360_cols


def test_kernel_lock_blocks_filesystem_even_without_ast_validator(
    meta_registry: InMemoryMetadataRegistry,
) -> None:
    """Verify DuckDB C++ kernel blocks read_csv_auto & config unlock even if validator=None."""
    with DuckDBAdapter(validator=None, lock_external_access=True) as raw_adapter:
        raw_adapter.register_models(meta_registry.list_models())
        assert raw_adapter.is_locked is True

        with pytest.raises(DatabaseExecutionError, match="file system operations are disabled"):
            raw_adapter.execute_query(
                f"SELECT * FROM read_csv_auto('{DATA_ROOT.as_posix()}/mart_c360_table.csv')"
            )

        with pytest.raises(DatabaseExecutionError, match="configuration has been locked"):
            raw_adapter.execute_query("SET enable_external_access = true")


def test_real_analytical_queries_and_joins(locked_adapter: DuckDBAdapter) -> None:
    # 1. Exact customer count and sentiment risk rate
    res_c360 = locked_adapter.execute_query(
        """
        SELECT
            COUNT(DISTINCT user_id) AS total_customers,
            COUNT(DISTINCT CASE WHEN risk_flag = 1 THEN user_id END) AS at_risk
        FROM mart_c360_table
        """
    )
    assert res_c360.row_count == 1
    assert res_c360.rows[0] == (6117, 475)
    assert res_c360.truncated is False

    # 2. Cross-table cohort join
    res_cohort = locked_adapter.execute_query(
        """
        SELECT r.cohort_month, r.cohort_size, r.period_1, v.period_1 AS arpu_m1
        FROM mart_cohort_retention AS r
        JOIN mart_cohort_revenue AS v USING (cohort_month)
        ORDER BY r.cohort_month ASC
        """
    )
    assert res_cohort.row_count == 31

    # 3. Pain points filtering literal 'N/A'
    res_pain = locked_adapter.execute_query(
        """
        SELECT top_pain_points, COUNT(*) AS product_cnt
        FROM mart_product_health_report
        WHERE top_pain_points IS NOT NULL AND UPPER(TRIM(top_pain_points)) <> 'N/A'
        GROUP BY top_pain_points
        ORDER BY product_cnt DESC
        LIMIT 5
        """
    )
    assert res_pain.row_count == 5
    assert all(row[0] != "N/A" for row in res_pain.rows)

    # 4. Unsafe SQL raises SQLValidationError before reaching DuckDB
    with pytest.raises(SQLValidationError, match="restricted column"):
        locked_adapter.execute_query("SELECT hashed_email FROM mart_lookalike_hashed_email")

    # 5. Zero stray .duckdb or .db files created in project workspace
    assert list(PROJECT_ROOT.glob("*.duckdb")) == []
    assert list(PROJECT_ROOT.glob("*.db")) == []


def test_missing_physical_csv_raises_database_execution_error(
    meta_registry: InMemoryMetadataRegistry, tmp_path: Path
) -> None:
    c360 = meta_registry.get_model("mart_c360_table")
    assert c360 is not None
    broken_model = replace(c360, source_path=tmp_path / "missing.csv")

    with (
        DuckDBAdapter() as adapter,
        pytest.raises(DatabaseExecutionError, match="Physical CSV file missing"),
    ):
        adapter.register_models([broken_model])


def test_db_cli_safe_and_unsafe_commands(
    capsys: pytest.CaptureFixture[str],
    gold_test_data: Path,
) -> None:
    base_args = [
        "--schema",
        str(SCHEMA_PATH),
        "--data-root",
        str(gold_test_data),
    ]

    # Overview succeeds
    assert db_cli_main(base_args) == 0
    out_overview = capsys.readouterr().out
    assert "Filesystem lock active  : True" in out_overview

    # Safe query succeeds
    assert (
        db_cli_main([*base_args, "--query", "SELECT COUNT(*) AS cnt FROM mart_churn_risk_list"])
        == 0
    )
    out_query = capsys.readouterr().out
    assert "36" in out_query

    # Unsafe query exits with non-zero code and prints BLOCKED reason
    assert (
        db_cli_main(
            [
                *base_args,
                "--validate-only",
                "SELECT hashed_email FROM mart_lookalike_hashed_email",
            ]
        )
        == 1
    )
    err_blocked = capsys.readouterr().err
    assert "BLOCKED" in err_blocked
    assert "not a registered Gold Layer model" in err_blocked
