"""README 표의 숫자가 커밋된 답 기록(results/)과 정답 표(eval/gold_*.json)만으로 다시 나오는지. API·가공 데이터 불필요."""

import importlib
from pathlib import Path

import pytest


def _score(version: str, system: str, monkeypatch) -> dict:
    if version == "v1":
        monkeypatch.setenv("BG_CHANGES", "changes.jsonl")
    else:
        monkeypatch.delenv("BG_CHANGES", raising=False)
    from balancegraph import qa, time_qa, timeline

    for m in (timeline, time_qa, qa):  # 판(v1/v2)에 따라 평가 파일 경로가 바뀐다
        importlib.reload(m)
    return qa.score(Path(f"results/qa/{version}/{system}.jsonl"), offline=True)


@pytest.mark.parametrize(("version", "system", "acc"), [
    ("v2", "vector", 0.08), ("v2", "graph2", 0.898), ("v2", "graph3", 0.952),
    ("v1", "vector", 0.09), ("v1", "graph", 0.72), ("v1", "graph2", 0.825),
])
def test_readme_numbers(version, system, acc, monkeypatch):
    assert _score(version, system, monkeypatch)["all"]["acc"] == acc


def test_history_vs_master(monkeypatch):
    assert _score("v2", "graph3", monkeypatch)["history_vs_master"]["acc"] == 0.6
