"""Unit tests for the Business Context Layer schemas, loader, and cross-validator."""

from __future__ import annotations

from pathlib import Path

import pytest

from analyst_agent.context import (
    GOALS_FILENAME,
    GUIDELINES_FILENAME,
    KPIS_FILENAME,
    RULES_FILENAME,
    YamlBusinessContextLoader,
)
from analyst_agent.exceptions import ContextValidationError
from analyst_agent.metadata import DbtMetadataLoader, InMemoryMetadataRegistry

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = PROJECT_ROOT / "metadata" / "dbt" / "schema.yml"
DATA_ROOT = PROJECT_ROOT / "data" / "3_marts"


@pytest.fixture(scope="module")
def meta_registry() -> InMemoryMetadataRegistry:
    return DbtMetadataLoader().load(dbt_schema_path=SCHEMA_PATH, data_root=DATA_ROOT)


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


def test_graceful_fallback_when_context_dir_missing_or_empty(
    tmp_path: Path, meta_registry: InMemoryMetadataRegistry
) -> None:
    loader = YamlBusinessContextLoader()

    reg_none = loader.load(None, meta_registry)
    assert reg_none.is_empty()
    assert reg_none.format_for_ai() == ""

    reg_missing = loader.load(tmp_path / "does_not_exist", meta_registry)
    assert reg_missing.is_empty()

    empty_dir = tmp_path / "empty_ctx"
    empty_dir.mkdir()
    _write(empty_dir / RULES_FILENAME, "")
    reg_empty = loader.load(empty_dir, meta_registry)
    assert reg_empty.is_empty()


def test_valid_context_loading_draft_isolation_and_retrieval(
    tmp_path: Path, meta_registry: InMemoryMetadataRegistry
) -> None:
    ctx_dir = tmp_path / "business_context"
    ctx_dir.mkdir()

    _write(
        ctx_dir / KPIS_FILENAME,
        """
schema_version: "1.0"
kpis:
  - id: "kpi_sentiment_risk_rate"
    name: "Customer Sentiment Risk Rate"
    aliases: ["情緒風險率"]
    status: "verified"
    business_definition: "Share of customers with negative review risk flag."
    primary_model: "mart_c360_table"
    dbt_metric_ref: "sentiment_risk_rate"
    referenced_columns:
      - "mart_c360_table.user_id"
      - "risk_flag"
    calculation_logic: "at_risk_customers / total_customers"
    aggregation_method: "ratio"
    unit_and_format:
      unit: "ratio_0_to_1"
      display_format: "percent_2dp"
    caveats:
      - "Reflects review sentiment, not behavioral churn list."

  - id: "kpi_draft_cohort_retention"
    name: "Cohort Retention Rate"
    status: "draft_pending_clarification"
    business_definition: "Monthly cohort retention."
    primary_model: "mart_cohort_retention"
    referenced_columns:
      - "cohort_month"
      - "cohort_size"
      - "period_1"
    calculation_logic: "Weighted by cohort_size"
    aggregation_method: "weighted_avg"
    unit_and_format:
      unit: "ratio_0_to_1"
      display_format: "percent_1dp"
""",
    )

    _write(
        ctx_dir / GOALS_FILENAME,
        """
schema_version: "1.0"
domain: "ecommerce"
goals:
  - id: "goal_retention"
    name: "Customer Retention"
    description: "Reduce churn among high-value segments."
    priority: "high"
    intent_keywords: ["churn", "retention", "留存"]
    related_kpis:
      - "kpi_sentiment_risk_rate"
      - "kpi_draft_cohort_retention"
    relevant_models:
      - "mart_c360_table"
      - "mart_cohort_retention"
""",
    )

    _write(
        ctx_dir / RULES_FILENAME,
        """
schema_version: "1.0"
rules:
  - id: "rule_pain_points_na"
    title: "Exclude literal N/A in top_pain_points"
    category: "data_hygiene"
    enforcement_stage: ["sql_generation", "interpretation"]
    severity: "mandatory"
    applies_to_models:
      - "mart_product_health_report"
      - "mart_sleepy_product_health"
    applies_to_columns:
      - "top_pain_points"
    constraint_description: "top_pain_points stores literal 'N/A' when empty."
    sql_or_logic_guidance: "Filter UPPER(TRIM(top_pain_points)) <> 'N/A'."

  - id: "rule_global_grain"
    title: "No daily order grain"
    category: "scope_boundary"
    enforcement_stage: ["planning"]
    severity: "mandatory"
    applies_to_models: ["*"]
    constraint_description: "Dataset contains customer/product snapshots and monthly cohorts only."
""",
    )

    _write(
        ctx_dir / GUIDELINES_FILENAME,
        """
schema_version: "1.0"
guidelines:
  - id: "guide_cohort_arpu"
    scenario_name: "Cohort Retention & ARPU Diagnosis"
    trigger_intents: ["cohort", "arpu"]
    recommended_models:
      - "mart_cohort_retention"
      - "mart_cohort_revenue"
    join_keys:
      - "mart_cohort_retention.cohort_month = mart_cohort_revenue.cohort_month"
    analytical_steps:
      - "Join retention and revenue on cohort_month."
""",
    )

    # Strict verified_only=True hides draft KPIs
    verified_reg = YamlBusinessContextLoader(verified_only=True).load(ctx_dir, meta_registry)
    assert verified_reg.domain == "ecommerce"
    assert [k.id for k in verified_reg.list_kpis()] == ["kpi_sentiment_risk_rate"]
    assert verified_reg.list_goals()[0].related_kpis == ("kpi_sentiment_risk_rate",)

    # Wildcard '*' rule applies to every model; stage filter works
    c360_rules = verified_reg.get_applicable_rules(["mart_c360_table"])
    assert [r.id for r in c360_rules] == ["rule_global_grain"]
    prod_sql_rules = verified_reg.get_applicable_rules(
        ["mart_product_health_report"], stage="sql_generation"
    )
    assert [r.id for r in prod_sql_rules] == ["rule_pain_points_na"]

    # verified_only=False includes draft KPIs and marks them in AI prompt output
    preview_reg = YamlBusinessContextLoader(verified_only=False).load(ctx_dir, meta_registry)
    assert len(preview_reg.list_kpis()) == 2
    prompt_text = preview_reg.format_for_ai(
        model_names=["mart_cohort_retention"], keywords=["retention", "cohort"]
    )
    assert "[DRAFT - PENDING SIGN-OFF]" in prompt_text
    assert "Cohort Retention & ARPU Diagnosis" in prompt_text


@pytest.mark.parametrize(
    ("filename", "yaml_body", "expected_error_match"),
    [
        (
            GOALS_FILENAME,
            """
schema_version: "1.0"
domain: "ecommerce"
goals:
  - id: "g1"
    name: "Bad Model Goal"
    description: "desc"
    priority: "high"
    relevant_models: ["mart_non_existent_table"]
""",
            "unknown model 'mart_non_existent_table'",
        ),
        (
            GOALS_FILENAME,
            """
schema_version: "1.0"
domain: "ecommerce"
goals:
  - id: "g1"
    name: "Broken KPI Link"
    description: "desc"
    priority: "high"
    related_kpis: ["kpi_does_not_exist"]
    relevant_models: ["mart_c360_table"]
""",
            "undefined KPI id 'kpi_does_not_exist'",
        ),
        (
            KPIS_FILENAME,
            """
schema_version: "1.0"
kpis:
  - id: "k1"
    name: "Bad Metric Ref"
    status: "verified"
    business_definition: "def"
    primary_model: "mart_c360_table"
    dbt_metric_ref: "non_existent_metric"
    referenced_columns: ["user_id"]
    calculation_logic: "count"
    aggregation_method: "count_distinct"
    unit_and_format:
      unit: "count"
      display_format: "integer"
""",
            "unknown dbt_metric_ref 'non_existent_metric'",
        ),
        (
            KPIS_FILENAME,
            """
schema_version: "1.0"
kpis:
  - id: "k1"
    name: "Bad Column Ref"
    status: "verified"
    business_definition: "def"
    primary_model: "mart_c360_table"
    referenced_columns: ["actual_profit"]
    calculation_logic: "sum"
    aggregation_method: "sum"
    unit_and_format:
      unit: "currency"
      display_format: "currency"
""",
            "unknown column 'actual_profit'",
        ),
        (
            RULES_FILENAME,
            """
schema_version: "1.0"
rules:
  - id: "r1"
    title: "Bad Rule Column"
    category: "data_hygiene"
    enforcement_stage: ["sql_generation"]
    severity: "mandatory"
    applies_to_models: ["mart_product_health_report"]
    applies_to_columns: ["typo_column"]
    constraint_description: "desc"
""",
            "unknown column 'typo_column'",
        ),
        (
            GUIDELINES_FILENAME,
            """
schema_version: "1.0"
guidelines:
  - id: "gl1"
    scenario_name: "Bad Guideline Model"
    recommended_models: ["mart_ops_daily_kpi"]
    analytical_steps: ["step 1"]
""",
            "unknown model 'mart_ops_daily_kpi'",
        ),
    ],
)
def test_cross_layer_validation_catches_broken_references(
    tmp_path: Path,
    meta_registry: InMemoryMetadataRegistry,
    filename: str,
    yaml_body: str,
    expected_error_match: str,
) -> None:
    ctx_dir = tmp_path / "broken_ctx"
    ctx_dir.mkdir()
    _write(ctx_dir / filename, yaml_body)

    with pytest.raises(ContextValidationError, match=expected_error_match):
        YamlBusinessContextLoader().load(ctx_dir, meta_registry)
