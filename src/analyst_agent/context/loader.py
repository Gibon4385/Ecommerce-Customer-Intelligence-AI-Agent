"""YAML loader and cross-layer validator for the Business Context Layer."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import yaml
from pydantic import BaseModel, ValidationError

from analyst_agent.context.models import (
    AnalysisGuideline,
    AnalysisGuidelinesFile,
    BusinessGoal,
    BusinessGoalsFile,
    BusinessRule,
    BusinessRulesFile,
    KPIDefinition,
    KPIDefinitionsFile,
)
from analyst_agent.context.registry import InMemoryBusinessContextRegistry
from analyst_agent.exceptions import ContextValidationError
from analyst_agent.metadata.registry import MetadataRegistry

GOALS_FILENAME = "business_goals.yaml"
KPIS_FILENAME = "kpi_definitions.yaml"
RULES_FILENAME = "business_rules.yaml"
GUIDELINES_FILENAME = "analysis_guidelines.yaml"


class YamlBusinessContextLoader:
    """Loads business context YAML files and cross-validates references against dbt metadata."""

    def __init__(self, verified_only: bool = True) -> None:
        self._verified_only = verified_only

    def load(
        self,
        context_dir: Path | None,
        metadata_registry: MetadataRegistry,
    ) -> InMemoryBusinessContextRegistry:
        """Load and validate context files, falling back to an empty registry if absent."""
        if context_dir is None or not context_dir.exists():
            return InMemoryBusinessContextRegistry()

        if not context_dir.is_dir():
            raise ContextValidationError(f"Business context path is not a directory: {context_dir}")

        goals_file = _load_optional_yaml_model(context_dir / GOALS_FILENAME, BusinessGoalsFile)
        kpis_file = _load_optional_yaml_model(context_dir / KPIS_FILENAME, KPIDefinitionsFile)
        rules_file = _load_optional_yaml_model(context_dir / RULES_FILENAME, BusinessRulesFile)
        guidelines_file = _load_optional_yaml_model(
            context_dir / GUIDELINES_FILENAME, AnalysisGuidelinesFile
        )

        all_goals = goals_file.goals if goals_file is not None else ()
        all_kpis = kpis_file.kpis if kpis_file is not None else ()
        all_rules = rules_file.rules if rules_file is not None else ()
        all_guidelines = guidelines_file.guidelines if guidelines_file is not None else ()

        _ensure_unique_ids([g.id for g in all_goals], GOALS_FILENAME, "goal")
        _ensure_unique_ids([k.id for k in all_kpis], KPIS_FILENAME, "KPI")
        _ensure_unique_ids([r.id for r in all_rules], RULES_FILENAME, "rule")
        _ensure_unique_ids([gl.id for gl in all_guidelines], GUIDELINES_FILENAME, "guideline")

        all_kpi_ids = {k.id for k in all_kpis}

        _validate_kpis(all_kpis, metadata_registry)
        _validate_goals(all_goals, all_kpi_ids, metadata_registry)
        _validate_rules(all_rules, metadata_registry)
        _validate_guidelines(all_guidelines, metadata_registry)

        if self._verified_only:
            active_kpis = tuple(k for k in all_kpis if k.status == "verified")
            active_kpi_ids = {k.id for k in active_kpis}
            active_goals = tuple(
                g.model_copy(
                    update={
                        "related_kpis": tuple(
                            kid for kid in g.related_kpis if kid in active_kpi_ids
                        )
                    }
                )
                for g in all_goals
            )
        else:
            active_kpis = all_kpis
            active_goals = all_goals

        domain = goals_file.domain if goals_file is not None else None
        return InMemoryBusinessContextRegistry(
            goals=active_goals,
            kpis=active_kpis,
            rules=all_rules,
            guidelines=all_guidelines,
            domain=domain,
        )


def _load_optional_yaml_model[ModelT: BaseModel](
    file_path: Path, schema_cls: type[ModelT]
) -> ModelT | None:
    if not file_path.exists():
        return None

    try:
        raw_text = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ContextValidationError(f"Failed to read {file_path}: {exc}") from exc

    if not raw_text.strip():
        return None

    try:
        parsed = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise ContextValidationError(f"Invalid YAML syntax in {file_path.name}: {exc}") from exc

    if parsed is None:
        return None

    try:
        return schema_cls.model_validate(parsed)
    except ValidationError as exc:
        raise ContextValidationError(
            f"Schema validation failed in {file_path.name}: {exc}"
        ) from exc


def _ensure_unique_ids(ids: Sequence[str], filename: str, label: str) -> None:
    seen: set[str] = set()
    for item_id in ids:
        key = item_id.strip().lower()
        if key in seen:
            raise ContextValidationError(f"Duplicate {label} id {item_id!r} in {filename}")
        seen.add(key)


def _validate_kpis(kpis: Sequence[KPIDefinition], metadata_registry: MetadataRegistry) -> None:
    for kpi in kpis:
        model = metadata_registry.get_model(kpi.primary_model)
        if model is None:
            raise ContextValidationError(
                f"KPI {kpi.id!r} references unknown primary_model {kpi.primary_model!r}"
            )

        if kpi.dbt_metric_ref is not None:
            metric = metadata_registry.get_metric(kpi.dbt_metric_ref, model_name=model.name)
            if metric is None:
                raise ContextValidationError(
                    f"KPI {kpi.id!r} references unknown dbt_metric_ref "
                    f"{kpi.dbt_metric_ref!r} on model {model.name!r}"
                )

        for col_ref in kpi.referenced_columns:
            _validate_column_ref(
                col_ref=col_ref,
                default_models=[model.name],
                metadata_registry=metadata_registry,
                owner_label=f"KPI {kpi.id!r}",
            )


def _validate_goals(
    goals: Sequence[BusinessGoal],
    defined_kpi_ids: set[str],
    metadata_registry: MetadataRegistry,
) -> None:
    for goal in goals:
        for model_name in goal.relevant_models:
            if metadata_registry.get_model(model_name) is None:
                raise ContextValidationError(
                    f"BusinessGoal {goal.id!r} references unknown model {model_name!r}"
                )
        for kpi_id in goal.related_kpis:
            if kpi_id not in defined_kpi_ids:
                raise ContextValidationError(
                    f"BusinessGoal {goal.id!r} references undefined KPI id {kpi_id!r}"
                )


def _validate_rules(rules: Sequence[BusinessRule], metadata_registry: MetadataRegistry) -> None:
    all_model_names = [m.name for m in metadata_registry.list_models()]
    for rule in rules:
        for name in rule.excluded_models:
            if metadata_registry.get_model(name) is None:
                raise ContextValidationError(f"Rule {rule.id!r} excludes unknown model {name!r}")
        target_models: list[str] = []
        for model_name in rule.applies_to_models:
            if model_name.strip() == "*":
                target_models = all_model_names
            else:
                model = metadata_registry.get_model(model_name)
                if model is None:
                    raise ContextValidationError(
                        f"BusinessRule {rule.id!r} references unknown model {model_name!r}"
                    )
                if model.name not in target_models:
                    target_models.append(model.name)

        for col_ref in rule.applies_to_columns:
            _validate_column_ref(
                col_ref=col_ref,
                default_models=target_models,
                metadata_registry=metadata_registry,
                owner_label=f"BusinessRule {rule.id!r}",
            )


def _validate_guidelines(
    guidelines: Sequence[AnalysisGuideline], metadata_registry: MetadataRegistry
) -> None:
    for guide in guidelines:
        for model_name in guide.recommended_models:
            if metadata_registry.get_model(model_name) is None:
                raise ContextValidationError(
                    f"AnalysisGuideline {guide.id!r} references unknown model {model_name!r}"
                )


def _validate_column_ref(
    col_ref: str,
    default_models: Sequence[str],
    metadata_registry: MetadataRegistry,
    owner_label: str,
) -> None:
    cleaned = col_ref.strip()
    if "." in cleaned:
        model_part, col_part = cleaned.split(".", 1)
        model = metadata_registry.get_model(model_part)
        if model is None:
            raise ContextValidationError(
                f"{owner_label} references unknown model {model_part!r} in column {col_ref!r}"
            )
        if metadata_registry.resolve_column(model.name, col_part) is None:
            raise ContextValidationError(
                f"{owner_label} references unknown column {col_part!r} on model {model.name!r}"
            )
        return

    for candidate_model in default_models:
        if metadata_registry.resolve_column(candidate_model, cleaned) is not None:
            return

    raise ContextValidationError(
        f"{owner_label} references unknown column {col_ref!r} "
        f"(not found on models: {list(default_models)})"
    )
