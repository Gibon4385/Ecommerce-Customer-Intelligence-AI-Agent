"""Exercise the public CLI and provider boundary without external services."""

import csv
import json
import re
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import pytest

from analyst_agent.cli.main import main
from analyst_agent.context import YamlBusinessContextLoader
from analyst_agent.core.orchestrator import AgentOrchestrator, AgentResponse, ContextRetriever
from analyst_agent.db import DuckDBAdapter
from analyst_agent.exceptions import SQLValidationError
from analyst_agent.llm.fixture import FixtureLLMProvider
from analyst_agent.metadata import DbtMetadataLoader
from analyst_agent.sql import AstSQLValidator


def test_ecommerce_cli(tmp_path: Path) -> None:
    data = Path("data/3_marts")
    fixture = FixtureLLMProvider()
    for question in fixture.scenarios:
        directory = tmp_path / question
        report = directory / "report.html"
        assert (
            main(
                [
                    "ask",
                    question,
                    "--output",
                    str(report),
                    "--template",
                    "executive",
                    "--orientation",
                    "h",
                    "--log-dir",
                    str(directory),
                    "--show-sql",
                    "--show-plan",
                ]
            )
            == 0
        )
        log = json.loads(next(directory.glob("*.json")).read_text())
        assert log["question"] == question and log["error"] is None and log["plan"]
        if question == "每日訂單營收":
            assert log["sql"] is None and log["row_count"] is None and not report.exists()
            assert "每日訂單明細" in log["summary"]
            continue
        match = re.search(r'id="data">(.*?)</script>', report.read_text(), re.S)
        assert match and log["html"] == str(report)
        payload = json.loads(match[1])
        rows = payload["rows"]
        assert len(rows) == log["row_count"] and payload["orientation"] == "h"
        if question == "各客群有多少人":
            with (data / "mart_c360_table.csv").open() as stream:
                expected = Counter(row["segment"] for row in csv.DictReader(stream))
            assert dict(rows) == expected and sum(expected.values()) == 6117
        elif question == "客戶情緒風險率":
            assert rows[0] == pytest.approx([6117, 475 / 6117])
        elif question == "商品痛點排行":
            with (data / "mart_product_health_report.csv").open() as stream:
                expected = Counter(
                    row["top_pain_points"]
                    for row in csv.DictReader(stream)
                    if row["top_pain_points"] not in ("", "N/A")
                )
            assert rows == [list(r) for r in sorted(expected.items(), key=lambda r: (-r[1], r[0]))]
        else:
            assert rows[0] == ["2024-01-01", 0.02857142857142857, 538.898]
            assert payload["kind"] == "line"


def test_multirow_ask_requires_explicit_report_path(tmp_path: Path) -> None:
    with patch("analyst_agent.core.orchestrator.render") as render:
        assert main(["ask", "各客群有多少人", "--log-dir", str(tmp_path)]) == 0
        render.assert_not_called()
    record = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert record["row_count"] == 5 and record["summary"] and record["html"] is None


@pytest.mark.parametrize("correct", [True, False])
def test_saas_retry_once(tmp_path: Path, correct: bool) -> None:
    schema = tmp_path / "schema.yml"
    schema.write_text("version: 2\nmodels:\n- name: subscriptions\n  columns:\n  - name: mrr\n")
    (tmp_path / "subscriptions.csv").write_text("mrr\n100\n250\n")
    fixture = tmp_path / "fixture.json"
    fixture.write_text(
        json.dumps(
            {
                "MRR": {
                    "keywords": ["subscriptions"],
                    "description": "MRR 合計",
                    "sql": "SELECT missing FROM subscriptions",
                    "correction": "SELECT SUM(mrr) FROM subscriptions" if correct else "",
                }
            }
        )
    )
    provider = FixtureLLMProvider(fixture)
    meta = DbtMetadataLoader().load(schema, tmp_path)
    retriever = ContextRetriever(meta, YamlBusinessContextLoader().load(None, meta))
    validator = AstSQLValidator(meta)
    with (
        DuckDBAdapter(validator=validator) as db,
        patch.object(provider, "sql", wraps=provider.sql) as generate,
        patch.object(db, "execute_query", wraps=db.execute_query) as execute,
    ):
        db.register_models(meta.list_models())
        agent = AgentOrchestrator(provider, retriever, validator, db)
        if correct:
            response = agent.run("MRR", AgentResponse())
            assert response.result and response.result.rows == ((350,),)
            execute.assert_called_once_with(response.sql)
        else:
            with pytest.raises(SQLValidationError):
                agent.run("MRR", AgentResponse())
            execute.assert_not_called()
        assert generate.call_count == 2 and generate.call_args.args[-1]


def test_inspection_and_failure_logging(tmp_path: Path) -> None:
    for command in ("inspect-metadata", "validate-context"):
        assert main([command, "--log-dir", str(tmp_path)]) == 0
    assert main(["ask", "未知問題", "--log-dir", str(tmp_path)]) == 1
    records = [json.loads(p.read_text()) for p in tmp_path.glob("*.json")]
    assert len(records) == 3
    assert any(r["error"] and r["question"] == "未知問題" and r["sql"] is None for r in records)


def test_render_themes_preserve_rows(tmp_path: Path) -> None:
    from analyst_agent.db.base import QueryResult
    from analyst_agent.llm.base import Plan
    from analyst_agent.viz.renderer import THEMES, render

    marker = "</script><em>sample</em>"
    result = QueryResult(("label", "count"), ("VARCHAR", "INTEGER"), ((marker, 2),), 1, False, 1)
    provider = FixtureLLMProvider()
    reports = set()
    for theme in THEMES:
        output = tmp_path / f"{theme}.html"
        layout = provider.html_layout(result, Plan("count"), theme)
        render(marker, marker, result, output, theme, "bar", "h", layout)
        html = output.read_text()
        assert marker not in html
        match = re.search(r'id="data">(.*?)</script>', html, re.S)
        assert match and json.loads(match[1])["rows"] == [[marker, 2]]
        reports.add(html)
    assert len(reports) == 3
    with pytest.raises(ValueError, match="HTML"):
        render("", "", result, tmp_path / "bad.html", "minimal", "bar", "v", layout + "123")
