"""Unit tests for the domain-agnostic technical metadata layer."""

from __future__ import annotations

from pathlib import Path

import pytest

from analyst_agent.exceptions import MetadataError
from analyst_agent.metadata import DbtMetadataLoader
from analyst_agent.metadata.__main__ import main as cli_main


def _write_yaml(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    return path


def test_saas_domain_agnostic_loading_and_metric_resolution(tmp_path: Path) -> None:
    """Verify loader works on a non-ecommerce SaaS schema with nested metrics and CSVs."""
    data_dir = tmp_path / "data"
    sub_dir = data_dir / "finance"
    sub_dir.mkdir(parents=True)

    (sub_dir / "saas_accounts.csv").write_text(
        "account_id,plan_tier,total_mrr,is_churned,email,internal_token,extra_csv_col\n"
        "A1,Enterprise,500,0,a1@example.com,tok_1,foo\n"
        "A2,Pro,100,1,a2@example.com,tok_2,bar\n",
        encoding="utf-8",
    )

    schema_file = _write_yaml(
        tmp_path / "schema.yml",
        """
version: 2
models:
  - name: saas_accounts
    description: "B2B SaaS subscription accounts"
    columns:
      - name: account_id
        description: "Unique account ID"
        tests:
          - not_null
          - unique
        config:
          meta:
            metrics:
              total_accounts:
                label: "Total Accounts"
                type: count_distinct
                sql: "${account_id}"
      - name: plan_tier
        description: "Subscription tier"
        config:
          meta:
            dimension:
              label: "Plan Tier"
              type: string
      - name: Total_MRR
        description: "Monthly recurring revenue"
        config:
          meta:
            metrics:
              sum_mrr:
                type: sum
                sql: "${Total_MRR}"
      - name: is_churned
        description: "1 if churned"
        config:
          meta:
            metrics:
              churned_accounts:
                type: count_distinct
                sql: "CASE WHEN ${is_churned} = 1 THEN ${account_id} END"
              account_churn_rate:
                type: number
                sql: "${churned_accounts} / NULLIF(${total_accounts}, 0)"
                format: "percent"
      - name: email
        description: "Primary contact email"
      - name: internal_token
        description: "Opaque token"
        config:
          meta:
            dimension:
              type: string
              hidden: true
""",
    )

    registry = DbtMetadataLoader().load(dbt_schema_path=schema_file, data_root=data_dir)
    stats = registry.summary_stats()
    assert stats.model_count == 1
    assert stats.column_count == 6
    assert stats.dimension_count == 2
    assert stats.metric_count == 4
    assert stats.auto_labeled_metric_count == 3
    assert stats.restricted_column_count == 1

    # Case-insensitive lookup maps dbt 'Total_MRR' -> physical CSV 'total_mrr'
    mrr_col = registry.resolve_column("saas_accounts", "Total_MRR")
    assert mrr_col is not None
    assert mrr_col.physical_name == "total_mrr"

    sum_mrr = registry.get_metric("sum_mrr", model_name="saas_accounts")
    assert sum_mrr is not None
    assert sum_mrr.resolved_sql_expr == "SUM(total_mrr)"
    assert sum_mrr.label == "Sum Mrr"

    churn_rate = registry.get_metric("account_churn_rate")
    assert churn_rate is not None
    assert churn_rate.resolved_sql_expr == (
        "(COUNT(DISTINCT CASE WHEN is_churned = 1 THEN account_id END)) "
        "/ NULLIF((COUNT(DISTINCT account_id)), 0)"
    )
    assert churn_rate.referenced_metrics == ("churned_accounts", "total_accounts")
    assert set(churn_rate.referenced_columns) == {"is_churned", "account_id"}

    # AI context hides restricted 'email' and hidden 'internal_token' by default
    ai_prompt = registry.format_for_ai()
    assert "`account_id`" in ai_prompt
    assert "`total_mrr`" in ai_prompt
    assert "`email`" not in ai_prompt
    assert "`internal_token`" not in ai_prompt


def test_cyclic_metric_dependency_raises_error(tmp_path: Path) -> None:
    schema_file = _write_yaml(
        tmp_path / "cyclic.yml",
        """
version: 2
models:
  - name: test_model
    columns:
      - name: val
        config:
          meta:
            metrics:
              metric_a:
                type: number
                sql: "${metric_b} + 1"
              metric_b:
                type: number
                sql: "${metric_a} + 1"
""",
    )
    with pytest.raises(MetadataError, match="cyclic metric dependency"):
        DbtMetadataLoader().load(dbt_schema_path=schema_file)


def test_unknown_metric_reference_raises_error(tmp_path: Path) -> None:
    schema_file = _write_yaml(
        tmp_path / "unknown_ref.yml",
        """
version: 2
models:
  - name: test_model
    columns:
      - name: val
        config:
          meta:
            metrics:
              bad_metric:
                type: sum
                sql: "${does_not_exist}"
""",
    )
    with pytest.raises(MetadataError, match="unknown reference"):
        DbtMetadataLoader().load(dbt_schema_path=schema_file)


def test_nested_aggregation_on_non_number_metric_raises_error(tmp_path: Path) -> None:
    schema_file = _write_yaml(
        tmp_path / "nested_agg.yml",
        """
version: 2
models:
  - name: test_model
    columns:
      - name: val
        config:
          meta:
            metrics:
              base_sum:
                type: sum
                sql: "${val}"
              invalid_avg_of_sum:
                type: average
                sql: "${base_sum}"
""",
    )
    with pytest.raises(MetadataError, match="must use type 'number'"):
        DbtMetadataLoader().load(dbt_schema_path=schema_file)


def test_missing_physical_column_strict_vs_non_strict(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "orders.csv").write_text("order_id\n1\n", encoding="utf-8")

    schema_file = _write_yaml(
        tmp_path / "schema.yml",
        """
version: 2
models:
  - name: orders
    columns:
      - name: order_id
      - name: missing_col
""",
    )

    with pytest.raises(MetadataError, match="missing from physical CSV"):
        DbtMetadataLoader(strict_physical_columns=True).load(schema_file, data_root=data_dir)

    registry = DbtMetadataLoader(strict_physical_columns=False).load(
        schema_file, data_root=data_dir
    )
    assert registry.reconciliation_report.missing_physical_columns_by_model == {
        "orders": ("missing_col",)
    }
    col = registry.resolve_column("orders", "missing_col")
    assert col is not None and not col.exists_in_physical


def test_duplicate_csv_stems_across_subdirectories_raises_error(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "a" / "dup.csv").write_text("id\n1\n", encoding="utf-8")
    (tmp_path / "b" / "dup.csv").write_text("id\n2\n", encoding="utf-8")
    schema_file = _write_yaml(tmp_path / "schema.yml", "version: 2\nmodels: []\n")

    with pytest.raises(MetadataError, match="Ambiguous CSV table stem"):
        DbtMetadataLoader().load(schema_file, data_root=tmp_path)


def test_cli_error_handling_for_missing_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    exit_code = cli_main(["--schema", str(tmp_path / "nonexistent.yml")])
    assert exit_code == 1
    captured = capsys.readouterr()
    assert "MetadataError" in captured.err
