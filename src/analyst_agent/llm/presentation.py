"""Present verified query results for local providers."""

from analyst_agent.db.base import QueryResult
from analyst_agent.llm.base import Context, Plan


class LocalResultPresentation:
    def interpret(self, result: QueryResult, context: Context, plan: Plan) -> str:
        if not result.rows:
            return "查詢條件內沒有資料。"
        first = ", ".join(f"{k}={v}" for k, v in zip(result.columns, result.rows[0], strict=True))
        return f"{plan.description}。回傳 {result.row_count} 列，首列為 {first}。"

    def html_layout(self, result: QueryResult, plan: Plan, theme: str) -> str:
        if theme == "minimal":
            return "<main><heading/><chart/><insight/><rows/></main>"
        if theme == "executive":
            return (
                "<main><header><heading/><insight/></header>"
                "<section><chart/></section><rows/></main>"
            )
        return "<main><heading/><insight/><chart/><rows/></main>"
