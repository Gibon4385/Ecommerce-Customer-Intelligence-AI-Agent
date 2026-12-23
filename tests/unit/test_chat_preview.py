import json

from analyst_agent.cli.main import _chat_preview
from analyst_agent.core.orchestrator import AgentResponse
from analyst_agent.db.base import QueryResult


def test_preview_limits_rows_and_utf8_bytes():
    for value, expected in [("ok", 20), ("字" * 3000, 1), ("字" * 6000, 0)]:
        rows = ((value,),) * 25
        result = QueryResult(("label",), ("VARCHAR",), rows, len(rows), False, 0)
        output = _chat_preview(AgentResponse(result=result, summary=value)) + "\n"
        assert len(output.encode("utf-8")) <= 16384
        preview = json.loads(output)
        assert preview["truncated"]
        assert preview["rows"] == [[value]] * expected
