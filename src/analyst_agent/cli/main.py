"""Offline command line entry point."""

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from time import perf_counter

from analyst_agent.context import YamlBusinessContextLoader
from analyst_agent.core.orchestrator import AgentOrchestrator, AgentResponse, ContextRetriever
from analyst_agent.db import DuckDBAdapter
from analyst_agent.exceptions import AnalystAgentError
from analyst_agent.llm.fixture import FixtureLLMProvider
from analyst_agent.metadata import DbtMetadataLoader
from analyst_agent.sql import AstSQLValidator
from analyst_agent.viz.renderer import CHARTS, THEMES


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
    ask = commands.add_parser("ask", parents=[common])
    ask.add_argument("question")
    ask.add_argument("--template", choices=THEMES, default="default")
    ask.add_argument("--orientation", choices=("h", "v"), default="v")
    ask.add_argument("--chart-type", choices=CHARTS)
    ask.add_argument(
        "--output", type=Path, metavar="REPORT.html", help="將分析結果輸出為 HTML 報表"
    )
    ask.add_argument("--show-plan", action="store_true")
    ask.add_argument("--show-sql", action="store_true")
    args = parser.parse_args(argv)
    started_at = datetime.now().astimezone()
    start = perf_counter()
    response = AgentResponse()
    error = None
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
            else:
                provider = FixtureLLMProvider()
                validator = AstSQLValidator(metadata)
                with DuckDBAdapter(validator=validator) as db:
                    db.register_models([m for m in metadata.list_models() if m.source_path])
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
                print(response.summary)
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
