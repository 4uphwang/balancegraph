"""가공 표(runs/processed)와 추출 결과를 Neo4j에 싣는다. ontology/schema.md의 노드·관계를 그대로 따른다.

노드
- Version {tag}                     0.H, 0.I
- Entity {uid, id, type, ...}       uid = "<type>:<id>", 아이템 종류는 ITEM으로 묶음
- ChangeSet {pr, title, summary, merged_at}
- Change {uid, path, attr, op, old, new, old_std, new_std, dim, direction, inherited}
- Rationale {uid, kind, summary, source}, Objection {uid, summary, outcome, source}  (LLM 추출, 검수 전)
관계
- (ChangeSet)-[:HAS_CHANGE]->(Change)-[:ON]->(Entity), (Change)-[:INHERITED_FROM]->(Entity 부모)
- (ChangeSet)-[:RELEASED_IN {backport}]->(Version)  0.I 브랜치에 실제로 들어간 PR만(release.py). 나머지는 ChangeSet.release='after_0.I'
- (Version)-[:NEXT]->(Version), (Entity)-[:EXISTS_IN]->(Version)
- (OutsideChange {path, pr, old, new, valid_from, source:'git-history'})-[:ON]->(Entity)  Balance PR 밖의 실제 값 변경(3장 보강)
- (Change)-[:NEXT_VALUE]->(Change)  같은 (엔티티, 경로)의 다음 직접 변경. Change.valid_from~valid_to(없으면 지금까지)
- (Entity)-[:COPY_FROM|MADE_OF|RESULT|USES|DROPS|CONTAINS {versions}]->(Entity)  게임 데이터 구조
- (ChangeSet)-[:JUSTIFIED_BY]->(Rationale)-[:ABOUT]->(Entity), (ChangeSet)-[:RAISED]->(Objection)
- (ChangeSet)-[:MENTIONS {attribute}]->(Entity)   토론에서 뽑은 변경 표현을 이은 것
"""

from __future__ import annotations

import itertools
import json
import os
from collections import defaultdict
from pathlib import Path

from dotenv import load_dotenv

from . import prepare, timeline
from .diff import family
from .link import link

load_dotenv()
URI = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
RELEASES = {"0.H": "2024-01-21", "0.I": "2026-06-06"}
EXTRACT_RUN = Path("runs/extract/v2-claude-haiku-5.5")


def driver():
    from neo4j import GraphDatabase

    return GraphDatabase.driver(URI, auth=("neo4j", os.environ["NEO4J_PASSWORD"]))


def _j(v, limit: int = 2000):
    """속성값은 Neo4j가 받는 꼴로: 수·문자열은 그대로, 목록·객체는 JSON 문자열."""
    if v is None or isinstance(v, (bool, int, float)):
        return v
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return s[:limit]


# ---- 게임 데이터 구조 관계 ----

def _strings(x) -> list[str]:
    """components·tools처럼 중첩 목록에서 id 문자열만 꺼낸다. ["id", 2, "LIST"]의 LIST는 요구사항 목록."""
    out: list[str] = []
    if isinstance(x, str):
        out.append(x)
    elif isinstance(x, list):
        if len(x) >= 2 and isinstance(x[0], str) and not isinstance(x[1], (list, dict)):
            out.append(x[0])
        else:
            for y in x:
                out += _strings(y)
    return out


def _group_refs(x) -> list[tuple[str, str]]:
    """아이템 그룹 항목에서 (종류, id). 종류는 item 또는 group."""
    out: list[tuple[str, str]] = []
    if isinstance(x, str):
        out.append(("group", x))
    elif isinstance(x, dict):
        for k in ("item", "group", "collection", "distribution"):
            v = x.get(k)
            if isinstance(v, str):
                out.append(("item" if k == "item" else "group", v))
            elif isinstance(v, list):
                for y in v:
                    out += _group_refs(y)
        for k in ("entries", "items", "groups"):
            if k in x:
                out += _group_refs(x[k])
        for v in x.values():  # "both": {"entries": …} 같은 하위 묶음
            if isinstance(v, dict) and ("entries" in v or "items" in v):
                out += _group_refs(v)
    elif isinstance(x, list):
        if len(x) == 2 and isinstance(x[0], str) and isinstance(x[1], (int, float)):
            out.append(("item", x[0]))  # ["seed_wheat", 60]
        else:
            for y in x:
                out += (_group_refs(y) if not isinstance(y, str) else [("item", y)])
    return out


def structure(by_id: dict[str, list[str]]) -> list[dict]:
    """버전 스냅샷에서 관계를 뽑아 (출발, 관계, 도착, 역할)별로 버전 목록을 모은다."""

    def resolve(i: str, prefer: tuple[str, ...]) -> list[str]:
        cands = by_id.get(i, [])
        for p in prefer:
            hit = [u for u in cands if u.startswith(p + ":")]
            if hit:
                return hit
        return [u for u in cands if not u.startswith(("recipe:", "uncraft:"))][:1]

    rels: dict[tuple, set[str]] = defaultdict(set)
    for ver in prepare.VERSIONS:
        for r in prepare.read(f"snapshots/{ver}.jsonl"):
            o, src = r["obj"], f"{r['type']}:{r['id']}"

            def add(rel, ids, prefer, role="", src=src, ver=ver):
                for i in ids:
                    for dst in resolve(i, prefer):
                        if dst != src:
                            rels[(src, rel, dst, role)].add(ver)

            if "copy-from" in o:
                add("COPY_FROM", [o["copy-from"]], (r["type"],))
            mat = o.get("material")
            if mat is not None:
                ids = [m if isinstance(m, str) else m.get("type") for m in (mat if isinstance(mat, list) else [mat])]
                add("MADE_OF", [i for i in ids if isinstance(i, str)], ("material",))
            if r["type"] in ("recipe", "uncraft"):
                if isinstance(o.get("result"), str):
                    add("RESULT", [o["result"]], ("ITEM",))
                add("USES", _strings(o.get("components", [])), ("ITEM", "requirement"), "component")
                add("USES", _strings(o.get("tools", [])), ("ITEM",), "tool")
                add("USES", _strings(o.get("using", [])), ("requirement",), "requirement")
            if r["type"] == "MONSTER" and "death_drops" in o:
                for kind, i in _group_refs(o["death_drops"]):
                    add("DROPS", [i], ("item_group",) if kind == "group" else ("ITEM",))
            if r["type"] == "item_group":
                for kind, i in _group_refs({k: o[k] for k in ("entries", "items", "groups") if k in o}):
                    add("CONTAINS", [i], ("item_group",) if kind == "group" else ("ITEM",))
    return [{"src": s, "rel": rel, "dst": d, "role": role, "versions": sorted(v)}
            for (s, rel, d, role), v in rels.items()]


# ---- 싣기 ----

def _batches(rows: list[dict], n: int = 5000):
    for i in range(0, len(rows), n):
        yield rows[i:i + n]


def _run(session, cypher: str, rows: list[dict]) -> None:
    for b in _batches(rows):
        session.run(cypher, rows=b).consume()


def load(extract_run: Path = EXTRACT_RUN) -> dict:
    ents = prepare.read("entities.jsonl")
    prs = prepare.read("prs.jsonl")
    changes = prepare.read(timeline.CHANGES)
    by_id: dict[str, list[str]] = defaultdict(list)
    for e in ents:
        by_id[e["id"]].append(f"{e['type']}:{e['id']}")

    ent_rows = [{
        "uid": f"{e['type']}:{e['id']}", "id": e["id"], "type": e["type"],
        "raw_type_0H": e.get("raw_types", {}).get("0.H"), "raw_type_0I": e.get("raw_types", {}).get("0.I"),
        "name": e["names"][0] if e["names"] else None, "names": e["names"], "versions": e["versions"],
        "abstract": e["abstract"],
    } for e in ents]
    known = {r["uid"] for r in ent_rows}
    ghosts = []  # 0.H와 0.I 사이에 생겼다 사라져 두 스냅샷 어디에도 없는 엔티티
    ch_rows = []
    for i, c in enumerate(changes):
        uid = f"{family(c['kind'])}:{c['entity']}"
        if uid not in known:
            known.add(uid)
            ghosts.append({"uid": uid, "id": c["entity"], "type": family(c["kind"])})
        parent = None
        if c["inherited_from"]:
            ps = [u for u in by_id.get(c["inherited_from"], []) if u.startswith(family(c["kind"]) + ":")]
            parent = ps[0] if ps else None
        ch_rows.append({
            "uid": f"{c['pr']}|{uid}|{c['path']}|{c['inherited_from'] or ''}|{i}", "pr": c["pr"], "entity": uid,
            "path": c["path"], "attr": c["attr"], "op": c["op"], "old": _j(c["old"]), "new": _j(c["new"]),
            "old_std": c["old_std"], "new_std": c["new_std"], "dim": c["dim"], "direction": c["direction"],
            "cosmetic": c["cosmetic"], "inherited": bool(c["inherited_from"]), "parent": parent,
            "merged_at": c["merged_at"],
        })
    # 3장 시간축: 같은 (엔티티, 경로)의 직접 변경을 머지 순서로 잇는다. 새 값은 다음 변경 전까지 유효하다.
    chain: dict[tuple, list[dict]] = defaultdict(list)
    for r in ch_rows:
        if not r["cosmetic"] and not r["inherited"]:
            chain[(r["entity"], r["path"])].append(r)
    nexts = []
    for rs in chain.values():
        rs.sort(key=lambda r: (r["merged_at"], r["pr"]))
        for a, b in itertools.pairwise(rs):
            a["valid_to"] = b["merged_at"]
            nexts.append({"a": a["uid"], "b": b["uid"]})
    # 릴리스 소속(release.py): master 머지 ≠ 릴리스 포함. 0.I는 2025-07-08에 갈라진 안정판이다.
    rel_path = prepare.OUT / "releases.jsonl"
    release = {r["pr"]: r["release"] for r in prepare.read("releases.jsonl")} if rel_path.exists() else {}
    pr_rows = [{"pr": p["pr"], "title": p["title"], "summary": p["summary"], "merged_at": p["merged_at"],
                "labels": p["labels"], "release": release.get(p["pr"], "unknown")} for p in prs]

    rat, obj, men = [], [], []
    for f in sorted(extract_run.glob("*.json")):
        rec = json.loads(f.read_text())
        ex = rec.get("extraction") or {}
        src = f"llm:{rec.get('model', '').split('/')[-1]}:{extract_run.name}"
        for k, r in enumerate(ex.get("rationales", [])):
            about = sorted({u for m in r["about"] for i in link(m) for u in by_id.get(i, [])})
            rat.append({"uid": f"{rec['pr']}|r{k}", "pr": rec["pr"], "kind": r["kind"], "summary": r["summary"],
                        "source": src, "about": about})
        for k, o in enumerate(ex.get("objections", [])):
            obj.append({"uid": f"{rec['pr']}|o{k}", "pr": rec["pr"], "summary": o["summary"],
                        "outcome": o["outcome"], "source": src})
        for c in ex.get("changes", []):
            for i in link(c["entity"]):
                for u in by_id.get(i, []):
                    men.append({"pr": rec["pr"], "uid": u, "attribute": c["attribute"], "direction": c["direction"],
                                "source": src})
    rels = structure(by_id)

    with driver() as d, d.session() as s:
        s.run("MATCH (n) CALL (n) { DETACH DELETE n } IN TRANSACTIONS OF 10000 ROWS").consume()
        for label, key in (("Entity", "uid"), ("ChangeSet", "pr"), ("Change", "uid"), ("Version", "tag"),
                           ("Rationale", "uid"), ("Objection", "uid")):
            s.run(f"CREATE CONSTRAINT IF NOT EXISTS FOR (n:{label}) REQUIRE n.{key} IS UNIQUE").consume()
        s.run("CREATE INDEX IF NOT EXISTS FOR (n:Entity) ON (n.id)").consume()
        s.run("CREATE INDEX IF NOT EXISTS FOR (n:Change) ON (n.attr)").consume()

        s.run("UNWIND $rows AS r MERGE (v:Version {tag: r.tag}) SET v.released = date(r.released)",
              rows=[{"tag": t, "released": d_} for t, d_ in RELEASES.items()]).consume()
        s.run("MATCH (a:Version {tag:'0.H'}), (b:Version {tag:'0.I'}) MERGE (a)-[:NEXT]->(b)").consume()
        _run(s, """UNWIND $rows AS r CREATE (e:Entity) SET e = r""", ent_rows)
        _run(s, """UNWIND $rows AS r CREATE (e:Entity) SET e = r, e.ghost = true""", ghosts)
        _run(s, """UNWIND $rows AS r MATCH (e:Entity {uid: r.uid}) UNWIND r.versions AS t
                   MATCH (v:Version {tag: t}) CREATE (e)-[:EXISTS_IN]->(v)""", ent_rows)
        _run(s, """UNWIND $rows AS r CREATE (c:ChangeSet) SET c = r, c.merged_at = datetime(r.merged_at)
                   WITH c, r WHERE r.release STARTS WITH '0.I' MATCH (v:Version {tag: '0.I'})
                   CREATE (c)-[x:RELEASED_IN]->(v) SET x.backport = r.release <> '0.I'""", pr_rows)
        _run(s, """UNWIND $rows AS r
                   MATCH (cs:ChangeSet {pr: r.pr}), (e:Entity {uid: r.entity})
                   CREATE (c:Change) SET c = r {.uid, .path, .attr, .op, .old, .new, .old_std, .new_std, .dim,
                                                .direction, .cosmetic, .inherited}, c.valid_from = datetime(r.merged_at),
                                                c.valid_to = CASE WHEN r.valid_to IS NULL THEN null ELSE datetime(r.valid_to) END
                   CREATE (cs)-[:HAS_CHANGE]->(c)-[:ON]->(e)""", ch_rows)
        _run(s, """UNWIND $rows AS r MATCH (a:Change {uid: r.a}), (b:Change {uid: r.b})
                   CREATE (a)-[:NEXT_VALUE]->(b)""", nexts)
        _run(s, """UNWIND $rows AS r MATCH (c:Change {uid: r.uid}), (p:Entity {uid: r.parent})
                   CREATE (c)-[:INHERITED_FROM]->(p)""", [r for r in ch_rows if r["parent"]])
        by_rel: dict[str, list[dict]] = defaultdict(list)
        for r in rels:
            by_rel[r["rel"]].append(r)
        for rel, rows in by_rel.items():
            _run(s, f"""UNWIND $rows AS r MATCH (a:Entity {{uid: r.src}}), (b:Entity {{uid: r.dst}})
                        CREATE (a)-[x:{rel}]->(b) SET x.versions = r.versions, x.role = r.role""", rows)
        _run(s, """UNWIND $rows AS r MATCH (cs:ChangeSet {pr: r.pr})
                   CREATE (x:Rationale) SET x = r {.uid, .kind, .summary, .source}, x.reviewed = false
                   CREATE (cs)-[:JUSTIFIED_BY]->(x)
                   WITH x, r UNWIND r.about AS u MATCH (e:Entity {uid: u}) CREATE (x)-[:ABOUT]->(e)""", rat)
        _run(s, """UNWIND $rows AS r MATCH (cs:ChangeSet {pr: r.pr})
                   CREATE (x:Objection) SET x = r {.uid, .summary, .outcome, .source}, x.reviewed = false
                   CREATE (cs)-[:RAISED]->(x)""", obj)
        _run(s, """UNWIND $rows AS r MATCH (cs:ChangeSet {pr: r.pr}), (e:Entity {uid: r.uid})
                   MERGE (cs)-[m:MENTIONS]->(e) SET m.attributes = coalesce(m.attributes, []) + r.attribute,
                   m.source = r.source""", men)
        # 3장 보강: master 전체 이력에서 찾은, Balance PR 밖의 값 변경. 기존 Change와 섞지 않으려고 따로 둔다
        hp = prepare.OUT / timeline.HISTORY
        if hp.exists():
            outside = []
            for key, x in json.loads(hp.read_text()).items():
                uid, path = key.split("|", 1)
                for k, e in enumerate(x["events"]):
                    if not e["in_set"] and not e["gone"]:
                        outside.append({"uid": f"{key}|{k}", "entity": uid, "path": path, "pr": e["pr"], "sha": e["sha"],
                                        "old": _j(e["old"]), "new": _j(e["new"]), "at": e["at"]})
            _run(s, """UNWIND $rows AS r MATCH (e:Entity {uid: r.entity})
                       CREATE (o:OutsideChange) SET o = r {.uid, .path, .pr, .sha, .old, .new}, o.valid_from = datetime(r.at),
                              o.source = 'git-history'
                       CREATE (o)-[:ON]->(e)""", outside)
        counts = {
            "nodes": {r["l"]: r["n"] for r in s.run("MATCH (n) RETURN labels(n)[0] AS l, count(*) AS n")},
            "rels": {r["t"]: r["n"] for r in s.run("MATCH ()-[x]->() RETURN type(x) AS t, count(*) AS n")},
        }
    counts["ghost_entities"] = len(ghosts)
    Path("runs/graph_counts.json").write_text(json.dumps(counts, indent=1))
    return counts
