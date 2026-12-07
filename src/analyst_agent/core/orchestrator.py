"""Domain-independent analysis stages."""

from dataclasses import dataclass
from pathlib import Path

from analyst_agent.context import BusinessContextRegistry
from analyst_agent.db.base import DatabaseAdapter, QueryResult
from analyst_agent.exceptions import SQLValidationError
from analyst_agent.llm.base import Context, Intent, LLMProvider, Plan
from analyst_agent.metadata import MetadataRegistry
from analyst_agent.sql import SQLValidator
from analyst_agent.viz.renderer import render


@dataclass
class IntentAnalyzer:
    provider: LLMProvider

    def analyze(self, question: str) -> Intent:
        return self.provider.intent(question.strip())


@dataclass
class ContextRetriever:
    metadata: MetadataRegistry
    business: BusinessContextRegistry

    def retrieve(self, intent: Intent) -> Context:
        goals = self.business.match_goals(intent.keywords)
        names = [m.name for m in self.metadata.search_models(intent.keywords)]
        names.extend(name for goal in goals for name in goal.relevant_models)
        models = tuple(dict.fromkeys(names))
        metrics = {
            m.name: m.resolved_sql_expr
            for name in reversed(models)
            for m in self.metadata.list_metrics(name)
        }
        return Context(
            models,
            self.metadata.format_for_ai(models),
            self.business.format_for_ai(models, intent.keywords),
            metrics,
        )


@dataclass
class AnalysisPlanner:
    provider: LLMProvider

    def create(self, intent: Intent, context: Context) -> Plan:
        return self.provider.plan(intent, context)


@dataclass
class SQLGenerator:
    provider: LLMProvider
    validator: SQLValidator

    def validated(self, intent: Intent, context: Context, plan: Plan, dialect: str) -> str:
        errors: tuple[str, ...] = ()
        for _ in range(2):
            sql = self.provider.sql(intent, context, plan, dialect, errors)
            check = self.validator.validate(sql)
            if check.is_valid and check.sanitized_sql:
                return check.sanitized_sql
            errors = check.errors
        raise SQLValidationError("SQL 驗證失敗（已重試一次）：" + " / ".join(errors))


@dataclass
class ResultInterpreter:
    provider: LLMProvider

    def summarize(self, result: QueryResult, context: Context, plan: Plan) -> str:
        return self.provider.interpret(result, context, plan)


@dataclass
class AgentResponse:
    plan: Plan | None = None
    sql: str | None = None
    result: QueryResult | None = None
    summary: str = ""
    html: Path | None = None


@dataclass
class AgentOrchestrator:
    provider: LLMProvider
    retriever: ContextRetriever
    validator: SQLValidator
    database: DatabaseAdapter

    def run(
        self,
        question: str,
        response: AgentResponse,
        *,
        template: str = "default",
        chart_type: str | None = None,
        orientation: str = "v",
        output: Path | None = None,
    ) -> AgentResponse:
        intent = IntentAnalyzer(self.provider).analyze(question)
        context = self.retriever.retrieve(intent)
        plan = AnalysisPlanner(self.provider).create(intent, context)
        response.plan = plan
        if plan.limitation:
            response.summary = plan.limitation
            return response
        response.sql = SQLGenerator(self.provider, self.validator).validated(
            intent, context, plan, self.database.dialect
        )
        result = self.database.execute_query(response.sql)
        response.result = result
        response.summary = ResultInterpreter(self.provider).summarize(result, context, plan)
        if output is not None:
            render(
                question,
                response.summary,
                result,
                output,
                template,
                chart_type or plan.chart,
                orientation,
                self.provider.html_layout(result, plan, template),
            )
            response.html = output
        return response
