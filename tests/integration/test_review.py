import io
import json
from pathlib import Path

import pytest

from analyst_agent.cli.main import main


@pytest.mark.parametrize("challenge", [False, True])
def test_bounded_review(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    challenge: bool,
) -> None:
    cmd = ["review", "--log-dir", str(tmp_path)]
    assert main([*cmd, "start", "潛在客戶有成長嗎？"]) == 0
    rid = json.loads(capsys.readouterr().out)["id"]

    def submit(stage: str, **payload: object) -> int:
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
        return main([*cmd, stage, rid])

    verdict = {"verdict": "證據不足", "reason": "缺少歷史分群"}
    assert submit("verdict", **verdict) == 1
    assert submit("criteria", evidence_needed="需要各期分群紀錄") == 0
    if challenge:
        assert submit("challenge", findings=[{"claim": "正在衰退"}]) == 1
        assert (
            submit(
                "challenge",
                findings=[
                    dict(claim="正在衰退", evidence_gap="只有註冊月", check="確認有無分群變動時間")
                ],
            )
            == 0
        )
        assert submit("revise", answer="只能描述註冊月分布", evidence="目前分群快照") == 0
        assert submit("revise", answer="重試", evidence="重試") == 1
        assert submit("challenge", findings=[]) == 1
    assert submit("verdict", **verdict) == 0
    assert submit("verdict", **verdict) == 1
    capsys.readouterr()
    assert submit("status") == 0
    assert json.loads(capsys.readouterr().out)["phase"] == "closed"


@pytest.mark.parametrize(
    "options,expected",
    [([], None), (["--focus", "  "], None), (["--focus", " 檢查分母 "], "檢查分母")],
)
def test_review_focus(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], options: list[str], expected: str | None
) -> None:
    cmd = ["review", "--log-dir", str(tmp_path)]
    assert main([*cmd, "start", "留存率有提高嗎？", *options]) == 0
    rid = json.loads(capsys.readouterr().out)["id"]
    assert main([*cmd, "status", rid]) == 0
    state = json.loads(capsys.readouterr().out)
    assert state.get("focus") == expected
    assert state["question"] == "留存率有提高嗎？"


def test_analysis_and_review_focus_are_independent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cmd = ["review", "--log-dir", str(tmp_path), "start", "比較同期群"]
    for options in ([], ["--focus", "核對分母"]):
        assert main([*cmd, "--analysis-focus", " 逐月比較 ", *options]) == 0
        state = json.loads(capsys.readouterr().out)
        assert state["analysis_focus"] == "逐月比較"
        assert state.get("focus") == ("核對分母" if options else None)


def test_analysis_focus_logged_without_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    question = "比較同期群"
    decision = dict(
        question=question,
        action="clarify",
        analysis_focus=" 跨月加權 ",
        description="請指定加權分母",
    )
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(decision)))
    assert main(["ask", question, "--agent-stdin", "--log-dir", str(tmp_path)]) == 0
    record = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert record["analysis_focus"] == "跨月加權"
    assert record["action"] == "clarify"
