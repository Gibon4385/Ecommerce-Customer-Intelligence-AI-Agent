"""Replay recorded model decisions. Values always come from the database."""

import json
from pathlib import Path
from string import Template

from pydantic import BaseModel, TypeAdapter

from analyst_agent.exceptions import AnalystAgentError
from analyst_agent.llm.base import Context, Intent, Plan
from analyst_agent.llm.presentation import LocalResultPresentation


class Scenario(BaseModel):
    keywords: tuple[str, ...] = ()
    description: str
    limitation: str = ""
    chart: str = "bar"
    sql: str = ""
    correction: str = ""


DEFAULT_SCENARIOS = Path(__file__).with_name("scenarios.json")


class FixtureLLMProvider(LocalResultPresentation):
    def __init__(self, path: Path = DEFAULT_SCENARIOS) -> None:
        self.scenarios = TypeAdapter(dict[str, Scenario]).validate_python(
            json.loads(path.read_text(encoding="utf-8"))
        )

    def intent(self, question: str) -> Intent:
        if question not in self.scenarios:
            raise AnalystAgentError("離線 fixture 支援的問題：" + "、".join(self.scenarios))
        return Intent(question, self.scenarios[question].keywords)

    def plan(self, intent: Intent, context: Context) -> Plan:
        case = self.scenarios[intent.question]
        return Plan(case.description, case.limitation, case.chart)

    def sql(
        self, intent: Intent, context: Context, plan: Plan, dialect: str, errors: tuple[str, ...]
    ) -> str:
        case = self.scenarios[intent.question]
        template = case.correction if errors and case.correction else case.sql
        try:
            return Template(template).substitute(context.metrics)
        except KeyError as exc:
            raise AnalystAgentError(f"找不到已註冊指標 {exc}") from exc
