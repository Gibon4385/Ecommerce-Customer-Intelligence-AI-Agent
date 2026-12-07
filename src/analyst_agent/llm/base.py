"""Typed requests shared by offline fixtures and future model providers."""

from dataclasses import dataclass
from typing import Protocol

from analyst_agent.db.base import QueryResult


@dataclass(frozen=True)
class Intent:
    question: str
    keywords: tuple[str, ...]


@dataclass(frozen=True)
class Context:
    models: tuple[str, ...]
    schema: str
    business: str
    metrics: dict[str, str]


@dataclass(frozen=True)
class Plan:
    description: str
    limitation: str = ""
    chart: str = "bar"


class LLMProvider(Protocol):
    def intent(self, question: str) -> Intent: ...
    def plan(self, intent: Intent, context: Context) -> Plan: ...
    def sql(
        self, intent: Intent, context: Context, plan: Plan, dialect: str, errors: tuple[str, ...]
    ) -> str: ...
    def interpret(self, result: QueryResult, context: Context, plan: Plan) -> str: ...
    def html_layout(self, result: QueryResult, plan: Plan, theme: str) -> str: ...
