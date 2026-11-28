"""README 표의 숫자가 커밋된 답 기록(results/)과 정답 표(eval/gold_*.json)만으로 다시 나오는지. API·가공 데이터 불필요."""

import importlib
import json
from pathlib import Path

import pytest


def _score(version: str, system: str, monkeypatch) -> dict:
    if version == "v1":
        monkeypatch.setenv("BG_CHANGES", "changes.jsonl")
    else:
        monkeypatch.delenv("BG_CHANGES", raising=False)
    if version in ("v3", "v4", "v5"):
        monkeypatch.setenv("BG_QSET", version)
    else:
        monkeypatch.delenv("BG_QSET", raising=False)
    from balancegraph import qa, time_qa, timeline

    for m in (timeline, time_qa, qa):  # 판(v1/v2)에 따라 평가 파일 경로가 바뀐다
        importlib.reload(m)
    return qa.score(Path(f"results/qa/{version}/{system}.jsonl"), offline=True)


@pytest.mark.parametrize(("version", "system", "acc"), [
    ("v2", "vector", 0.08), ("v2", "graph2", 0.898), ("v2", "graph3", 0.952),
    ("v1", "vector", 0.09), ("v1", "graph", 0.72), ("v1", "graph2", 0.825),
    ("v3", "graph3", 0.952), ("v3", "graph4", 0.973),
    ("v3", "graph3-r2", 0.959), ("v3", "graph4-r2", 0.973), ("v3", "graph4-r3", 0.959),
    ("v3", "graph5", 0.973), ("v3", "graph5-r2", 0.98), ("v3", "graph5-r3", 0.959),
    ("v4", "graph4", 0.94), ("v4", "graph4fix", 0.985), ("v5", "graph4", 0.976),
])
def test_readme_numbers(version, system, acc, monkeypatch):
    assert _score(version, system, monkeypatch)["all"]["acc"] == acc


def test_history_vs_master(monkeypatch):
    assert _score("v2", "graph3", monkeypatch)["history_vs_master"]["acc"] == 0.6


@pytest.mark.parametrize(("version", "acc"), [("v2", 0.8), ("v3", 0.714)])
def test_history_vs_master_graph4m(version, acc, monkeypatch):
    """graph4m: master 전체 이력으로 묻고 바깥 변경도 읽으면 실제 이력 기준 정답이 오른다."""
    assert _score(version, "graph4m", monkeypatch)["history_vs_master"]["acc"] == acc


@pytest.mark.parametrize("method,hit1", [
    ("bge", [0.575, 0.545, 0.397]),
    ("qwen+bm25|rerank50", [0.691, 0.619, 0.524]),
    ("bge|graphauto5|card5", [0.937, 0.884, 0.796]),
])
def test_search_report(method, hit1):
    """README 검색 표의 test hit@1이 커밋된 reports/search_test.json과 같은지."""
    res = json.loads(Path("reports/search_test.json").read_text())["results"]
    assert [res[s][method]["hit@1"] for s in ("template", "natural_en", "natural_ko")] == hit1


def test_selective_v3(monkeypatch):
    """모르면 답하지 않기: graph4 첫 실행에서 unknown 표시 + 빈 쿼리 결과를 빼면 답한 비율 0.939, 그 가운데 정답 0.986."""
    sel = _score("v3", "graph4", monkeypatch)["selective"]["unknown_or_empty"]
    assert (sel["coverage"], sel["acc_answered"]) == (0.939, 0.986)


@pytest.mark.parametrize(("version", "system", "cov", "acc"), [
    ("v3", "graph4", 0.966, 0.993), ("v3", "graph4-r2", 0.959, 0.986), ("v3", "graph4-r3", 0.98, 0.972),
    ("v2", "graph3", 0.829, 0.987), ("v4", "graph4", 0.947, 0.944), ("v4", "graph4fix", 0.947, 0.992),
    ("v5", "graph4", 0.96, 0.983),
])
def test_verified_selective(version, system, cov, acc, monkeypatch):
    """답·근거 대조(verify.py)로 표시된 문항을 답하지 않을 때의 답한 비율과 답한 것 중 정답."""
    sel = _score(version, system, monkeypatch)["selective"]["verified"]
    assert (sel["coverage"], sel["acc_answered"]) == (cov, acc)


def test_self_consistency_v5(monkeypatch):
    """v5: 1회 답을 따로 답한 2회와 비교해 다르면 답하지 않으면 답한 비율 0.976, 그 가운데 정답 1.0."""
    monkeypatch.setenv("BG_QSET", "v5")
    from balancegraph import qa, time_qa, timeline

    for m in (timeline, time_qa, qa):
        importlib.reload(m)
    sel = qa.score(Path("results/qa/v5/graph4.jsonl"), offline=True,
                   partner=Path("results/qa/v5/graph4-r2.jsonl"))["selective"]["consistent"]
    assert (sel["coverage"], sel["acc_answered"]) == (0.976, 1.0)
