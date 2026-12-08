"""Persistent, bounded handoff between the analyst and an independent reviewer."""

import json
import sqlite3
import sys
from argparse import ArgumentParser, Namespace
from contextlib import closing
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class ReviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Requirement(ReviewInput):
    evidence_needed: str = Field(min_length=1)


class Finding(ReviewInput):
    claim: str = Field(min_length=1)
    evidence_gap: str = Field(min_length=1)
    check: str = Field(min_length=1)


class Objection(ReviewInput):
    findings: list[Finding] = Field(min_length=1)


class Revision(ReviewInput):
    answer: str = Field(min_length=1)
    evidence: str = Field(min_length=1)


class Verdict(ReviewInput):
    verdict: Literal["證據充分", "在列出的條件下成立", "證據不足"]
    reason: str = Field(min_length=1)


def configure(parser: ArgumentParser) -> None:
    stages = parser.add_subparsers(dest="stage", required=True)
    start = stages.add_parser("start")
    start.add_argument("question")
    start.add_argument("--analysis-focus", default="", help="選填：使用者建議的原分析方法")
    start.add_argument("--focus", default="", help="選填：使用者希望審查者特別檢驗的方向")
    for name in ("status", "criteria", "challenge", "revise", "verdict"):
        stages.add_parser(name).add_argument("review_id")


def run(args: Namespace) -> int:
    try:
        payload = sys.stdin.read() if args.stage not in {"start", "status"} else ""
        directory = Path(args.log_dir)
        directory.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(directory / "reviews.sqlite3")) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS reviews (id TEXT PRIMARY KEY, data TEXT)")
            if args.stage == "start":
                question = args.question.strip()
                if not question:
                    raise ValueError("問題不能為空")
                review_id = uuid4().hex
                state = {"id": review_id, "question": question, "phase": "blind"}
                if analysis_focus := args.analysis_focus.strip():
                    state["analysis_focus"] = analysis_focus
                if focus := args.focus.strip():
                    state["focus"] = focus
                db.execute("INSERT INTO reviews VALUES (?, ?)", (review_id, json.dumps(state)))
            else:
                row = db.execute(
                    "SELECT data FROM reviews WHERE id=?", (args.review_id,)
                ).fetchone()
                if row is None:
                    raise ValueError("找不到審查紀錄")
                state = json.loads(row[0])
                if args.stage != "status":
                    transitions: dict[str, tuple[set[str], type[ReviewInput], str]] = {
                        "criteria": ({"blind"}, Requirement, "assess"),
                        "challenge": ({"assess"}, Objection, "respond"),
                        "revise": ({"respond"}, Revision, "reassess"),
                        "verdict": ({"assess", "reassess"}, Verdict, "closed"),
                    }
                    phases, schema, next_phase = transitions[args.stage]
                    if state["phase"] not in phases:
                        raise ValueError(f"目前階段 {state['phase']} 無法執行 {args.stage}")
                    state[args.stage] = schema.model_validate_json(payload).model_dump()
                    state["phase"] = next_phase
                    db.execute(
                        "UPDATE reviews SET data=? WHERE id=?", (json.dumps(state), state["id"])
                    )
        print(json.dumps(state, ensure_ascii=False))
        return 0
    except (OSError, sqlite3.Error, ValidationError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
