"""Pydantic v2 schema models for the Business Context Layer."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

GoalPriority = Literal["critical", "high", "medium", "low"]
KPIStatus = Literal["verified", "draft_pending_clarification"]
AggregationMethod = Literal["sum", "count_distinct", "simple_avg", "weighted_avg", "ratio"]
RuleCategory = Literal[
    "data_hygiene",
    "metric_disambiguation",
    "temporal_anchor",
    "access_governance",
    "scope_boundary",
]
EnforcementStage = Literal["planning", "sql_generation", "sql_validation", "interpretation"]
RuleSeverity = Literal["mandatory", "advisory"]


class _FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class UnitAndFormat(_FrozenModel):
    """Display unit and formatting hint for a KPI."""

    unit: str = Field(min_length=1)
    display_format: str = Field(min_length=1)


class VisualizationHint(_FrozenModel):
    """Optional default visualization suggestion for an analysis scenario."""

    chart_type: str | None = None
    x_field: str | None = None
    y_fields: tuple[str, ...] = ()
    orientation: Literal["v", "h"] | None = None


class BusinessGoal(_FrozenModel):
    """High-level business objective linked to KPIs and dbt models."""

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    priority: GoalPriority
    intent_keywords: tuple[str, ...] = ()
    related_kpis: tuple[str, ...] = ()
    relevant_models: tuple[str, ...] = Field(min_length=1)
    expected_outcomes: tuple[str, ...] = ()


class KPIDefinition(_FrozenModel):
    """Canonical business KPI definition, formula explanation, and caveats."""

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    aliases: tuple[str, ...] = ()
    status: KPIStatus
    business_definition: str = Field(min_length=1)
    primary_model: str = Field(min_length=1)
    dbt_metric_ref: str | None = None
    referenced_columns: tuple[str, ...] = Field(min_length=1)
    calculation_logic: str = Field(min_length=1)
    aggregation_method: AggregationMethod
    unit_and_format: UnitAndFormat
    caveats: tuple[str, ...] = ()


class BusinessRule(_FrozenModel):
    """Mandatory or advisory business rule enforced during analysis or SQL validation."""

    id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    category: RuleCategory
    enforcement_stage: tuple[EnforcementStage, ...] = Field(min_length=1)
    severity: RuleSeverity
    applies_to_models: tuple[str, ...] = Field(min_length=1)
    excluded_models: tuple[str, ...] = ()
    applies_to_columns: tuple[str, ...] = ()
    constraint_description: str = Field(min_length=1)
    sql_or_logic_guidance: str | None = None


class AnalysisGuideline(_FrozenModel):
    """Recommended multi-step analytical playbook for common business questions."""

    id: str = Field(min_length=1)
    scenario_name: str = Field(min_length=1)
    trigger_intents: tuple[str, ...] = ()
    recommended_models: tuple[str, ...] = Field(min_length=1)
    join_keys: tuple[str, ...] = ()
    analytical_steps: tuple[str, ...] = Field(min_length=1)
    pitfalls_to_avoid: tuple[str, ...] = ()
    visualization_hint: VisualizationHint | None = None


class BusinessGoalsFile(_FrozenModel):
    schema_version: Literal["1.0"]
    domain: str = Field(min_length=1)
    goals: tuple[BusinessGoal, ...] = ()


class KPIDefinitionsFile(_FrozenModel):
    schema_version: Literal["1.0"]
    domain: str | None = None
    kpis: tuple[KPIDefinition, ...] = ()


class BusinessRulesFile(_FrozenModel):
    schema_version: Literal["1.0"]
    domain: str | None = None
    rules: tuple[BusinessRule, ...] = ()


class AnalysisGuidelinesFile(_FrozenModel):
    schema_version: Literal["1.0"]
    domain: str | None = None
    guidelines: tuple[AnalysisGuideline, ...] = ()
