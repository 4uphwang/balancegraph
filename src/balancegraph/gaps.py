"""3장: 시간 사슬의 끝(0.I)이 안 맞는 경우, 그 사이에 누가 값을 바꿨는지 표본으로 따라간다. LLM을 쓰지 않는다.

표본 사슬마다 그 파일을 바꾼 master 커밋을 시간순으로 받아(GitHub commits API), 커밋마다 파일을 열어 그 값이 바뀐 커밋만 남긴다.
커밋 메시지의 (#번호)로 PR을 찾아, 우리 수집 집합(밸런스 라벨 348건)에 있는지와 라벨을 본다.
받은 파일은 raw/gaps/ 아래에 둔다(원문이라 커밋하지 않는다).
"""

from __future__ import annotations

import json
import random
import re
from collections import Counter
from pathlib import Path

from . import prepare, timeline
from .diff import objects
from .fetch import REPO, _client, _get

CACHE = Path("raw/gaps")
MASTER_END_DATE = "2026-06-06T23:42:58Z"  # master-2026-06-06 커밋 시각(UTC)
H_BASE_DATE = "2024-01-04T19:53:16Z"  # 0.H 안정판이 master에서 갈라진 커밋(merge base) 시각
_PR = re.compile(r"\(#(\d+)\)|Merge pull request #(\d+)")


def _cached(c, key: str, url: str, params: dict | None = None, raw: bool = False):
    p = CACHE / key
    if p.exists():
        return json.loads(p.read_text())
    r = _get(c, url, params)
    data = r.json() if not raw else _decode(r.json())
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False))
    return data


def _decode(js: dict):
    import base64
    if js.get("encoding") == "base64" and js.get("content"):
        try:
            return json.loads(base64.b64decode(js["content"]))
        except ValueError:
            return None
    return None


def _value(data, uid: str, path: str):
    if data is None:
        return timeline.MISSING
    fam, eid = uid.split(":", 1)
    found = objects(data, "").get((fam, eid))
    if not found:
        return None if path else None
    if path == "":
        return True
    return timeline._norm(timeline.get(found[0], path))


def _commits(c, file: str, since: str, until: str) -> list[dict]:
    safe = file.replace("/", "__")
    p = CACHE / f"commits/{safe}__{since[:10]}__{until[:10]}.json"
    if p.exists():
        return json.loads(p.read_text())
    out, page = [], 1
    while True:
        items = _get(c, f"/repos/{REPO}/commits", {"path": file, "sha": "master", "since": since, "until": until,
                                                   "per_page": 100, "page": page}).json()
        out += [{"sha": x["sha"], "date": x["commit"]["committer"]["date"], "message": x["commit"]["message"]}
                for x in items]
        if len(items) < 100:
            break
        page += 1
    out.sort(key=lambda x: x["date"])
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, ensure_ascii=False))
    return out


def trace(c, uid: str, path: str, file: str, since: str, until: str, start, end, skip=frozenset()) -> tuple[list[dict], int]:
    """since~until 사이 file을 바꾼 커밋 가운데 그 값을 바꾼 커밋을 반씩 나눠 찾는다.
    start: since 시점 값, end: until 시점 값. 양 끝 값이 같은 구간은 바뀌지 않았다고 본다(A→B→A는 놓친다)."""
    safe = file.replace("/", "__")
    commits = [x for x in _commits(c, file, since, until) if x["sha"] not in skip]  # 우리 PR 자신은 뺀다
    vals: dict[int, object] = {}

    def v(i: int):
        if i < 0:
            return start
        if i not in vals:
            data = _cached(c, f"files/{commits[i]['sha']}/{safe}", f"/repos/{REPO}/contents/{file}",
                           {"ref": commits[i]["sha"]}, raw=True)
            vals[i] = _value(data, uid, path)
        return vals[i]

    hits: list[int] = []

    def split(lo: int, hi: int):  # lo 뒤 ~ hi까지(lo는 -1일 수 있다)
        if hi <= lo or v(lo) == v(hi):
            return
        if hi == lo + 1:
            hits.append(hi)
            return
        mid = (lo + hi) // 2
        split(lo, mid)
        split(mid, hi)

    if commits:
        split(-1, len(commits) - 1)
    out = []
    for i in hits:
        cm = commits[i]
        m = _PR.search(cm["message"])
        out.append({"sha": cm["sha"][:10], "sha_full": cm["sha"], "date": cm["date"], "msg": cm["message"].split("\n")[0][:100],
                    "pr": int(m.group(1) or m.group(2)) if m else None,
                    "file_missing": v(i) is timeline.MISSING})
    last = v(len(commits) - 1) if commits else start
    return out, int(last == end or last is timeline.MISSING)


def labels(c, pr: int) -> list[str]:
    js = _cached(c, f"issues/{pr}.json", f"/repos/{REPO}/issues/{pr}")
    return [x["name"] for x in js.get("labels", [])]


def sample(side: str = "end", n: int = 30, seed: int = 20261127) -> dict:
    """side=start: 0.H가 갈라진 master 커밋 ~ 첫 PR 직전, side=end: 마지막 PR ~ 2026-06-06 master. 속성 사슬만 본다."""
    S, E = timeline.snapshot(timeline.MASTER_START), timeline.snapshot(timeline.MASTER_END)
    ours = {p["pr"] for p in prepare.read("prs.jsonl")}
    sha = {n_: json.loads((Path("raw/prs") / f"{n_}.json").read_text())["merge_commit_sha"] for n_ in ours}
    bad = []
    for (uid, path), cs in sorted(timeline.chains().items()):
        if path == "":
            continue
        if side == "end" and not timeline._snap_has(E, uid, path, cs[-1]["new"]):
            bad.append((uid, path, cs))
        if side == "start" and not timeline._snap_has(S, uid, path, cs[0]["old"]):
            bad.append((uid, path, cs))
    random.Random(seed).shuffle(bad)
    first = lambda snap, uid, path: next((timeline._norm(timeline.get(o, path)) for o in snap.get(uid, [])), None)
    rows = []
    with _client() as c:
        for uid, path, cs in bad[:n]:
            if side == "end":
                since, until, f = cs[-1]["merged_at"], MASTER_END_DATE, cs[-1]["file"]
                a, b = cs[-1]["new"], first(E, uid, path)
            else:
                since, until, f = H_BASE_DATE, cs[0]["merged_at"], cs[0]["file"]
                a, b = first(S, uid, path), cs[0]["old"]
            skip = {sha[x["pr"]] for x in cs}
            for x in {x["pr"] for x in cs}:  # 머지 방식이 merge commit이면 PR 브랜치 커밋도 master 이력에 들어온다
                skip |= {y["sha"] for y in _cached(c, f"pr_commits/{x}.json", f"/repos/{REPO}/pulls/{x}/commits",
                                                   {"per_page": 100})}
            hits, reached = trace(c, uid, path, f, since, until, a, b, skip=skip)
            for h in hits:
                if not h["pr"]:  # PR 브랜치 안의 커밋이면 그 커밋을 머지한 PR을 찾는다
                    js = _cached(c, f"pulls_of/{h['sha_full']}.json", f"/repos/{REPO}/commits/{h['sha_full']}/pulls")
                    merged = [x["number"] for x in js if x.get("merged_at")]
                    h["pr"] = merged[0] if merged else None
                    h["via_commit"] = True
                h.pop("sha_full", None)
                if h["pr"]:
                    h["in_set"] = h["pr"] in ours
                    h["labels"] = labels(c, h["pr"])
            hits = [h for h in hits if h["pr"] not in {x["pr"] for x in cs}]
            rows.append({"entity": uid, "path": path, "prs": [x["pr"] for x in cs], "reached": bool(reached),
                         "found": hits})
    prs = {h["pr"]: h for r in rows for h in r["found"] if h["pr"]}
    lab = Counter()
    for h in prs.values():
        ls = set(h["labels"])
        lab["in_our_set" if h["in_set"] else
            "balance_label_but_excluded" if "Game: Balance" in ls else "no_balance_label"] += 1
    return {"side": side, "sampled": len(rows), "of": len(bad),
            "explained": sum(bool(r["found"]) and r["reached"] for r in rows),
            "file_moved_or_deleted": sum(any(h["file_missing"] for h in r["found"]) for r in rows),
            "not_found": sum(not r["found"] for r in rows),
            "outside_prs": len(prs), "outside_pr_kind": dict(lab),
            "top_labels": Counter(x for h in prs.values() for x in h["labels"]).most_common(12),
            "rows": rows}
