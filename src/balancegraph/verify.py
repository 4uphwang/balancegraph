"""4장: 답과 근거를 코드로 대조해, 맞지 않으면 답하지 않는다(API 없음, 로컬 Neo4j만).

답 기록(runs/qa/…)에 남은 Cypher를 읽기 전용으로 다시 실행해 근거 행을 얻고, 세 가지를 본다.
- ambiguous: 값·이력 질문은 묻는 경로(아래)를 가진 엔티티가 두 종류 이상이다. 그 밖의 질문은 한 이름이 서로 다른 종류의
  엔티티 여럿으로 이어졌는데, 질문이 종류를 밝히지 않았고 쿼리도 한 종류의 uid나 종류 조건으로 좁히지 않았다.
- value_unsupported: 값을 답했는데, 그 값이 쿼리 결과 행에도, 질문이 묻는 경로의 값 이력에도 없다.
  "질문이 묻는 경로"는 이어진 엔티티의 변경 경로 가운데, 질문 문장과 같은 꼴로 바꿨을 때
  (time_qa.attr_phrase, 예: enchantments[0].modified_bodyparts[6].gain → "gain (in enchantments #1 > modified bodyparts #7)")
  질문에 그대로 들어 있는 경로다. 정답을 보지 않고 질문 글만 본다.
- pr_unsupported: 바뀐 횟수·PR 질문에서, 답한 PR이 쿼리 결과 행에도, 그 경로의 변경 PR에도 없다.
- no_value: 값을 묻는 질문인데 값 칸이 비었다(unknown 표시도 없이 글로만 답했다).
- type_mismatch: 질문이 "the recipe X"처럼 종류를 밝혔는데, 쿼리가 X의 다른 종류 uid를 썼다.
- depth_violation: 질문이 묶음 깊이를 정했는데("nested one level inside those groups (not deeper)"), 쿼리의 CONTAINS 가변 길이
  위 한계가 그보다 크거나 없다. 드롭 그룹에서 아이템까지 직접이면 1단계, 한 단계 안쪽 묶음이면 2단계까지다.
- index_missing: 값·이력 질문에 "#N" 번호가 있는데(PR 번호 말고) 쿼리에 [N-1]이 없다. 원소가 하나뿐이면 맞을 수도 있지만,
  번호를 무시한 쿼리라 근거가 약하다고 본다.
날짜 기준 값이나 PR 목록이 완전한지는 보지 않는다. 그것을 보려면 코드가 답을 직접 다시 계산해야 하고, 정답 표도 같은 계산이라 시험이 무의미해진다.
결과는 results/qa/<판>/verify/<실행>.jsonl에 문항마다 표시만 남겨, 채점은 오프라인으로 다시 낼 수 있다.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import qa, time_qa, timeline
from .graph import driver
from .score import value_eq

VALUE_Q = ("before_pr", "as_of")


def _leaves(x, out: list) -> list:
    """행 안의 모든 스칼라 값. JSON 문자열로 들어간 목록·객체도 풀어서 본다."""
    if isinstance(x, dict):
        for v in x.values():
            _leaves(v, out)
    elif isinstance(x, list):
        for v in x:
            _leaves(v, out)
    elif isinstance(x, str) and x[:1] in "[{":
        try:
            _leaves(json.loads(x), out)
        except ValueError:
            out.append(x)
    elif x is not None:
        out.append(x if isinstance(x, (str, int, float, bool)) else str(x))  # 날짜 등은 글자로
    return out


def _rows(session, cy: str) -> list[dict] | None:
    if not cy or qa._WRITE.search(cy):
        return None
    try:
        return [dict(r) for r in session.run(cy, timeout=20)]
    except Exception:
        return None


HIST = """MATCH (cs:ChangeSet)-[:HAS_CHANGE]->(c:Change {cosmetic:false, inherited:false})-[:ON]->(e:Entity)
WHERE e.uid IN $uids RETURN e.uid AS uid, c.path AS path, c.old AS old, c.new AS new, cs.pr AS pr"""


def _history(session, rec: dict) -> tuple[list, set[int], set[str]]:
    """질문이 묻는 경로(질문 글에 그 경로의 문구가 들어 있음)의 값, PR, 그 경로를 가진 엔티티 종류."""
    uids = [u for _, us in rec.get("resolved") or [] for u in us]
    if not uids:
        return [], set(), set()
    ql = rec["question"].lower()
    vals: list = []
    prs: set[int] = set()
    kinds: set[str] = set()
    for r in session.run(HIST, uids=uids):
        if f"the {time_qa.attr_phrase(r['path']).lower()} of" in ql:
            _leaves([r["old"], r["new"]], vals)
            prs.add(r["pr"])
            kinds.add(r["uid"].split(":", 1)[0])
    return vals, prs, kinds


def _typed(question: str, phrase: str) -> bool:
    return bool(re.search(r"\b(recipe|item|monster|mutation|profession|furniture|vehicle part)\s+"
                          + re.escape(phrase.lower()) + r"\b", question.lower()))


def flags(rec: dict, q: dict, rows: list[dict] | None, hist: tuple[list, set[int], set[str]] = ([], set(), set())) -> list[str]:
    out = []
    a = rec.get("answer") or {}
    cy = rec.get("cypher") or ""
    res = rec.get("resolved") or []
    pinned = {u.split(":", 1)[0] for _, us in res for u in us if f"'{u}'" in cy or f'"{u}"' in cy}
    typed_query = bool(re.search(r"\.type\s*=|\btype\s*:", cy))
    t = q["qtype"]
    if t in VALUE_Q or t == "history":  # 값·이력 질문: 묻는 경로를 가진 엔티티가 두 종류 이상일 때만 모호하다
        if len(hist[2]) > 1:
            out.append("ambiguous")
    elif len(pinned) != 1 and not typed_query:  # 쿼리가 한 종류의 uid로도, 종류 조건으로도 엔티티를 좁히지 않았다
        for ph, uids in res:
            if len({u.split(":", 1)[0] for u in uids}) > 1 and not _typed(rec["question"], ph):
                out.append("ambiguous")
                break
    ql = rec["question"].lower()
    for ph, uids in res:
        m = re.search(r"\bthe (recipe|item|monster) " + re.escape(ph.lower()) + r"\b", ql)
        if m:
            want = {"recipe": "recipe", "item": "ITEM", "monster": "MONSTER"}[m.group(1)]
            used = {u.split(":", 1)[0] for u in uids if f"'{u}'" in cy or f'"{u}"' in cy}
            if used - {want}:  # 질문이 밝힌 종류가 아닌 uid를 썼다
                out.append("type_mismatch")
                break
    depth = 2 if "nested one level inside those groups" in ql else 3 if "up to two nesting levels" in ql else None
    if depth is not None:
        for lo, dots, hi in re.findall(r"CONTAINS\s*\*\s*(\d*)\s*(\.\.)?\s*(\d*)", cy, re.I):
            top = hi if dots else lo  # 위 한계. 비었으면 끝없음
            if top == "" or int(top) > depth:
                out.append("depth_violation")
                break
    nums = [int(n) for n in re.findall(r"(?<!PR )#(\d+)", rec["question"])]
    if (t in VALUE_Q or t == "history") and any(f"[{n - 1}]" not in cy for n in nums):  # 값을 고르는 질문만
        out.append("index_missing")
    leaves = _leaves(rows or [], []) + hist[0]
    if t in VALUE_Q and not a.get("value") and not a.get("unknown"):
        out.append("no_value")
    if t in VALUE_Q and a.get("value"):
        v = str(a["value"])
        m = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*[A-Za-z][A-Za-z ]*", v)  # "5 turns per charge"처럼 단위를 붙인 수
        forms = [v] + ([m.group(1)] if m else [])
        if not any(value_eq(f, lf, path=q.get("path", "")) or f.strip().lower() == str(lf).strip().lower()
                   for f in forms for lf in leaves):
            out.append("value_unsupported")
    if t == "history" and a.get("prs"):
        nums = {int(lf) for lf in leaves if isinstance(lf, int) or (isinstance(lf, str) and lf.isdigit())}
        if not set(a["prs"]) <= nums | hist[1]:
            out.append("pr_unsupported")
    return out


def run(run_dir: Path, name: str) -> Path:
    qs = {q["qid"]: q for q in qa.all_questions()}
    dst = Path(f"results/qa/{timeline.QSET}/verify/{name}.jsonl")
    dst.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    with driver() as d, d.session(default_access_mode="READ") as s:
        for rec in qa._records(run_dir):
            rows = _rows(s, rec.get("cypher") or "")
            lines.append(json.dumps({"qid": rec["qid"], "flags": flags(rec, qs[rec["qid"]], rows, _history(s, rec))}))
    dst.write_text("\n".join(lines) + "\n")
    return dst


def load(results_file: Path) -> dict[str, list[str]] | None:
    f = results_file.parent / "verify" / results_file.name
    if not f.exists():
        return None
    return {r["qid"]: r["flags"] for r in map(json.loads, f.read_text().splitlines()) if r}
