import io
import json
from pathlib import Path

import pytest

from analyst_agent.cli.main import main


@pytest.mark.parametrize(
    ("action", "sql", "expected_status", "expected_rows"),
    [
        ("query", "SELECT COUNT(*) AS n FROM mart_product_health_report", 0, 1),
        ("clarify", "", 0, None),
        ("unavailable", "", 0, None),
        ("clarify", "SELECT 1", 1, None),
        ("query", "SELECT missing_column FROM mart_product_health_report", 1, None),
    ],
)
def test_external_session(
    action: str,
    sql: str,
    expected_status: int,
    expected_rows: int | None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    question = "商品健康報表有幾筆記錄"
    decision = dict(
        question=question,
        action=action,
        models=["mart_product_health_report"],
        description="測試決策",
        sql=sql,
    )
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(decision)))
    assert main(["ask", question, "--agent-stdin", "--log-dir", str(tmp_path)]) == expected_status
    record = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert record["row_count"] == expected_rows and record["html"] is None
    if expected_rows:
        data = json.loads(capsys.readouterr().out.splitlines()[-1])
        assert data["columns"] == ["n"] and data["rows"][0][0] > 0
    else:
        assert record["sql"] is None


def test_signed_lookalike_scope(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for model, expected in (("mart_lookalike_seed", 0), ("mart_lookalike_hashed_email", 1)):
        decision = dict(
            question="種子名單人數",
            action="query",
            description="計數",
            models=[model],
            sql=f"SELECT COUNT(*) AS n FROM {model}",
        )
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(decision)))
        assert (
            main(["ask", "種子名單人數", "--agent-stdin", "--log-dir", str(tmp_path)]) == expected
        )
