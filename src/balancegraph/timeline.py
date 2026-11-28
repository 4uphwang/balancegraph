"""3장 시간축: 정답 변경을 (엔티티, 속성 경로)마다 머지 순서로 이어 값의 유효 기간을 만든다. LLM을 쓰지 않는다.

한 사슬 = 같은 (엔티티, 경로)를 바꾼 직접·비화장 변경들을 merged_at 순으로 늘어놓은 것.
k번째 변경의 새 값은 k번째 머지 시각부터 k+1번째 머지 시각(없으면 0.I)까지 유효하다.

확인(정답이 이미 있어 사람이 보지 않아도 된다)
- start: 첫 변경의 이전 값 == 0.H 스냅샷의 그 경로 값
- link:  k번째 이전 값 == k-1번째 새 값 (사이에 우리가 모으지 않은 PR이 끼었는지)
- end:   마지막 새 값 == 0.I 스냅샷의 그 경로 값
어긋남은 대부분 수집 범위(밸런스 PR 348건) 밖의 PR이 같은 값을 바꾼 경우다. 그 비율이 "이 그래프의 시간 지식이 어디까지 완전한가"이다.
엔티티 추가·삭제(경로 "")는 0.H/0.I에 그 엔티티가 있는지로 본다.
"""

from __future__ import annotations

import json
import os
import re
from collections import defaultdict
from pathlib import Path

from . import prepare
from .diff import _elem_key, family, objects

# 3·4장이 읽는 변경 파일. v2는 목록 원소를 내용 키로 부른다(diff.KEYED). BG_CHANGES=changes.jsonl이면 v1.
CHANGES = os.environ.get("BG_CHANGES", "changes_v2.jsonl")
V2 = CHANGES != "changes.jsonl"
# 4장 문항 판. v1·v2는 변경 파일을 따른다. v3(2026-11-28): v2 오답 9개를 본 뒤 고친 graph4를 재려고 seed를 바꾸고
# v2에서 쓴 문항을 뺀 새 셋. BG_QSET=v3로 고른다(v2 변경 파일 위에서만)
QSET = os.environ.get("BG_QSET") or ("v2" if V2 else "v1")
HISTORY = "history_chains.json" if V2 else "history_chains_v1.json"  # history.py 결과(경로 규칙이 같아야 한다)
MISSING = object()
_TOKEN = re.compile(r"([^.\[\]]+)|\[(\d+)\]|\[([^\]=]+=[^\]]*)\]")


def tokens(path: str) -> list[tuple[str, str, str]]:
    return _TOKEN.findall(path)


def get(obj, path: str):
    """'a.b[0].c' 또는 'a[item=x].c' 경로의 값. 없으면 MISSING."""
    cur = obj
    for key, idx, kv in _TOKEN.findall(path):
        if kv:
            if not isinstance(cur, list):
                return MISSING
            hit = [x for x in cur if _elem_key(x) == kv]
            if len(hit) != 1:
                return MISSING
            cur = hit[0]
        elif key:
            if not isinstance(cur, dict) or key not in cur:
                return MISSING
            cur = cur[key]
        else:
            i = int(idx)
            if not isinstance(cur, list) or i >= len(cur):
                return MISSING
            cur = cur[i]
    return cur


def _norm(v):
    return None if v is MISSING else v


# 비교 기준. 0.H·0.I는 릴리스 태그(안정판 브랜치), master-*는 같은 master 줄기의 커밋이다.
# 0.H 브랜치는 master-2024-01-04(f255964)에서, 0.I 브랜치는 2025-07-08에 master에서 갈라졌다.
MASTER_START, MASTER_END = "master-2024-01-04", "master-2026-06-06"


def snapshot(ver: str) -> dict[str, list[dict]]:
    """uid(family:id) -> 객체들. 같은 id가 여러 파일에 있으면 모두 둔다."""
    out: dict[str, list[dict]] = defaultdict(list)
    if (prepare.OUT / f"snapshots/{ver}.jsonl").exists():
        for r in prepare.read(f"snapshots/{ver}.jsonl"):
            out[f"{family(r['type'])}:{r['id']}"].append(r["obj"])
        return out
    root = Path("raw") / "versions" / ver / "data" / "json"  # master 커밋은 바로 읽는다
    for p in sorted(root.rglob("*.json")):
        if any(s in p.as_posix() for s in prepare.SKIP_PATHS):
            continue
        try:
            data = json.loads(p.read_text())
        except json.JSONDecodeError:
            continue
        for (t, eid), (o, _) in objects(data, "").items():
            out[f"{t}:{eid}"].append(o)
    return out


def _snap_has(snap: dict, uid: str, path: str, value) -> bool | None:
    """스냅샷에 그 값이 있나. 엔티티가 없으면 None(판단 불가)이 아니라 값 None으로 본다."""
    objs = snap.get(uid)
    if path == "":
        return (value is not None) == bool(objs)
    if not objs:
        return value is None
    return any(_norm(get(o, path)) == value for o in objs)


def chains() -> dict[tuple[str, str], list[dict]]:
    out: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for c in prepare.read(CHANGES):
        if c["cosmetic"] or c["inherited_from"]:
            continue
        out[(f"{family(c['kind'])}:{c['entity']}", c["path"])].append(c)
    for v in out.values():
        v.sort(key=lambda c: (c["merged_at"], c["pr"]))
    return out


def _val(c: dict, side: str):
    """엔티티 추가·삭제는 객체 전체 대신 있음/없음만 본다."""
    if c["path"] == "":  # 추가·삭제 행에는 old/new가 비어 있어 op로 정한다
        return True if (c["op"] == "removed") == (side == "old") else None
    return c[side]


def intervals(chain: list[dict]) -> list[dict]:
    rows = [{"value": _val(chain[0], "old"), "from": "0.H", "to": chain[0]["merged_at"], "set_by": None}]
    for k, c in enumerate(chain):
        rows.append({"value": _val(c, "new"), "from": c["merged_at"],
                     "to": chain[k + 1]["merged_at"] if k + 1 < len(chain) else "0.I", "set_by": c["pr"]})
    return rows


def check(start: str = MASTER_START, end: str = MASTER_END) -> dict:
    H, snap_i = snapshot(start), snapshot(end)
    ch = chains()
    stat = defaultdict(lambda: [0, 0])  # 이름 -> [맞음, 전체]
    examples: dict[str, list] = defaultdict(list)
    per_chain = []
    for (uid, path), cs in ch.items():
        kind = "entity" if path == "" else "attr"
        s = _snap_has(H, uid, path, _val(cs[0], "old"))
        e = _snap_has(snap_i, uid, path, _val(cs[-1], "new"))
        links = [_val(cs[k], "old") == _val(cs[k - 1], "new") for k in range(1, len(cs))]
        for name, ok in (("start", s), ("end", e)):
            stat[f"{kind}_{name}"][0] += ok
            stat[f"{kind}_{name}"][1] += 1
            if not ok and len(examples[f"{kind}_{name}"]) < 5:
                examples[f"{kind}_{name}"].append({"entity": uid, "path": path, "prs": [c["pr"] for c in cs]})
        for ok in links:
            stat[f"{kind}_link"][0] += ok
            stat[f"{kind}_link"][1] += 1
        if len(cs) > 1:
            stat[f"{kind}_multi_chain"][1] += 1
            stat[f"{kind}_multi_chain"][0] += all(links)
        whole = s and e and all(links)
        stat[f"{kind}_whole_chain"][0] += whole
        stat[f"{kind}_whole_chain"][1] += 1
        per_chain.append({"entity": uid, "path": path, "n": len(cs), "start": s, "end": e,
                          "links_ok": sum(links), "links": len(links)})
    rate = {k: {"ok": a, "n": b, "rate": round(a / b, 3) if b else None} for k, (a, b) in sorted(stat.items())}
    sizes = defaultdict(int)
    for x in per_chain:
        sizes[min(x["n"], 4)] += 1
    return {"start": start, "end": end, "chains": len(ch), "chain_len": {("4+" if k == 4 else str(k)): v for k, v in sorted(sizes.items())},
            "checks": rate, "examples": examples}


def as_of(uid: str, path: str, when: str, ch: dict | None = None):
    """그 시각(ISO 문자열)에 유효하던 값. 사슬이 없으면 MISSING(이 그래프는 모른다)."""
    cs = (ch or chains()).get((uid, path))
    if not cs:
        return MISSING
    val = _val(cs[0], "old")
    for c in cs:
        if c["merged_at"] <= when:
            val = _val(c, "new")
    return val


def write_report(path: Path = Path("reports/timeline_check.json")) -> dict:
    res = {"master": check(), "release_tags": check("0.H", "0.I"), "master_top_level": check_top()}
    path.write_text(json.dumps(res, ensure_ascii=False, indent=1))
    return res


# ---- 최상위 속성 단위 사슬(3장 보강) ----
# 목록 길이가 같으면 diff는 원소 경로(proficiencies[3].proficiency)를, 다르면 목록 전체(proficiencies)를 낸다.
# 그래서 같은 속성이 PR마다 다른 사슬로 갈렸다. PR 앞뒤 파일에서 최상위 속성값 전체를 꺼내 (엔티티, 최상위 속성)으로 잇는다.

def top(path: str) -> str:
    return path.split(".")[0].split("[")[0]


def top_chains() -> dict[tuple[str, str], list[dict]]:
    from . import snapshots
    from .diff import objects as objs_of

    prs = {json.loads(p.read_text())["number"]: json.loads(p.read_text()) for p in Path("raw/prs").glob("*.json")}
    cache: dict[tuple[str, str], dict] = {}

    def obj(sha: str, file: str, uid: str):
        k = (sha, file)
        if k not in cache:
            try:
                cache[k] = {f"{t}:{i}": o for (t, i), (o, _) in objs_of(snapshots.load(sha, file), file).items()}
            except (OSError, ValueError):
                cache[k] = {}
        return cache[k].get(uid)

    seen: dict[tuple, dict] = {}
    for c in prepare.read(CHANGES):
        if c["cosmetic"] or c["inherited_from"] or c["path"] == "":
            continue
        uid, t = f"{family(c['kind'])}:{c['entity']}", top(c["path"])
        key = (uid, t, c["pr"])
        if key in seen:
            continue
        before, after = snapshots.before_after(prs[c["pr"]])
        a, b = obj(before, c["file"], uid), obj(after, c["file"], uid)
        seen[key] = {"pr": c["pr"], "merged_at": c["merged_at"], "path": t, "op": "modified",
                     "old": _norm(get(a, t)) if a else None, "new": _norm(get(b, t)) if b else None}
    out: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for (uid, t, _), r in seen.items():
        out[(uid, t)].append(r)
    for v in out.values():
        v.sort(key=lambda r: (r["merged_at"], r["pr"]))
    return out


def check_top(start: str = MASTER_START, end: str = MASTER_END) -> dict:
    S, E = snapshot(start), snapshot(end)
    stat = defaultdict(lambda: [0, 0])
    for (uid, t), cs in top_chains().items():
        s_ok = _snap_has(S, uid, t, cs[0]["old"])
        e_ok = _snap_has(E, uid, t, cs[-1]["new"])
        links = [cs[k]["old"] == cs[k - 1]["new"] for k in range(1, len(cs))]
        for name, ok in (("start", s_ok), ("end", e_ok), ("whole_chain", s_ok and e_ok and all(links))):
            stat[name][0] += ok
            stat[name][1] += 1
        for ok in links:
            stat["link"][0] += ok
            stat["link"][1] += 1
        if len(cs) > 1:
            stat["multi_chain"][0] += all(links)
            stat["multi_chain"][1] += 1
    return {k: {"ok": a, "n": b, "rate": round(a / b, 3)} for k, (a, b) in sorted(stat.items())}
