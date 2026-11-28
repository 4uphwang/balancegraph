"""4장: 질문에 답하기. "벡터만"과 "그래프+벡터"를 같은 답 모델(Haiku)로 비교한다.

질문 = 3장 시간 질문 140 + 여기서 만드는 여러 단계 질문 60(평가 파일에는 id·PR 번호만).
- material: "Which items made of {재료} were changed, and in which PRs?"        정답: 바뀐 아이템 집합
- drop:     "Which items that {몬스터} can drop (through its item groups) were changed?" 정답: 아이템 집합
- inherit:  "When PR #N changed {부모}, which items inheriting from it via copy-from were also affected?" 정답: 자식 집합
- why:      "Why was the {속성} of {이름} changed? Cite the PR."                  정답: 그 변경을 한 PR
여러 단계 질문의 정답은 그래프에서 뽑았다. 그래서 판이 그래프에 유리하게 기울어 있다(질문 꼴마다 따로 보고한다).

방식
- vector: 질문으로 PR 글 조각 10개를 찾아(bge-m3) 답 모델에 준다.
- graph: 답 모델이 스키마를 보고 Cypher를 쓴다(읽기 전용, 한 번 고쳐 쓸 기회) → 결과 + 글 조각 5개로 답한다.
답은 JSON(answer, value, yes_no, entities, prs, unknown). 채점은 코드로 한다(LLM 판정 없음).
"""

from __future__ import annotations

import itertools
import json
import random
import re
from collections import defaultdict
from pathlib import Path

from pydantic import BaseModel

from . import llm, prepare, time_qa, timeline
from .extract import strict_schema
from .graph import driver
from .score import value_eq

EVAL = Path({"v1": "eval/multihop_questions.json"}.get(timeline.QSET, f"eval/multihop_questions_{timeline.QSET}.json"))
MODEL = "openrouter:anthropic/claude-haiku-5.5"


# ---------------- 여러 단계 질문 ----------------
MAKE = {
    "material": """MATCH (m:Entity {type:'material'})<-[:MADE_OF]-(e:Entity)<-[:ON]-(c:Change {cosmetic:false, inherited:false})
                   WITH m, collect(DISTINCT e.uid) AS items WHERE 2 <= size(items) <= 8
                   RETURN m.uid AS key, items AS gold""",
    "drop": """MATCH (mon:Entity {type:'MONSTER'})-[:DROPS]->(:Entity)-[:CONTAINS*0..2]->(e:Entity {type:'ITEM'})
               <-[:ON]-(c:Change {cosmetic:false, inherited:false})
               WITH mon, collect(DISTINCT e.uid) AS items WHERE 1 <= size(items) <= 8
               RETURN mon.uid AS key, items AS gold""",
    "inherit": """MATCH (cs:ChangeSet)-[:HAS_CHANGE]->(c:Change {inherited:true})-[:INHERITED_FROM]->(p:Entity), (c)-[:ON]->(e)
                  WITH cs, p, collect(DISTINCT e.uid) AS kids WHERE 2 <= size(kids) <= 8
                  RETURN cs.pr AS pr, p.uid AS key, kids AS gold""",
}


def make(seed: int | None = None, n_each: int = 15) -> list[dict]:
    seed = seed or {"v1": 20261128, "v2": 20261202, "v3": 20261204, "v4": 20261206, "v5": 20261208}[timeline.QSET]
    rng = random.Random(seed)
    qs = []
    seen = {(q["qtype"], q["entity"], q.get("pr"), q.get("path"))  # 앞 판에서 쓴 문항은 다시 뽑지 않는다
            for v in time_qa.PRIOR.get(timeline.QSET, [])
            for q in json.loads(Path(f"eval/multihop_questions_{v}.json").read_text())["questions"]}
    with driver() as d, d.session() as s:
        for kind, cy in MAKE.items():
            rows = sorted((dict(r) for r in s.run(cy)), key=lambda r: (r.get("pr") or 0, r["key"]))
            rows = [r for r in rows if (kind, r["key"], r.get("pr"), None) not in seen]
            for r in rng.sample(rows, min(n_each, len(rows))):
                q = {"qtype": kind, "entity": r["key"], "gold": sorted(r["gold"])}
                if "pr" in r:
                    q["pr"] = r["pr"]
                qs.append(q)
    rq = json.loads(Path("eval/retrieval_questions.json").read_text())["questions"]
    test = set(json.loads(Path("eval/split.json").read_text())["test"])
    attr = [q for q in rq if q["path"] and q["source_pr"] in test and ("why", q["entity"], None, q["path"]) not in seen]
    for q in rng.sample(attr, n_each):
        qs.append({"qtype": "why", "entity": q["entity"], "path": q["path"], "gold": q["answer_prs"]})
    for k, q in enumerate(qs):
        q["qid"] = f"m{k:03d}"
    EVAL.write_text(json.dumps({"seed": seed, "note": "id·PR 번호만. 정답은 그래프에서 뽑았다.", "questions": qs},
                               ensure_ascii=False, indent=0))
    return qs


def names() -> dict[str, str]:
    nm = {f"{e['type']}:{e['id']}": e["names"][0] for e in prepare.read("entities.jsonl") if e["names"]}
    if timeline.V2:  # 이름이 여러 엔티티에 겹치면 질문이 모호하다(v1 t015 "Summon Raptor"). id를 붙인다
        cnt: dict[str, int] = defaultdict(int)
        for n in nm.values():
            cnt[n.lower()] += 1
        nm = {u: (f"{n} (id {u.split(':', 1)[1]})" if cnt[n.lower()] > 1 else n) for u, n in nm.items()}
    return nm


def text(q: dict, nm: dict[str, str]) -> str:
    if q["qtype"] in time_qa.CYPHER:
        return time_qa.text(q, nm)
    name = nm.get(q["entity"], q["entity"].split(":", 1)[1])
    if timeline.V2:  # 평가셋 수리: 정답에 몬스터·레시피도 있는데 "items"라고 물었고, 드롭 깊이를 말하지 않았다
        if q["qtype"] == "material":
            return (f"Which game entities (items, monsters, etc.) made of {name} were changed in balance PRs, "
                    f"and in which PRs?")
        # v2 m019·m023: "두 단계"를 세 단계로 읽었다. 정답은 그룹 안 + 그 안 그룹 한 단계.
        # v3부터 이 문장을 쓴다(v4 첫 실행은 조건을 v3만으로 잘못 둬서 v2 문장으로 나갔다)
        if q["qtype"] == "drop" and timeline.QSET != "v2":
            return (f"Which items that the monster {name} can drop were changed in balance PRs? Count items listed directly "
                    f"in its drop item groups, plus items in groups nested one level inside those groups (not deeper).")
        if q["qtype"] == "drop":
            return (f"Which items that the monster {name} can drop were changed in balance PRs? Count items listed in "
                    f"its drop item groups and in groups nested inside them, up to two nesting levels.")
        if q["qtype"] == "inherit":
            # 같은 id의 아이템과 레시피가 함께 있어 부모 타입을 밝힌다(v2 첫 실행에서 inherit 오답 5개의 원인)
            kind = {"ITEM": "item", "recipe": "recipe", "MONSTER": "monster"}.get(q["entity"].split(":", 1)[0], "entity")
            return (f"When PR #{q['pr']} changed the {kind} {name}, which game entities (items, recipes, etc.) that "
                    f"inherit from it via copy-from were also affected?")
    if q["qtype"] == "material":
        return f"Which items made of {name} were changed in balance PRs, and in which PRs?"
    if q["qtype"] == "drop":
        return f"Which items that the monster {name} can drop (through its item groups) were changed in balance PRs?"
    if q["qtype"] == "inherit":
        return (f"When PR #{q['pr']} changed {name}, which items that inherit from it via copy-from "
                f"were also affected?")
    attr = time_qa.attr_phrase(q["path"])
    return f"Why was the {attr} of {name} changed? Cite the PR number."


def all_questions() -> list[dict]:
    return json.loads(time_qa.EVAL.read_text())["questions"] + json.loads(EVAL.read_text())["questions"]


# ---------------- 답 ----------------
class Answer(BaseModel):
    answer: str            # 한두 문장
    value: str | None      # 값을 묻는 질문이면 값(단위 포함)
    yes_no: bool | None    # 예/아니오 질문이면
    entities: list[str]    # 엔티티를 묻는 질문이면 id 또는 이름
    prs: list[int]         # 근거 PR 번호
    unknown: bool          # 주어진 자료로 답할 수 없으면 true


class CypherOut(BaseModel):
    cypher: str


ANSWER_SYSTEM = """You answer questions about balance changes in the game Cataclysm: Dark Days Ahead,
using ONLY the context given (PR discussion excerpts, and sometimes graph query results). Do not use outside knowledge.
Fill: answer (1-2 sentences), value (the exact value with unit, as written in the data, if the question asks for a value),
yes_no (if it is a yes/no question), entities (game ids if available, else names, if it asks which items),
prs (PR numbers that support the answer), unknown=true if the context is not enough. Use null / [] for fields that do not apply."""

SCHEMA_TEXT = """Neo4j graph of CDDA balance PRs merged between 2024-01-22 and 2026-06-06 (master branch).
Nodes
- Entity {uid:'<type>:<id>', id, type, name}. type is 'ITEM' for all items, else e.g. 'material','MONSTER','recipe','item_group'.
- ChangeSet {pr, title, merged_at: datetime, release: '0.I' | '0.I_backport_likely' | 'after_0.I'}  one merged PR
- Change {path, attr, op: added|removed|modified, old, new, cosmetic: bool, inherited: bool, valid_from: datetime, valid_to: datetime|null}
  path '' means the whole entity was added/removed. old/new are scalars or JSON strings. valid_to null = still current at the end.
  Change.old is the value just before that PR, Change.new the value right after it; new is valid from valid_from to valid_to.
  The value on a date d is the new of the latest direct change with valid_from <= d, or the old of the earliest change if none.
- Rationale {kind, summary}, Objection {summary, outcome}, Version {tag: '0.H'|'0.I'}
Relationships
- (ChangeSet)-[:HAS_CHANGE]->(Change)-[:ON]->(Entity)
- (Change)-[:INHERITED_FROM]->(Entity parent)   change propagated through copy-from (inherited:true)
- (Change)-[:NEXT_VALUE]->(Change)               next direct change of the same entity+path
- (ChangeSet)-[:RELEASED_IN]->(Version {tag:'0.I'})  only PRs actually shipped in the 0.I release
- (Entity)-[:COPY_FROM]->(Entity), (Entity)-[:MADE_OF]->(Entity material), (Entity monster)-[:DROPS]->(Entity item_group),
  (Entity item_group)-[:CONTAINS]->(Entity), (Entity recipe)-[:RESULT|USES]->(Entity)
- (ChangeSet)-[:JUSTIFIED_BY]->(Rationale), (ChangeSet)-[:RAISED]->(Objection)
Notes: match entities by name with toLower(e.name) = toLower('<name>') OR e.id = '<id>'. For direct balance changes use
Change {cosmetic:false, inherited:false}. Attribute path for top-level fields equals the field name (e.g. 'weight')."""

CYPHER_SYSTEM = SCHEMA_TEXT + """
Write ONE read-only Cypher query (MATCH/OPTIONAL MATCH/WITH/RETURN/ORDER BY/LIMIT only) that retrieves the facts needed to
answer the user's question. Return compact columns (ids, pr numbers, old/new values, dates). Add LIMIT 50."""

# graph3(정확도 보강 1·2): 엔티티마다 한 행으로 묶고, 집합 답은 answer_uid 열에서 코드로 뽑는다
CYPHER_SYSTEM3 = SCHEMA_TEXT + """
Write ONE read-only Cypher query (MATCH/OPTIONAL MATCH/WITH/RETURN/ORDER BY/LIMIT only) that retrieves the facts needed to
answer the user's question.
- Return ONE ROW PER ANSWER (per answer entity, or per value). Aggregate details per row with collect(...),
  e.g. collect(DISTINCT cs.pr) AS prs, collect({path:c.path, old:c.old, new:c.new})[..5] AS changes.
- If the question asks WHICH entities/items, put the answer entity's uid in a column named answer_uid, and return only
  entities that satisfy every condition in the question. Otherwise do not return an answer_uid column.
- Add LIMIT 200."""

# graph4(2026-11-28): v2 오답 9개에서 나온 일반 규칙만 더한다. v3 새 문항으로 잰다
CYPHER_SYSTEM4 = CYPHER_SYSTEM3 + """
- Positions written as "#N" in a question are 1-based. In a path the index is N-1: "entries #15" is entries[14].
- A nested attribute written "x (in a > b)" is the path a.b.x (e.g. "balance (in to hit)" is to_hit.balance). Match the
  full path exactly with c.path = '...'; never match only the first key.
- When the question names the type of an entity ("the recipe X", "the item X"), use only the uid of that type, even if
  another entity type has the same id."""

# graph4m(2026-11-29): "바뀐 횟수"를 Balance PR이 아니라 master 전체 이력으로 묻는다. 바깥 변경(3장 보강)을 스키마에 알린다
CYPHER_SYSTEM4M = CYPHER_SYSTEM4 + """
- (OutsideChange {path, pr, new, valid_from, source:'git-history'})-[:ON]->(Entity): a change to the entity made in master
  OUTSIDE the collected balance PRs (other PRs). It has no old value. When a question asks about the full master history,
  count both direct balance Changes (cosmetic:false, inherited:false) and OutsideChanges on the same path, and return
  the PR numbers of both."""
MASTER_Q = " Count every change in the full master git history: balance PRs and all other PRs."

_KIND = {"recipe": "recipe:", "item": "ITEM:", "monster": "MONSTER:"}


def type_filter(question: str, found: list[tuple[str, list[str]]]) -> list[tuple[str, list[str]]]:
    """graph4: 질문이 "the recipe X"처럼 종류를 밝히면 그 종류 uid만 남긴다(v2 inherit 오답 4개: 같은 id의 아이템까지 이었다)."""
    q = question.lower()
    out = []
    for ph, us in found:
        m = re.search(r"\bthe (recipe|item|monster) " + re.escape(ph.lower()) + r"\b", q)
        keep = [u for u in us if u.startswith(_KIND[m.group(1)])] if m else us
        out.append((ph, keep or us))
    return out


_WRITE = re.compile(r"\b(CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|LOAD|CALL)\b", re.I)


class Budget:
    def __init__(self, cap: float):
        self.cap, self.spent, self.calls = cap, 0.0, 0

    def add(self, r: llm.Reply) -> None:
        self.spent += r.cost
        self.calls += 1
        if self.spent > self.cap:
            raise RuntimeError(f"비용 상한 ${self.cap} 넘음(${self.spent:.4f})")


def _ask(system: str, user: str, model_cls, budget: Budget, max_tokens: int = 1500):
    r = llm.chat(MODEL, system, user, schema=strict_schema(model_cls), max_tokens=max_tokens)
    budget.add(r)
    try:
        return model_cls(**llm.parse_json(r.text)), r
    except Exception:
        return None, r


def _ctx_chunks(hits) -> str:
    return "\n\n".join(f"<excerpt pr={ch['pr']}>\n{ch['text']}\n</excerpt>" for _, ch in hits)


def run_cypher(session, cy: str) -> tuple[str, str | None]:
    if _WRITE.search(cy):
        return "", "write clause refused"
    try:
        rows = [dict(r) for r in session.run(cy, timeout=20)]
    except Exception as e:
        return "", str(e)[:300]
    out = json.dumps(rows[:50], ensure_ascii=False, default=str)
    return out[:6000], None


def run_cypher3(session, cy: str) -> tuple[str, str | None, list[str] | None]:
    """graph3: 행을 200개, 12,000자까지 보이고 잘렸으면 표시한다. answer_uid 열이 있으면 그 고유값(전체 행)을 돌려준다."""
    if _WRITE.search(cy):
        return "", "write clause refused", None
    try:
        rows = [dict(r) for r in session.run(cy, timeout=20)]
    except Exception as e:
        return "", str(e)[:300], None
    uids = None
    if rows and "answer_uid" in rows[0]:
        uids = list(dict.fromkeys(str(r["answer_uid"]) for r in rows if r.get("answer_uid")))
    shown, out = rows, json.dumps(rows, ensure_ascii=False, default=str)
    while len(out) > 12000 and len(shown) > 1:
        shown = shown[: max(1, len(shown) * 3 // 4)]
        out = json.dumps(shown, ensure_ascii=False, default=str)
    if len(shown) < len(rows):
        out = f"(truncated: showing {len(shown)} of {len(rows)} rows)\n" + out
    return out[:12500], None, uids


# ---- graph2: 질문 속 엔티티를 먼저 잇고, 그 엔티티의 값 이력(유효 기간)을 표로 준다 ----
_STOP = {"the", "of", "a", "an", "in", "and", "was", "were", "what", "which", "items", "item", "changed", "change", "pr",
         "prs", "number", "balance", "made", "monster", "drop", "can", "that", "why", "cite", "just", "before", "on",
         "how", "many", "times", "it", "from", "via", "copy", "inherit", "also", "affected", "release", "ship", "did"}


class Resolver:
    """질문 글에서 엔티티 이름·id를 가장 긴 것부터 찾는다(정확히 같은 글자만, 일반 낱말 하나짜리는 뺀다)."""

    def __init__(self, include_changes: bool = True):
        self.by: dict[str, set[str]] = defaultdict(set)
        for e in prepare.read("entities.jsonl"):
            uid = f"{e['type']}:{e['id']}"
            self.by[e["id"].lower()].add(uid)
            for n in e["names"]:
                self.by[n.lower()].add(uid)
        from .diff import family
        for c in prepare.read(timeline.CHANGES) if include_changes else []:  # 두 스냅샷에 없는 유령 엔티티도 id로 찾는다
            self.by[c["entity"].lower()].add(f"{family(c['kind'])}:{c['entity']}")

    def __call__(self, question: str, k: int = 3) -> list[tuple[str, list[str]]]:
        q = question.lower()
        spans = []
        for name, _uids in self.by.items():  # 이름이 질문 안에 낱말 경계로 들어 있나(괄호 "(off)" 같은 것도 그대로)
            if len(name) < 3 or name in _STOP:
                continue
            i = q.find(name)
            while i >= 0:
                j = i + len(name)
                w = lambda ch: ch.isalnum() or ch == "_"
                if (i == 0 or not w(q[i - 1])) and (j == len(q) or not w(q[j])):
                    spans.append((i, j, name))
                i = q.find(name, i + 1)
        spans.sort(key=lambda x: -(x[1] - x[0]))
        taken, out = [], []
        for i, j, name in spans:
            if any(i < b and a < j for a, b in taken):
                continue
            taken.append((i, j))
            out.append((name, sorted(self.by[name])[:4]))
        return out[:k]


FACTS = """MATCH (e:Entity) WHERE e.uid IN $uids
OPTIONAL MATCH (cs:ChangeSet)-[:HAS_CHANGE]->(c:Change {cosmetic:false, inherited:false})-[:ON]->(e)
WITH e, c, cs ORDER BY c.path, c.valid_from
RETURN e.uid AS uid, e.name AS name, collect(CASE WHEN c IS NULL THEN null ELSE
  {path:c.path, old:c.old, new:c.new, pr:cs.pr, at:toString(date(c.valid_from)),
   until:CASE WHEN c.valid_to IS NULL THEN null ELSE toString(date(c.valid_to)) END, release:cs.release} END) AS ch"""


def _short(v, n: int = 160) -> str:
    v = "∅" if v is None else str(v)
    return v if len(v) <= n else v[:n] + "…"


FACTS_OUTSIDE = """MATCH (o:OutsideChange)-[:ON]->(e:Entity) WHERE e.uid IN $uids
RETURN e.uid AS uid, o.path AS path, o.old AS old, o.new AS new, o.pr AS pr, toString(date(o.valid_from)) AS at"""


def _focus_rank(path: str, question: str) -> int:
    """질문 글과 겹치는 경로 낱말 수(많을수록 앞에 보인다)."""
    q = question.lower().replace("_", " ")
    words = {w for w in re.split(r"[^a-z0-9]+", path.lower().replace("_", " ")) if len(w) > 1}
    return -sum(w in q for w in words)


def facts(session, uids: list[str], max_paths: int = 20, outside: bool = False, focus: str = "") -> str:
    """엔티티마다 바뀐 경로별 값 이력: 첫 변경 전 값, 각 PR 뒤 값과 그 값이 유효했던 기간."""
    if not uids:
        return ""
    lines = []
    for r in session.run(FACTS, uids=uids):
        lines.append(f"## {r['uid']} ({r['name']})")
        by: dict[str, list[dict]] = defaultdict(list)
        for c in r["ch"]:
            by[c["path"]].append(c)
        if outside:  # graph2h: master 전체 이력의 바깥 변경도 시간순으로 끼운다
            for o in session.run(FACTS_OUTSIDE, uids=[r["uid"]]):
                by[o["path"]].append({"path": o["path"], "old": o["old"], "new": o["new"], "pr": o["pr"],
                                      "at": o["at"], "until": None, "release": "not a balance PR"})
            for cs in by.values():
                cs.sort(key=lambda c: c["at"])
                for a, b in itertools.pairwise(cs):
                    a["until"] = b["at"]
        if not by:
            lines.append("  no direct balance changes recorded")
        items = list(by.items())
        if focus:  # graph3: 질문에 나온 경로부터 보여 준다(v1은 경로 20개에서 잘려 묻는 원소가 빠지기도 했다)
            items.sort(key=lambda kv: _focus_rank(kv[0], focus))
        for path, cs in items[:max_paths]:
            p = path or "(entity added/removed)"
            seq = [f"before PR #{cs[0]['pr']} ({cs[0]['at']}): {_short(cs[0]['old'])}"]
            for c in cs:
                seq.append(f"PR #{c['pr']} ({c['at']} → {c['until'] or 'end of data'}, release {c['release']}): {_short(c['new'])}")
            lines.append(f"  {p}: " + " | ".join(seq))
    return "\n".join(lines)[: 9000 if focus else 6000]


EMPTY_RETRY = """Your query returned no rows. It may be too restrictive: a wrong label or property, an extra condition,
or a relationship the question does not need. Keep the uids given above. Write a less restrictive query that still answers
the question."""


def _empty(res: str) -> bool:
    return res.strip() in ("", "[]")


def answer(system_name: str, qs: list[dict], index, budget: Budget, out: Path, reuse: Path | None = None) -> list[dict]:
    """reuse: graph5를 잴 때 같은 문항의 graph4 기록 폴더. 쿼리 결과가 비지 않았던 문항은 graph5도 똑같이 묻기 때문에
    그 기록을 그대로 쓰고, 빈 결과였던 문항만 다시 푼다."""
    out.mkdir(parents=True, exist_ok=True)
    nm = names()
    texts = [text(q, nm) + (MASTER_Q if system_name == "graph4m" and q["qtype"] == "history" else "") for q in qs]
    k = 10 if system_name == "vector" else 5
    hits = index.search(texts, k)
    resolve = Resolver() if system_name in ("graph2", "graph2h", "graph3", "graph4", "graph5", "graph4m") else None
    g3 = system_name in ("graph3", "graph4", "graph5", "graph4m")
    g4 = system_name in ("graph4", "graph5", "graph4m")
    g4m = system_name == "graph4m"
    g5 = system_name == "graph5"
    recs = []
    with driver() as d, d.session(default_access_mode="READ") as s:
        for q, t, h in zip(qs, texts, hits, strict=False):
            f = out / f"{q['qid']}.json"
            if f.exists():
                recs.append(json.loads(f.read_text()))
                continue
            first_cy = None
            if g5 and reuse and (reuse / f.name).exists():
                prev = json.loads((reuse / f.name).read_text())
                if prev.get("cypher_error") or prev.get("graph_rows_chars", 0) > 2:
                    prev["reused"] = True
                    f.write_text(json.dumps(prev, ensure_ascii=False))
                    recs.append(prev)
                    continue
                first_cy = prev["cypher"]  # graph4가 실제로 쓴 빈 결과 쿼리에서 출발한다(첫 쿼리를 새로 뽑지 않는다)
            rec = {"qid": q["qid"], "question": t, "retrieved_prs": [ch["pr"] for _, ch in h], "cost": 0.0}
            ctx = _ctx_chunks(h)
            if system_name in ("graph", "graph2", "graph2h", "graph3", "graph4", "graph5", "graph4m"):
                hint, ef = "", ""
                if resolve:
                    found = resolve(t)
                    if g4:
                        found = type_filter(t, found)
                    rec["resolved"] = found
                    uids = [u for _, us in found for u in us]
                    if found:
                        hint = "\n\nEntities found in the question (match by uid): " + "; ".join(
                            f"'{ph}' -> {', '.join(us)}" for ph, us in found)
                    ef = (facts(s, uids, max_paths=30, focus=t, outside=g4m) if g3 else
                          facts(s, uids, outside=system_name == "graph2h"))
                csys = CYPHER_SYSTEM4M if g4m else CYPHER_SYSTEM4 if g4 else CYPHER_SYSTEM3 if g3 else CYPHER_SYSTEM
                run = (lambda cy: run_cypher3(s, cy)) if g3 else (lambda cy: (*run_cypher(s, cy), None))
                if first_cy is not None:
                    cy = first_cy
                    rec["first_reused"] = True
                else:
                    cy_out, r = _ask(csys, t + hint, CypherOut, budget, 3000 if g3 else 2000)
                    rec["cost"] += r.cost
                    cy = cy_out.cypher if cy_out else ""
                res, err, code_uids = run(cy) if cy else ("", "no query", None)
                if err:  # 한 번 고쳐 쓰게 한다
                    cy_out, r = _ask(csys, f"{t}{hint}\n\nYour previous query failed:\n{cy}\nError: {err}\nWrite a corrected query.",
                                     CypherOut, budget, 3000 if g3 else 2000)
                    rec["cost"] += r.cost
                    cy = cy_out.cypher if cy_out else ""
                    res, err, code_uids = run(cy) if cy else ("", "no query", None)
                if g5 and not err and _empty(res):  # 빈 결과면 조건을 풀어 한 번 더 묻는다. 행이 나오면 그 쿼리를 쓴다
                    cy2_out, r = _ask(csys, f"{t}{hint}\n\nYour previous query:\n{cy}\n{EMPTY_RETRY}", CypherOut, budget, 3000)
                    rec["cost"] += r.cost
                    cy2 = cy2_out.cypher if cy2_out else ""
                    res2, err2, uids2 = run(cy2) if cy2 else ("", "no query", None)
                    rec["retry_cypher"], rec["retry_rows_chars"] = cy2, len(res2)
                    if not err2 and not _empty(res2):
                        cy, res, code_uids = cy2, res2, uids2
                rec["code_entities"] = code_uids
                rec.update({"cypher": cy, "cypher_error": err, "graph_rows_chars": len(res)})
                ctx = f"<graph_query>\n{cy}\n</graph_query>\n<graph_result>\n{res or '(no rows)'}\n</graph_result>\n\n{ctx}"
                if ef:
                    ctx = f"<entity_history>\n{ef}\n</entity_history>\n\n{ctx}"
            ans, r = _ask(ANSWER_SYSTEM, f"Question: {t}\n\nContext:\n{ctx}", Answer, budget)
            rec["cost"] += r.cost
            rec["answer"] = ans.model_dump() if ans else None
            if g3 and rec["answer"] is not None and rec.get("code_entities"):
                # 집합 답은 모델이 옮겨 적지 않고 쿼리 결과의 answer_uid 열로 정한다(모델 답은 따로 남긴다)
                rec["model_entities"] = rec["answer"]["entities"]
                rec["answer"]["entities"] = rec["code_entities"]
            f.write_text(json.dumps(rec, ensure_ascii=False))
            recs.append(rec)
    return recs


# ---------------- 채점 ----------------
def _f1(pred: set, gold: set) -> float:
    if not pred or not gold:
        return 0.0
    tp = len(pred & gold)
    return 0.0 if not tp else 2 * tp / (len(pred) + len(gold))


def grade(q: dict, a: dict | None, ch: dict, rel: dict, nm_rev: dict, gold: dict | None = None) -> dict:
    """gold가 있으면(오프라인 채점, eval/gold_*.json) 그 값을 쓰고, 없으면 가공 데이터에서 정답을 계산한다."""
    tg = (lambda: gold["gold"]) if gold else (lambda: time_qa.gold(q, ch, rel))
    if not a:
        return {"ok": 0.0, "abstain": False, "invalid": True}
    t = q["qtype"]
    if a.get("unknown") and not (a.get("value") or a.get("entities") or a.get("prs") or a.get("yes_no") is not None):
        return {"ok": 0.0, "abstain": True}
    if t in ("before_pr", "as_of"):
        g = timeline._norm(tg())
        v = a.get("value") or ""
        ok = value_eq(v, g, path=q["path"])
        if not ok and LENIENT_UNITS:  # 평가 수리: 정답이 단위 없는 수(150)인데 "150 moves"처럼 단위를 붙인 답
            m = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*[A-Za-z][A-Za-z ]*", str(v))
            if m and isinstance(g, (int, float)) and not isinstance(g, bool):
                ok = abs(float(m.group(1)) - g) <= 1e-6 * max(1, abs(g))
        return {"ok": float(ok)}
    if t == "in_release":
        return {"ok": float(a.get("yes_no") is not None and a["yes_no"] == tg())}
    if t == "history":
        g = set(tg())
        p = set(a.get("prs") or [])
        return {"ok": float(p == g), "f1": _f1(p, g)}
    if t == "why":
        return {"ok": float(bool(set(a.get("prs") or []) & set(q["gold"])))}
    g = {x.split(":", 1)[1].lower() for x in q["gold"]}
    if gold:
        nm_rev = {k: set(v) for k, v in gold.get("names", {}).items()}
    preds = a.get("entities") or []
    hit: set[str] = set()
    for x in preds:  # id나 이름. 이름이면 그 이름을 가진 id 가운데 정답에 있는 것으로 본다
        x = x.strip()
        cand = {(x.split(":", 1)[1] if ":" in x else x).lower()} | nm_rev.get(x.lower(), set())
        hit |= cand & g
    f = 2 * len(hit) / (len(preds) + len(g)) if preds and hit else 0.0
    return {"ok": float(len(hit) == len(g) and len(preds) == len(g)), "f1": round(f, 3)}


LENIENT_UNITS = True


def dev_qids(per_type: int = 4) -> set[str]:
    if timeline.V2:  # v2 문항은 graph3를 설계할 때 보지 않았다. 전부 시험 문항이다
        return set()
    seen: dict[str, int] = defaultdict(int)
    out = set()
    for q in all_questions():
        seen[q["qtype"]] += 1
        if seen[q["qtype"]] <= per_type:
            out.add(q["qid"])
    return out


def _records(src: Path) -> list[dict]:
    """답 기록. 폴더(runs/qa/…, 문항마다 JSON) 또는 results/qa/…/<system>.jsonl(채점에 필요한 칸만)."""
    if src.suffix == ".jsonl":
        return [json.loads(line) for line in src.read_text().splitlines() if line.strip()]
    return [json.loads(f.read_text()) for f in sorted(src.glob("*.json"))]


GOLD = Path(f"eval/gold_{timeline.QSET}.json")


def gold_table() -> dict:
    """문항마다 정답 값(게임 데이터 값, CC BY-SA)과 실제 master 이력의 PR, 여러 단계 정답의 이름 → id. 가공 데이터가 있어야 만든다."""
    qs = all_questions()
    ch = timeline.chains()
    rel = {r["pr"]: r["release"] for r in prepare.read("releases.jsonl")}
    nm = names()
    hp = prepare.OUT / timeline.HISTORY
    full = json.loads(hp.read_text()) if hp.exists() else {}
    out = {}
    for q in qs:
        row: dict = {}
        if q["qtype"] in time_qa.CYPHER:
            g = time_qa.gold(q, ch, rel)
            row["gold"] = timeline._norm(g) if q["qtype"] in ("before_pr", "as_of") else g
            if q["qtype"] == "history" and full:
                evs = full.get(f"{q['entity']}|{q['path']}", {"events": []})["events"]
                row["master_prs"] = sorted({e["pr"] for e in evs if not e["gone"]}, key=lambda x: (x is None, x or 0))
        elif q["qtype"] != "why":
            names_map: dict[str, list[str]] = defaultdict(list)
            for uid in q["gold"]:
                if uid in nm:
                    names_map[nm[uid].lower()].append(uid.split(":", 1)[1].lower())
            row["names"] = names_map
        out[q["qid"]] = row
    GOLD.write_text(json.dumps({"note": "qa score --offline용 정답 표. 값은 CDDA 게임 데이터(CC BY-SA 3.0)", "questions": out},
                               ensure_ascii=False, indent=0))
    return out


SLIM = ("qid", "cost", "cypher", "cypher_error", "code_entities", "retrieved_prs", "graph_rows_chars", "retry_rows_chars",
        "reused", "first_reused")


def export(system: str, src: Path) -> Path:
    """답 기록에서 채점에 필요한 칸만 남겨 results/에 둔다(모델이 쓴 자유 문장 answer.answer와 질문 글은 뺀다)."""
    dst = Path(f"results/qa/{timeline.QSET}/{system}.jsonl")  # system에 반복 번호(-r2)가 붙을 수 있다
    dst.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for rec in _records(src):
        a = rec.get("answer")
        slim = {k: rec[k] for k in SLIM if k in rec}
        slim["answer"] = {k: a[k] for k in ("value", "yes_no", "entities", "prs", "unknown")} if a else None
        lines.append(json.dumps(slim, ensure_ascii=False))
    dst.write_text("\n".join(lines) + "\n")
    return dst


def answer_key(q: dict, a: dict | None):
    """두 실행의 답이 같은지 비교할 열쇠. 값은 정규화, PR·엔티티는 집합으로 본다."""
    a = a or {}
    t = q["qtype"]
    if t in ("before_pr", "as_of"):
        return str(timeline._norm(a.get("value"))).strip().lower()
    if t == "in_release":
        return a.get("yes_no")
    if t in ("history", "why"):
        return tuple(sorted(a.get("prs") or []))
    return tuple(sorted({(x.split(":", 1)[1] if ":" in x else x).lower() for x in a.get("entities") or []}))


def score(run_dir: Path, offline: bool = False, partner: Path | None = None) -> dict:
    """partner: 같은 문항을 따로 한 번 더 답한 기록. 주면 두 답이 다른 문항을 답하지 않는 자기일치 규칙도 잰다."""
    qs = {q["qid"]: q for q in all_questions()}
    gt = json.loads(GOLD.read_text())["questions"] if offline else None
    ch, rel, nm_rev = {}, {}, defaultdict(set)
    if not offline:
        ch = timeline.chains()
        rel = {r["pr"]: r["release"] for r in prepare.read("releases.jsonl")}
        for uid, n in names().items():
            nm_rev[n.lower()].add(uid.split(":", 1)[1].lower())
    rows = []
    answers = {}
    for rec in _records(run_dir):
        q = qs[rec["qid"]]
        answers[q["qid"]] = rec.get("answer") or {}
        g = grade(q, rec.get("answer"), ch, rel, nm_rev, gold=gt[q["qid"]] if gt else None)
        a = rec.get("answer") or {}
        rows.append({"qid": q["qid"], "qtype": q["qtype"], **g, "cost": rec["cost"],
                     "cypher_error": rec.get("cypher_error"),
                     "flag_unknown": bool(a.get("unknown")),
                     "flag_empty": "graph_rows_chars" in rec and rec["graph_rows_chars"] <= 2})
    by = defaultdict(list)
    for r in rows:
        by[r["qtype"]].append(r)
    agg = lambda rs: {"n": len(rs), "acc": round(sum(r["ok"] for r in rs) / len(rs), 3),
                      "abstain": sum(bool(r.get("abstain")) for r in rs),
                      **({"f1": round(sum(r.get("f1", 0) for r in rs) / len(rs), 3)} if any("f1" in r for r in rs) else {})}
    # 3장 보강의 전체 이력으로 history 질문을 실제 master 기준으로도 채점한다(Balance PR만 본 정답은 13/20이 불완전)
    hp = prepare.OUT / timeline.HISTORY
    full = json.loads(hp.read_text()) if (not offline and hp.exists()) else None
    if full is not None or gt:
        for r in rows:
            if r["qtype"] != "history":
                continue
            q = qs[r["qid"]]
            if gt:
                true = set(gt[q["qid"]].get("master_prs", []))
            else:
                true = {e["pr"] for e in full.get(f"{q['entity']}|{q['path']}", {"events": []})["events"] if not e["gone"]}
            a = answers[q["qid"]]
            r["ok_master"] = float(set(a.get("prs") or []) == true)
            r["f1_master"] = round(_f1(set(a.get("prs") or []), true), 3)
    dev = dev_qids()
    held = [r for r in rows if r["qid"] not in dev]
    held_by = defaultdict(list)
    for r in held:
        held_by[r["qtype"]].append(r)
    return {"all": agg(rows), "by_type": {k: agg(v) for k, v in sorted(by.items())},
            "held_out": {"note": "프롬프트를 고칠 때 본 dev 32문항(꼴마다 앞 4개)을 뺀 것", "all": agg(held),
                         "by_type": {k: agg(v) for k, v in sorted(held_by.items())}},
            "history_vs_master": {"n": sum("ok_master" in r for r in rows),
                                  "acc": round(sum(r.get("ok_master", 0) for r in rows) / max(1, sum("ok_master" in r for r in rows)), 3),
                                  "f1": round(sum(r.get("f1_master", 0) for r in rows) / max(1, sum("ok_master" in r for r in rows)), 3)},
            "cost": round(sum(r["cost"] for r in rows), 4),
            "cypher_errors": sum(bool(r.get("cypher_error")) for r in rows),
            "selective": selective(rows, _verify_flags(run_dir), _disagree(qs, answers, partner)), "rows": rows}


def _disagree(qs: dict, answers: dict, partner: Path | None) -> set[str] | None:
    if partner is None:
        return None
    other = {r["qid"]: r.get("answer") for r in _records(partner)}
    return {qid for qid, a in answers.items() if answer_key(qs[qid], a) != answer_key(qs[qid], other.get(qid))}


def _verify_flags(run_dir: Path) -> dict[str, list[str]] | None:
    """verify.py가 남긴 대조 표시(results/qa/<판>/verify/<실행>.jsonl). 없으면 None."""
    from . import verify

    name = run_dir.stem if run_dir.suffix == ".jsonl" else run_dir.name.removesuffix("-haiku-5.5")
    return verify.load(Path(f"results/qa/{timeline.QSET}/{name}.jsonl"))


def selective(rows: list[dict], vflags: dict[str, list[str]] | None = None, disagree: set[str] | None = None) -> dict:
    """모르면 답하지 않기: 규칙마다 답한 비율(coverage)과 답한 것 가운데 정답 비율(acc_answered).
    unknown: 답 모델이 unknown=true로 표시한 문항을 답하지 않은 것으로 본다.
    unknown_or_empty: 거기에 그래프 쿼리 결과가 빈 문항도 더한다(자료 없이 글 조각만으로 답한 경우).
    verified: verify.py가 답과 근거가 맞지 않는다고 표시한 문항(모호한 엔티티, 근거에 없는 값·PR 등)을 답하지 않는다.
    consistent: 같은 문항을 따로 한 번 더 답한 기록(partner)과 답이 다르면 답하지 않는다.
    all_checks: consistent + verified + 빈 쿼리 결과."""
    out = {}
    rules = {"none": lambda r: False, "unknown": lambda r: r["flag_unknown"],
             "unknown_or_empty": lambda r: r["flag_unknown"] or r["flag_empty"]}
    if vflags is not None:
        rules["verified"] = lambda r: bool(vflags.get(r["qid"]))
    if disagree is not None:
        rules["consistent"] = lambda r: r["qid"] in disagree
        if vflags is not None:
            rules["all_checks"] = lambda r: r["qid"] in disagree or bool(vflags.get(r["qid"])) or r["flag_empty"]
    for name, skip in rules.items():
        ans = [r for r in rows if not skip(r) and not r.get("abstain")]
        wrong = [r["qid"] for r in ans if r["ok"] < 1]
        out[name] = {"answered": len(ans), "coverage": round(len(ans) / len(rows), 3),
                     "acc_answered": round(sum(r["ok"] for r in ans) / max(1, len(ans)), 3),
                     "wrong_answered": wrong}
    return out
