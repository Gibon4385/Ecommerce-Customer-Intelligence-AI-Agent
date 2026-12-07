"""Read-only registry for querying validated business context definitions."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Protocol

from analyst_agent.context.models import (
    AnalysisGuideline,
    BusinessGoal,
    BusinessRule,
    EnforcementStage,
    KPIDefinition,
)
from analyst_agent.metadata import InMemoryMetadataRegistry


class BusinessContextRegistry(Protocol):
    """Protocol for retrieving business goals, KPIs, rules, and guidelines."""

    @property
    def domain(self) -> str | None: ...

    def is_empty(self) -> bool: ...

    def list_goals(self) -> list[BusinessGoal]: ...

    def list_kpis(self) -> list[KPIDefinition]: ...

    def list_rules(self) -> list[BusinessRule]: ...

    def list_guidelines(self) -> list[AnalysisGuideline]: ...

    def match_goals(self, keywords: Sequence[str], top_k: int = 3) -> list[BusinessGoal]: ...

    def get_kpis_for_models(self, model_names: Sequence[str]) -> list[KPIDefinition]: ...

    def get_applicable_rules(
        self,
        model_names: Sequence[str],
        stage: EnforcementStage | None = None,
    ) -> list[BusinessRule]: ...

    def match_guidelines(
        self,
        keywords: Sequence[str],
        model_names: Sequence[str] | None = None,
        top_k: int = 3,
    ) -> list[AnalysisGuideline]: ...

    def format_for_ai(
        self,
        model_names: Sequence[str] | None = None,
        keywords: Sequence[str] | None = None,
    ) -> str: ...


class InMemoryBusinessContextRegistry:
    """Domain-agnostic in-memory implementation of BusinessContextRegistry."""

    def __init__(
        self,
        goals: Sequence[BusinessGoal] = (),
        kpis: Sequence[KPIDefinition] = (),
        rules: Sequence[BusinessRule] = (),
        guidelines: Sequence[AnalysisGuideline] = (),
        domain: str | None = None,
    ) -> None:
        self._goals = tuple(goals)
        self._kpis = tuple(kpis)
        self._rules = tuple(rules)
        self._guidelines = tuple(guidelines)
        self._domain = domain

    @property
    def domain(self) -> str | None:
        return self._domain

    def is_empty(self) -> bool:
        return not (self._goals or self._kpis or self._rules or self._guidelines)

    def list_goals(self) -> list[BusinessGoal]:
        return list(self._goals)

    def list_kpis(self) -> list[KPIDefinition]:
        return list(self._kpis)

    def query_metadata(self, metadata: InMemoryMetadataRegistry) -> InMemoryMetadataRegistry:
        """Build the model allowlist used by the planner, validator and database."""
        excluded = {name.casefold() for rule in self._rules for name in rule.excluded_models}
        return InMemoryMetadataRegistry(
            [model for model in metadata.list_models() if model.name.casefold() not in excluded],
            metadata.reconciliation_report,
        )

    def list_rules(self) -> list[BusinessRule]:
        return list(self._rules)

    def list_guidelines(self) -> list[AnalysisGuideline]:
        return list(self._guidelines)

    def match_goals(self, keywords: Sequence[str], top_k: int = 3) -> list[BusinessGoal]:
        terms = _normalize_terms(keywords)
        if not terms:
            return list(self._goals[: max(top_k, 0)])

        scored: list[tuple[int, int, BusinessGoal]] = []
        for idx, goal in enumerate(self._goals):
            haystack = " ".join([goal.name, goal.description, *goal.intent_keywords]).lower()
            score = sum(3 if term in haystack else 0 for term in terms)
            if score > 0:
                scored.append((score, -idx, goal))

        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [item[2] for item in scored[: max(top_k, 0)]]

    def get_kpis_for_models(self, model_names: Sequence[str]) -> list[KPIDefinition]:
        target_set = {name.strip().lower() for name in model_names if name.strip()}
        if not target_set:
            return list(self._kpis)
        return [kpi for kpi in self._kpis if kpi.primary_model.lower() in target_set]

    def get_applicable_rules(
        self,
        model_names: Sequence[str],
        stage: EnforcementStage | None = None,
    ) -> list[BusinessRule]:
        target_set = {name.strip().lower() for name in model_names if name.strip()}
        matched: list[BusinessRule] = []
        for rule in self._rules:
            if stage is not None and stage not in rule.enforcement_stage:
                continue
            rule_models = {m.lower() for m in rule.applies_to_models}
            if "*" in rule_models or not target_set or (rule_models & target_set):
                matched.append(rule)
        return matched

    def match_guidelines(
        self,
        keywords: Sequence[str],
        model_names: Sequence[str] | None = None,
        top_k: int = 3,
    ) -> list[AnalysisGuideline]:
        terms = _normalize_terms(keywords)
        model_set = {m.strip().lower() for m in (model_names or ()) if m.strip()}

        scored: list[tuple[int, int, AnalysisGuideline]] = []
        for idx, guide in enumerate(self._guidelines):
            score = 0
            haystack = " ".join([guide.scenario_name, *guide.trigger_intents]).lower()
            for term in terms:
                if term in haystack:
                    score += 3
            guide_models = {m.lower() for m in guide.recommended_models}
            score += 2 * len(guide_models & model_set)
            if score > 0 or (not terms and not model_set):
                scored.append((score, -idx, guide))

        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [item[2] for item in scored[: max(top_k, 0)]]

    def format_for_ai(
        self,
        model_names: Sequence[str] | None = None,
        keywords: Sequence[str] | None = None,
    ) -> str:
        """Format relevant business context as concise prompt instructions for the AI."""
        if self.is_empty():
            return ""

        models_list = list(model_names or ())
        kw_list = list(keywords or ())

        goals = self.match_goals(kw_list) if kw_list else self.list_goals()
        kpis = self.get_kpis_for_models(models_list)
        rules = self.get_applicable_rules(models_list)
        guidelines = self.match_guidelines(kw_list, model_names=models_list)

        sections: list[str] = []
        if goals:
            goal_lines = ["### Business Goals"]
            for g in goals:
                goal_lines.append(f"  - [{g.priority.upper()}] {g.name}: {g.description}")
            sections.append("\n".join(goal_lines))

        if kpis:
            kpi_lines = ["### Canonical KPI Definitions"]
            for k in kpis:
                draft_tag = (
                    " [DRAFT - PENDING SIGN-OFF]"
                    if k.status == "draft_pending_clarification"
                    else ""
                )
                kpi_lines.append(
                    f"  - `{k.id}` ({k.name}){draft_tag}: {k.business_definition} "
                    f"| Logic: {k.calculation_logic} "
                    f"| Format: {k.unit_and_format.display_format}"
                )
                for caveat in k.caveats:
                    kpi_lines.append(f"      * Caveat: {caveat}")
            sections.append("\n".join(kpi_lines))

        if rules:
            rule_lines = ["### Business Rules & Constraints"]
            for r in rules:
                rule_lines.append(
                    f"  - [{r.severity.upper()}] {r.title}: {r.constraint_description}"
                )
                if r.sql_or_logic_guidance:
                    rule_lines.append(f"      * Guidance: {r.sql_or_logic_guidance}")
            sections.append("\n".join(rule_lines))

        if guidelines:
            guide_lines = ["### Analysis Guidelines"]
            for gl in guidelines:
                guide_lines.append(
                    f"  - {gl.scenario_name} (models: {', '.join(gl.recommended_models)})"
                )
                for step in gl.analytical_steps:
                    guide_lines.append(f"      * {step}")
            sections.append("\n".join(guide_lines))

        return "\n\n".join(sections)


def _normalize_terms(keywords: Sequence[str]) -> list[str]:
    terms: list[str] = []
    for raw in keywords:
        for token in re.split(r"[\s,;/]+", raw.strip().lower()):
            if token:
                terms.append(token)
    return terms
