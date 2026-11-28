"""3장: 시간 질문과 그래프(Cypher) 답. LLM을 쓰지 않는다. 4장에서 "벡터만"과 비교할 질문의 한 갈래가 된다.

질문 꼴(정답은 정답 변경과 release.py 판정에서 만든다. 평가 파일에는 PR 번호·엔티티 id·경로·시각만 둔다)
- before_pr:  "PR #N 직전에 {이름}의 {속성}은 얼마였나?"         정답: 그 변경의 old
- as_of:      "{날짜} 기준 {이름}의 {속성}은 얼마였나?"            정답: 그 시각에 유효하던 값(2번 이상 바뀐 사슬)
(before_pr·as_of는 값이 수·문자열인 사슬만. 목록 값은 자동 채점이 어려워 4장에서 뺐다)
- history:    "{이름}의 {속성}은 기간 중 몇 번, 어느 PR에서 바뀌었나?" 정답: 사슬의 PR 목록
- in_release: "PR #N의 변경은 0.I 릴리스에 들어갔나?"              정답: release.py 판정
그래프 답이 정답과 같은지는 적재가 맞는지 보는 자기 확인이다(그래프는 같은 자료로 만들었으므로 성능 주장이 아니다).
"""

from __future__ import annotations

import json
import random
from collections import defaultdict
from pathlib import Path

from . import prepare, timeline
from .graph import _j, driver

# v2(목록 원소 내용 키 경로, 질문 글 수리, 새 seed)는 따로 둔다. v1 숫자는 BG_CHANGES=changes.jsonl로 다시 낸다
EVAL = Path({"v1": "eval/time_questions.json"}.get(timeline.QSET, f"eval/time_questions_{timeline.QSET}.json"))
SEEDS = {"v1": 20261127, "v2": 20261201, "v3": 20261203, "v4": 20261205, "v5": 20261207}
PRIOR = {"v3": ["v2"], "v4": ["v2", "v3"], "v5": ["v2", "v3", "v4"]}  # 새 판은 앞 판에서 쓴 문항을 다시 뽑지 않는다


def _seen_before() -> set[tuple]:
    """v3 이후: 앞 판 문항에 쓴 (꼴, 엔티티, 경로, PR)은 다시 뽑지 않는다."""
    old = [q for v in PRIOR.get(timeline.QSET, [])
           for q in json.loads(Path(f"eval/time_questions_{v}.json").read_text())["questions"]]
    return {(q["qtype"], q.get("entity"), q.get("path"), q.get("pr")) for q in old}


def make(seed: int | None = None, n_each: int = 40) -> list[dict]:
    seed = seed or SEEDS[timeline.QSET]
    rng = random.Random(seed)
    seen = _seen_before()
    test = set(json.loads(Path("eval/split.json").read_text())["test"])
    ch = {k: v for k, v in timeline.chains().items() if k[1] != ""}
    qs: list[dict] = []
    scalar = lambda x: isinstance(x, (str, int, float)) and not isinstance(x, bool)  # 자동 채점할 수 있는 값만
    single = [(k, v) for k, v in sorted(ch.items()) if v[0]["pr"] in test and v[0]["op"] == "modified"
              and scalar(v[0]["old"]) and ("before_pr", k[0], k[1], v[0]["pr"]) not in seen]
    for (uid, path), cs in rng.sample(single, n_each):
        qs.append({"qtype": "before_pr", "entity": uid, "path": path, "pr": cs[0]["pr"]})
    multi = [(k, v) for k, v in sorted(ch.items()) if len(v) >= 2]
    multi_scalar = [(k, v) for k, v in multi if all(scalar(c["old"]) and scalar(c["new"]) for c in v)]
    asof = [(k, v) for k, v in multi_scalar if ("as_of", k[0], k[1], None) not in seen]
    for (uid, path), cs in rng.sample(asof, min(n_each, len(asof))):
        a, b = cs[0]["merged_at"], cs[1]["merged_at"]
        when = rng.choice(["before", "between", "after"])
        # 질문에는 날짜만 보이므로 그날 변경이 없는 날의 정오로 잡는다(v1은 머지 시각 그대로라 그날 값이 모호했다)
        from datetime import datetime, timedelta
        day = lambda x: datetime.fromisoformat(x.replace("Z", "+00:00")).date()
        da, db, dz = day(a), day(b), day(cs[-1]["merged_at"])
        if when == "between" and (db - da).days < 2:
            when = "after"
        pick = {"before": da - timedelta(days=1), "between": da + (db - da) // 2, "after": dz + timedelta(days=1)}[when]
        t = f"{pick.isoformat()}T12:00:00Z"
        qs.append({"qtype": "as_of", "entity": uid, "path": path, "when": t, "where": when})
    # v2: history도 끝 값(수·문자열) 경로만. 'armor' 같은 목록 통째 경로는 하위 경로 변경까지 세야 하는지 모호했다
    hist = [(k, v) for k, v in (multi_scalar if timeline.V2 else multi) if ("history", k[0], k[1], None) not in seen]
    for (uid, path), _cs in rng.sample(hist, min(n_each // 2, len(hist))):
        qs.append({"qtype": "history", "entity": uid, "path": path})
    rel = {r["pr"]: r for r in prepare.read("releases.jsonl")}
    prs = sorted(p for p in rel if p in test and ("in_release", None, None, p) not in seen)
    for p in rng.sample(prs, n_each):
        qs.append({"qtype": "in_release", "pr": p})
    for k, q in enumerate(qs):
        q["qid"] = f"t{k:03d}"
    EVAL.write_text(json.dumps({"seed": seed, "note": "id·경로·PR·시각만. 질문 글은 time_qa.text(), 정답은 time_qa.gold().",
                                "questions": qs}, ensure_ascii=False, indent=0))
    return qs


def gold(q: dict, ch: dict | None = None, rel: dict | None = None):
    ch = ch or timeline.chains()
    if q["qtype"] == "in_release":
        rel = rel or {r["pr"]: r["release"] for r in prepare.read("releases.jsonl")}
        return rel[q["pr"]].startswith("0.I")
    cs = ch[(q["entity"], q["path"])]
    if q["qtype"] == "before_pr":
        return next(c["old"] for c in cs if c["pr"] == q["pr"])
    if q["qtype"] == "as_of":
        return timeline.as_of(q["entity"], q["path"], q["when"], ch)
    return [c["pr"] for c in cs]


def attr_phrase(path: str) -> str:
    """v2(4장 보강): 중첩 경로도 무엇을 묻는지 드러나게. 'armor[0].encumbrance' -> 'encumbrance (in armor #1)'.
    v1은 첫 속성 이름만 써서('armor') 정답이 그 안의 값 하나인데 질문이 모호했다."""
    parts = []
    for key, idx, kv in timeline.tokens(path):
        if kv and parts:  # v2: 내용 키 원소 'entries[item=cutlass]' -> 'entries [item=cutlass]'
            parts[-1] += f" [{kv}]"
        elif key:
            parts.append(key.replace("_", " "))
        elif parts:
            parts[-1] += f" #{int(idx) + 1}"
    if len(parts) <= 1:
        return parts[0] if parts else path
    return f"{parts[-1]} (in {' > '.join(parts[:-1])})"


def text(q: dict, names: dict[str, str]) -> str:
    if q["qtype"] == "in_release":
        return f"Did the changes from PR #{q['pr']} ship in the 0.I release?"
    name = names.get(q["entity"], q["entity"].split(":", 1)[1])
    attr = attr_phrase(q["path"])
    if q["qtype"] == "before_pr":
        return f"What was the {attr} of {name} just before PR #{q['pr']}?"
    if q["qtype"] == "as_of":
        return f"What was the {attr} of {name} on {q['when'][:10]}?"
    return f"How many times, and in which PRs, was the {attr} of {name} changed?"


CYPHER = {
    "before_pr": """MATCH (cs:ChangeSet {pr:$pr})-[:HAS_CHANGE]->(c:Change {path:$path, inherited:false})-[:ON]->(:Entity {uid:$uid})
                    RETURN c.old AS v LIMIT 1""",
    "as_of": """MATCH (c:Change {path:$path, inherited:false, cosmetic:false})-[:ON]->(:Entity {uid:$uid})
                WITH c ORDER BY c.valid_from
                WITH collect(c) AS cs
                WITH cs, [x IN cs WHERE x.valid_from <= datetime($when)] AS done
                RETURN CASE WHEN size(done) = 0 THEN cs[0].old ELSE done[-1].new END AS v""",
    "history": """MATCH (cs:ChangeSet)-[:HAS_CHANGE]->(c:Change {path:$path, inherited:false, cosmetic:false})-[:ON]->(:Entity {uid:$uid})
                  WITH cs ORDER BY c.valid_from RETURN collect(cs.pr) AS v""",
    "in_release": """MATCH (cs:ChangeSet {pr:$pr}) RETURN EXISTS { (cs)-[:RELEASED_IN]->(:Version {tag:'0.I'}) } AS v""",
}


def graph_answers(qs: list[dict]) -> list:
    out = []
    with driver() as d, d.session() as s:
        for q in qs:
            r = s.run(CYPHER[q["qtype"]], pr=q.get("pr"), path=q.get("path"), uid=q.get("entity"),
                      when=q.get("when")).single()
            out.append(r["v"] if r else None)
    return out


def check() -> dict:
    qs = json.loads(EVAL.read_text())["questions"]
    ch = timeline.chains()
    rel = {r["pr"]: r["release"] for r in prepare.read("releases.jsonl")}
    got = graph_answers(qs)
    by = defaultdict(lambda: [0, 0])
    bad = []
    for q, g in zip(qs, got, strict=False):
        want = gold(q, ch, rel)
        want = want if q["qtype"] in ("history", "in_release") else _j(timeline._norm(want))
        ok = g == want
        by[q["qtype"]][0] += ok
        by[q["qtype"]][1] += 1
        if not ok and len(bad) < 10:
            bad.append({"qid": q["qid"], "want": want, "got": g})
    res = {"questions": len(qs), "graph_matches_gold": {k: f"{a}/{b}" for k, (a, b) in by.items()}, "mismatches": bad}
    Path("reports/time_qa_graph_check.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
    return res
