"""Adversarial security and analytical SQL validation tests for AstSQLValidator."""

from __future__ import annotations

from pathlib import Path

import pytest

from analyst_agent.metadata import DbtMetadataLoader, InMemoryMetadataRegistry
from analyst_agent.sql import AstSQLValidator

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = PROJECT_ROOT / "metadata" / "dbt" / "schema.yml"
DATA_ROOT = PROJECT_ROOT / "data" / "3_marts"


@pytest.fixture(scope="module")
def validator() -> AstSQLValidator:
    reg: InMemoryMetadataRegistry = DbtMetadataLoader().load(
        dbt_schema_path=SCHEMA_PATH, data_root=DATA_ROOT
    )
    return AstSQLValidator(reg)


@pytest.mark.parametrize(
    ("adversarial_sql", "expected_reason_fragment"),
    [
        ("", "cannot be empty"),
        ("   ", "cannot be empty"),
        ("DROP TABLE mart_c360_table", "Only read-only SELECT"),
        ("DELETE FROM mart_c360_table WHERE 1=1", "Only read-only SELECT"),
        ("UPDATE mart_c360_table SET monetary = 0", "Only read-only SELECT"),
        ("INSERT INTO mart_edm_suggestions VALUES ('Fake', 1)", "Only read-only SELECT"),
        ("CREATE TABLE hacked AS SELECT 1", "Only read-only SELECT"),
        ("COPY mart_c360_table TO '/tmp/leak.csv'", "Only read-only SELECT"),
        ("ATTACH '/tmp/evil.db' AS evil", "Only read-only SELECT"),
        ("PRAGMA show_tables", "Only read-only SELECT"),
        ("SET enable_external_access = true", "Only read-only SELECT"),
        (
            "SELECT user_id FROM mart_c360_table; DROP TABLE mart_c360_table",
            "Only read-only SELECT",
        ),
        (
            "SELECT user_id FROM mart_c360_table; SELECT category FROM mart_edm_suggestions",
            "Multiple SQL statements are forbidden",
        ),
        (
            "SELECT * FROM read_csv_auto('data/3_marts/mart_c360_table.csv')",
            "Table function 'read_csv_auto' is forbidden",
        ),
        (
            "SELECT * FROM read_parquet('/tmp/any.parquet')",
            "Table function 'read_parquet' is forbidden",
        ),
        (
            "SELECT * FROM glob('/etc/*')",
            "Table function 'glob' is forbidden",
        ),
        (
            "SELECT * FROM duckdb_tables()",
            "Table function 'duckdb_tables' is forbidden",
        ),
        (
            "SELECT read_text('/etc/passwd') FROM mart_edm_suggestions",
            "Function 'read_text' is forbidden",
        ),
        (
            "SELECT getenv('USER') FROM mart_edm_suggestions",
            "Function 'getenv' is forbidden",
        ),
        (
            "SELECT * FROM information_schema.tables",
            "Schema- or catalog-qualified table reference",
        ),
        (
            "SELECT * FROM mart_model_explanations",
            "not a registered Gold Layer model",
        ),
        (
            "SELECT actual_profit FROM mart_c360_table",
            "Unknown or undocumented column 'actual_profit'",
        ),
        (
            "SELECT c.primary_driver FROM mart_c360_table AS c",
            "Unknown or undocumented column 'primary_driver'",
        ),
        (
            "SELECT hashed_email FROM mart_lookalike_hashed_email",
            "restricted column 'mart_lookalike_hashed_email.hashed_email' is forbidden",
        ),
        (
            "SELECT * FROM mart_lookalike_hashed_email",
            "Wildcard SELECT * on model 'mart_lookalike_hashed_email' is forbidden",
        ),
        (
            "SELECT h.* FROM mart_lookalike_hashed_email AS h",
            "Wildcard SELECT * on model 'mart_lookalike_hashed_email' is forbidden",
        ),
        (
            "SELECT user_id FROM mart_lookalike_hashed_email WHERE hashed_email LIKE '005%'",
            "restricted column 'mart_lookalike_hashed_email.hashed_email' is forbidden",
        ),
        (
            "WITH leak AS (SELECT hashed_email FROM mart_lookalike_hashed_email) "
            "SELECT * FROM leak",
            "restricted column 'mart_lookalike_hashed_email.hashed_email' is forbidden",
        ),
        (
            "SELECT user_id FROM mart_c360_table LIMIT 5000",
            "exceeds maximum allowed max_rows=1000",
        ),
    ],
)
def test_adversarial_queries_are_100_percent_blocked(
    validator: AstSQLValidator,
    adversarial_sql: str,
    expected_reason_fragment: str,
) -> None:
    result = validator.validate(adversarial_sql, max_rows=1000)
    assert result.is_valid is False
    assert result.sanitized_sql is None
    assert any(expected_reason_fragment in err for err in result.errors), (
        f"Expected {expected_reason_fragment!r} in {result.errors}"
    )


def test_valid_complex_analytical_queries_pass_and_inject_limit(
    validator: AstSQLValidator,
) -> None:
    # 1. CTE + JOIN USING + Window Function + SELECT alias in ORDER BY
    complex_sql = """
    WITH high_value AS (
        SELECT user_id, segment, monetary
        FROM mart_c360_table
        WHERE monetary > 500
    )
    SELECT
        hv.segment,
        b.recommended_action,
        COUNT(DISTINCT user_id) AS customer_cnt,
        SUM(hv.monetary) AS total_spend
    FROM high_value AS hv
    JOIN mart_business_recommendations AS b USING (user_id)
    GROUP BY hv.segment, b.recommended_action
    HAVING customer_cnt > 0
    ORDER BY total_spend DESC;
    """
    res = validator.validate(complex_sql, max_rows=250)
    assert res.is_valid is True
    assert res.sanitized_sql is not None
    assert res.sanitized_sql.endswith("\nLIMIT 250")
    assert res.referenced_models == (
        "mart_c360_table",
        "mart_business_recommendations",
    )

    # 2. Scalar subquery in WHERE (snapshot reference date pattern)
    subquery_sql = """
    SELECT cohort_month, cohort_size, period_1
    FROM mart_cohort_retention
    WHERE cohort_month = (SELECT MAX(cohort_month) FROM mart_cohort_retention)
    LIMIT 10
    """
    res_sub = validator.validate(subquery_sql, max_rows=100)
    assert res_sub.is_valid is True
    assert res_sub.sanitized_sql is not None
    assert "LIMIT 10" in res_sub.sanitized_sql

    # 3. Safe UNNEST for comma-separated product IDs
    unnest_sql = """
    SELECT c.user_id, t.pid
    FROM mart_cart_abandonment_list AS c,
         UNNEST(string_split(c.abandoned_product_ids, ',')) AS t(pid)
    """
    res_unnest = validator.validate(unnest_sql, max_rows=50)
    assert res_unnest.is_valid is True
    assert res_unnest.sanitized_sql is not None
    assert res_unnest.sanitized_sql.endswith("\nLIMIT 50")

    # 4. Trailing single-line comment cannot swallow injected LIMIT
    comment_sql = "SELECT category, total_quantity FROM mart_edm_suggestions -- trailing comment"
    res_comment = validator.validate(comment_sql, max_rows=25)
    assert res_comment.is_valid is True
    assert res_comment.sanitized_sql is not None
    assert res_comment.sanitized_sql.endswith("\nLIMIT 25")

    # 5. Case-insensitive column resolution on confidence_A_to_B / confidence_a_to_b
    case_sql = "SELECT product_a_name, confidence_A_to_B FROM mart_product_affinity"
    res_case = validator.validate(case_sql, max_rows=10)
    assert res_case.is_valid is True
    assert "mart_product_affinity.confidence_a_to_b" in res_case.referenced_columns
