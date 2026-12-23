"""Offline command line entry point."""

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from time import perf_counter

from analyst_agent.cli import review
from analyst_agent.context import YamlBusinessContextLoader
from analyst_agent.core.orchestrator import AgentOrchestrator, AgentResponse, ContextRetriever
from analyst_agent.db import DuckDBAdapter
from analyst_agent.exceptions import AnalystAgentError
from analyst_agent.llm.base import LLMProvider
from analyst_agent.llm.external import AgentDecision, ExternalAgentProvider
from analyst_agent.llm.fixture import FixtureLLMProvider
from analyst_agent.metadata import DbtMetadataLoader
from analyst_agent.sql import AstSQLValidator
from analyst_agent.viz.renderer import CHARTS, THEMES


def _chat_preview(response: AgentResponse) -> str:
    result = response.result
    payload: dict[str, object] = {"html": response.html}
    if result is None:
        payload["message"] = response.summary
    else:
        payload.update(columns=result.columns, rows=result.rows[:20],
                       truncated=result.truncated or result.row_count > 20)
    while True:
        line = json.dumps(payload, default=str, ensure_ascii=False)
        if len(line.encode("utf-8")) < 16384:  # reserve the final newline
            return line
        rows = payload.get("rows")
        if not isinstance(rows, tuple) or not rows:
            return '{"truncated":true,"message":"Narrow the request."}'
        payload["rows"] = rows[:-1]
        payload["truncated"] = True


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="analyst")
    commands = parser.add_subparsers(dest="command", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--schema", type=Path, default=Path("metadata/dbt/schema.yml"))
    common.add_argument("--data-root", type=Path, default=Path("data/3_marts"))
    common.add_argument("--context-dir", type=Path, default=Path("metadata/business_context"))
    common.add_argument("--log-dir", type=Path, default=Path("logs"))
    commands.add_parser("inspect-metadata", parents=[common])
    commands.add_parser("validate-context", parents=[common])
    commands.add_parser("agent-context", parents=[common])
    review.configure(commands.add_parser("review", parents=[common]))
    ask = commands.add_parser("ask", parents=[common])
    ask.add_argument("question")
    ask.add_argument(
        "--agent-stdin", action="store_true", help="從 stdin 接收外部 Agent 的 JSON 決策"
    )
    ask.add_argument("--chat-preview", action="store_true", help="JSON preview up to 20 rows and 16 KiB")
    ask.add_argument("--template", choices=THEMES, default="default")
    ask.add_argument("--orientation", choices=("h", "v"), default="v")
    ask.add_argument("--chart-type", choices=CHARTS)
    ask.add_argument(
        "--output", type=Path, metavar="REPORT.html", help="將分析結果輸出為 HTML 報表"
    )
    ask.add_argument("--show-plan", action="store_true")
    ask.add_argument("--show-sql", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "review":
        return review.run(args)
    started_at = datetime.now().astimezone()
    start = perf_counter()
    response = AgentResponse()
    error = None
    action = None
    analysis_focus = ""
    try:
        metadata = DbtMetadataLoader().load(args.schema, args.data_root)
        if args.command == "inspect-metadata":
            print(metadata.summary_stats())
            print("\n".join(m.name for m in metadata.list_models()))
        else:
            context = YamlBusinessContextLoader().load(args.context_dir, metadata)
            metadata = context.query_metadata(metadata)
            if args.command == "validate-context":
                print(context.format_for_ai() or "商業脈絡為空，使用技術 metadata。")
            elif args.command == "agent-context":
                print(metadata.format_for_ai())
                print(context.format_for_ai() or "目前沒有已載入的商業口徑。")
            else:
                provider: LLMProvider
                if args.agent_stdin:
                    decision = AgentDecision.model_validate_json(sys.stdin.read())
                    analysis_focus = decision.analysis_focus
                    action = decision.action
                    provider = ExternalAgentProvider(decision)
                else:
                    provider = FixtureLLMProvider()
                validator = AstSQLValidator(metadata)
                with DuckDBAdapter(validator=validator) as db:
                    db.register_models(metadata.list_models())
                    agent = AgentOrchestrator(
                        provider, ContextRetriever(metadata, context), validator, db
                    )
                    agent.run(
                        args.question,
                        response,
                        template=args.template,
                        orientation=args.orientation,
                        chart_type=args.chart_type,
                        output=args.output,
                    )
                if args.chat_preview:
                    print(_chat_preview(response))
                else:
                    print(response.summary)
                    if args.agent_stdin and response.result is not None:
                        print(
                            json.dumps(
                                {"columns": response.result.columns, "rows": response.result.rows},
                                default=str,
                                ensure_ascii=False,
                            )
                        )
                    if args.show_plan and response.plan:
                        print(response.plan.description)
                    if args.show_sql and response.sql:
                        print(response.sql)
                    if response.html:
                        print(response.html)
    except (AnalystAgentError, OSError, ValueError) as exc:
        error = str(exc)
        print(error, file=sys.stderr)
    finally:
        result = response.result
        record = dict(
            started_at=started_at.isoformat(),
            command=args.command,
            action=action,
            question=getattr(args, "question", None),
            plan=asdict(response.plan) if response.plan else None,
            sql=response.sql,
            summary=response.summary,
            row_count=result.row_count if result else None,
            columns=result.columns if result else None,
            query_ms=result.execution_time_ms if result else None,
            html=str(response.html) if response.html else None,
            error=error,
            elapsed_ms=(perf_counter() - start) * 1000,
        )
        if analysis_focus:
            record["analysis_focus"] = analysis_focus
        try:
            args.log_dir.mkdir(parents=True, exist_ok=True)
            stamp = started_at.strftime("%Y-%m-%d_%H-%M-%S.%f%z")
            suffix = ""
            index = 0
            while True:
                try:
                    stream = (args.log_dir / f"{stamp}{suffix}.json").open("x", encoding="utf-8")
                    break
                except FileExistsError:
                    index += 1
                    suffix = f"-{index:03d}"
            with stream:
                json.dump(record, stream, ensure_ascii=False, indent=2)
        except OSError as exc:
            error = str(exc)
            print(f"執行紀錄寫入失敗：{exc}", file=sys.stderr)
    return int(error is not None)
