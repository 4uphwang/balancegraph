"""채점 결과를 reports/에 남긴다. 원문 인용은 넣지 않고 숫자와 조건만 적는다."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from . import prepare
from .diff import load_gold
from .link import LINK_VERSION, mentioned
from .score import aggregate, load_extractions, score_pr

# 정답 판. g1: diff.build(raw에서 바로), g2: prepare 표(경로 보고 단위 해석, 봇 댓글 뺀 상한),
# g3: 아이템 종류를 ITEM으로 묶음(0.I 종류 통합), 단위만 바뀐 값은 cosmetic
GOLD_VERSION = "g3"


def gold_by_pr(inherited: bool = False) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = defaultdict(list)
    for g in load_gold():
        if g["cosmetic"] or (g["inherited_from"] and not inherited):
            continue
        out[g["pr"]].append(g)
    return out


def ceiling(prs: list[int], gold: dict[int, list[dict]]) -> dict:
    """정답 엔티티 가운데 토론 글(봇 댓글 제외)에 id나 이름이 그대로 나오는 비율. 텍스트만 보는 추출의 재현율 상한을 가늠한다."""
    rows = {r["pr"]: r for r in prepare.read("prs.jsonl")}
    comments: dict[int, list[dict]] = defaultdict(list)
    for c in prepare.read("comments.jsonl"):
        comments[c["pr"]].append(c)
    n = hit = 0
    for p in prs:
        text = prepare.discussion(rows[p], comments[p])
        ents = {g["entity"] for g in gold.get(p, [])}
        n += len(ents)
        hit += sum(mentioned(text, e) for e in ents)
    return {"gold_entities": n, "mentioned": hit, "ratio": round(hit / n, 3) if n else None}


def score_run(run_dir: Path, prs: list[int], also: list[Path] | None = None) -> dict:
    """also: 같은 PR의 다른 추출 행을 합쳐 채점한다(예: v2 + v3c). 비용·오류는 run_dir 것만 센다."""
    gold = gold_by_pr()
    ex = load_extractions(run_dir)
    extra = [load_extractions(d) for d in also or []]
    rows, per_pr, errors, cost, ptok, otok = [], [], 0, 0.0, 0, 0
    for p in prs:
        rec = ex.get(p, {})
        errors += "error" in rec or not rec
        cost += rec.get("cost", 0)
        ptok += rec.get("prompt_tokens", 0)
        otok += rec.get("output_tokens", 0)
        items = list((rec.get("extraction") or {}).get("changes", []))
        for e in extra:
            items += ((e.get(p) or {}).get("extraction") or {}).get("changes", [])
        r = score_pr(gold.get(p, []), items)
        rows.append(r)
        per_pr.append({"pr": p, **r})
    models = {r.get("model") for r in ex.values()} - {None}
    res = {
        "run": run_dir.name + "".join(f"+{d.name}" for d in also or []), "linker": LINK_VERSION, "gold": GOLD_VERSION,
        "model": sorted(models), "prs": len(prs), "errors": errors,
        "cost_usd": round(cost, 4), "prompt_tokens": ptok, "output_tokens": otok,
        "scores": aggregate(rows),
        "rationales": sum(len((ex.get(p, {}).get("extraction") or {}).get("rationales", [])) for p in prs),
        "objections": sum(len((ex.get(p, {}).get("extraction") or {}).get("objections", [])) for p in prs),
    }
    out = Path("reports")
    out.mkdir(exist_ok=True)
    (out / f"extract_{res['run']}_link{LINK_VERSION}_{GOLD_VERSION}_{len(prs)}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
    Path("runs").joinpath(f"per_pr_{res['run']}_{len(prs)}.jsonl").write_text(
        "\n".join(json.dumps(r) for r in per_pr))
    return res
