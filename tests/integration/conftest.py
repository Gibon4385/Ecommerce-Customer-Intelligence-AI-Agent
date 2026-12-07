"""Provide a synthetic restricted table for tests without private exports."""

import shutil
from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def gold_test_data(tmp_path_factory: pytest.TempPathFactory) -> Path:
    source = Path(__file__).resolve().parents[2] / "data" / "3_marts"
    target = tmp_path_factory.mktemp("gold")
    for csv in source.glob("*.csv"):
        shutil.copyfile(csv, target / csv.name)
    (target / "mart_lookalike_hashed_email.csv").write_text(
        "user_id,hashed_email,segment,recency,frequency,monetary,predicted_profit_90_days\n"
        "1,synthetic-test-value,Test,1,1,1,1\n",
        encoding="utf-8",
    )
    return target
