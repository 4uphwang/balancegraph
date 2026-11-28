"""README 데모: 한 문항이 질문 → 엔티티 잇기 → Cypher → Neo4j 결과 → 답 → 채점으로 흐르는 모습을 글로 보인다.

답과 Cypher는 4장 실행에서 실제로 나온 기록(runs/qa/…, 없으면 results/qa/…)을 그대로 쓴다(API 호출 없음).
Cypher는 로컬 Neo4j에서 읽기 전용으로 다시 실행해 결과 행을 보인다.
"""

from __future__ import annotations

import json
import re
import textwrap
from pathlib import Path

from . import qa, timeline
from .graph import driver

WIDTH = 96


def _record(qid: str, system: str) -> dict:
    run = Path(f"runs/qa/{timeline.QSET}/{system}-haiku-5.5/{qid}.json")
    if run.exists():
        return json.loads(run.read_text())
    for r in qa._records(Path(f"results/qa/{timeline.QSET}/{system}.jsonl")):
        if r["qid"] == qid:
            return r
    raise KeyError(qid)


def _cypher_lines(cy: str) -> list[str]:
    parts = re.split(r"\s+(?=(?:OPTIONAL MATCH|MATCH|WITH|WHERE|RETURN|ORDER BY|LIMIT)\b)", cy.strip())
    out = []
    for p in parts:
        out += textwrap.wrap(p, WIDTH - 4, subsequent_indent="    ") or [p]
    return out


def _cell(v, n: int = 28) -> str:
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
    return s if len(s) <= n else s[: n - 1] + "…"


def transcript(qid: str, system: str = "graph4") -> list[tuple[str, str]]:
    """(종류, 글) 줄 목록. 종류: prompt, head, text, code, ok, bad, dim."""
    q = {x["qid"]: x for x in qa.all_questions()}[qid]
    rec = _record(qid, system)
    question = rec.get("question") or qa.text(q, qa.names())
    lines: list[tuple[str, str]] = [("prompt", f"$ balancegraph demo {qid}"), ("dim", "")]
    lines += [("text", s) for s in textwrap.wrap(f"Q: {question}", WIDTH)]
    lines.append(("dim", ""))
    if rec.get("resolved"):
        lines.append(("head", "1) entity linking (embeddings, local)"))
        for ph, uids in rec["resolved"][:2]:
            lines.append(("text", _cell(f"   '{ph}' -> {', '.join(uids)}", WIDTH)))
    lines.append(("head", f"2) Text2Cypher ({qa.MODEL.split('/')[-1]})"))
    lines += [("code", "   " + s) for s in _cypher_lines(rec["cypher"])]
    with driver() as d, d.session(default_access_mode="READ") as s:
        rows = [dict(r) for r in s.run(rec["cypher"], timeout=20)]
    lines.append(("head", f"3) Neo4j, read-only session: {len(rows)} row(s)"))
    if rows:
        cols = [c for c in rows[0] if c != "changes"][:4]
        lines.append(("dim", "   " + " | ".join(cols)))
        for r in rows[:4]:
            lines.append(("text", "   " + " | ".join(_cell(r[c]) for c in cols)))
    a = rec.get("answer") or {}
    lines.append(("head", "4) answer"))
    if a.get("value") is not None:
        lines.append(("text", f"   value: {a['value']}   (PR #{', #'.join(map(str, a.get('prs') or []))})"))
    elif a.get("entities"):
        lines.append(("dim", "   entities, taken from the answer_uid column (not copied by the model):"))
        lines += [("text", s) for s in textwrap.wrap(", ".join(a["entities"]), WIDTH - 3, initial_indent="   ",
                                                       subsequent_indent="   ")]
    gold = json.loads(qa.GOLD.read_text())["questions"][qid] if qa.GOLD.exists() else None
    g = qa.grade(q, a, {}, {}, {}, gold=gold) if gold else None
    if g is not None:
        lines.append(("ok" if g["ok"] == 1 else "bad", f"5) graded by code against the JSON diff: {'correct' if g['ok'] == 1 else 'wrong'}"))
    return lines


def show(qid: str, system: str = "graph4") -> None:
    for _, t in transcript(qid, system):
        print(t)
