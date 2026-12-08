"""Receive one decision from the user's running external agent session."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from analyst_agent.exceptions import AnalystAgentError
from analyst_agent.llm.base import Context, Intent, Plan
from analyst_agent.llm.presentation import LocalResultPresentation


class AgentDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    question: str = Field(min_length=1)
    action: Literal["query", "clarify", "unavailable"]
    analysis_focus: str = ""
    description: str = Field(min_length=1)
    models: tuple[str, ...] = ()
    sql: str = ""
    chart: Literal["bar", "line"] = "bar"

    @model_validator(mode="after")
    def check_action(self) -> "AgentDecision":
        if self.action == "query" and not (self.sql and self.models):
            raise ValueError("查詢需要指定 models 與 sql")
        if self.action != "query" and self.sql:
            raise ValueError("釐清問題或說明限制時不能附加 SQL")
        return self


class ExternalAgentProvider(LocalResultPresentation):
    def __init__(self, decision: AgentDecision) -> None:
        self.decision = decision

    def intent(self, question: str) -> Intent:
        if question != self.decision.question:
            raise AnalystAgentError("分析決策的問句與本次提問不同")
        return Intent(question, self.decision.models)

    def plan(self, intent: Intent, context: Context) -> Plan:
        decision = self.decision
        limitation = decision.description if decision.action != "query" else ""
        return Plan(decision.description, limitation, decision.chart)

    def sql(
        self, intent: Intent, context: Context, plan: Plan, dialect: str, errors: tuple[str, ...]
    ) -> str:
        if errors:
            raise AnalystAgentError("請依驗證結果修正 SQL：" + " / ".join(errors))
        return self.decision.sql
