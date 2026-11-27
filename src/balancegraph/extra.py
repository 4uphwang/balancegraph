"""3장 보강: Balance 라벨이 없는 "audit" PR을 더하면 시간 지식이 얼마나 채워지나. LLM을 쓰지 않는다.

3장 표본 추적에서 사슬이 끊긴 곳의 82%는 Balance 라벨이 없는 PR이 같은 값을 바꾼 경우였다(예: "Firearm primer making audit").
같은 기간·같은 조건(코어 JSON, 모드 제외)에서 제목에 audit이 있고 Balance 라벨이 없는 PR을 받아 diff만 뽑고,
본 정답과 합친 사슬로 3장 확인을 다시 한다. 본 정답(348 PR)과 2·4장 숫자는 바꾸지 않는다.
원본은 raw/prs_extra/, raw/files/에 둔다(커밋하지 않음). 결과는 runs/processed/changes_extra.jsonl, reports/timeline_extra.json.
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from . import diff, prepare, snapshots, timeline
from .fetch import REPO, RAW, _client, _get, fetch_pr

QUERY = (f'repo:{REPO} is:pr is:merged label:"[JSON]" merged:2024-01-22..2026-06-06 -label:Mods '
         '-label:"Game: Balance" audit in:title')
OUT = RAW / "prs_extra"


def fetch() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    with _client() as c:
        nums = []
        for page in range(1, 11):
            items = _get(c, "/search/issues", {"q": QUERY, "per_page": 100, "page": page}).json()["items"]
            nums += [x["number"] for x in items]
            if len(items) < 100:
                break
        for n in nums:
            p = OUT / f"{n}.json"
            if not p.exists():
                p.write_text(json.dumps(fetch_pr(c, n), ensure_ascii=False))
        for p in sorted(OUT.glob("*.json")):
            pr = json.loads(p.read_text())
            after = pr["merge_commit_sha"]
            before = snapshots._parent(c, after)
            for f in pr["files"]:
                if snapshots.wanted(f["filename"]):
                    for sha in (before, after):
                        snapshots._file(c, sha, f["filename"])
    return len(nums)


def changes() -> list[dict]:
    rows = []
    diff.KEYED = timeline.CHANGES != "changes.jsonl"  # 본 정답 사슬과 같은 경로 규칙
    for p in sorted(OUT.glob("*.json")):
        pr = json.loads(p.read_text())
        pr["files"] = [f for f in pr["files"] if snapshots.wanted(f["filename"])]
        for c in diff.pr_changes(pr):
            if c.cosmetic or diff.family(c.kind) in diff.SKIP_TYPES:
                continue
            rows.append({"pr": c.pr, "kind": c.kind, "entity": c.entity, "path": c.path, "op": c.op,
                         "old": c.old, "new": c.new, "file": c.file, "cosmetic": False, "inherited_from": None,
                         "merged_at": pr["merged_at"], "extra": True})
    (prepare.OUT / "changes_extra.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows))
    return rows


def check() -> dict:
    """본 정답만 / 본+audit으로 같은 확인(master 줄기 기준, 속성 사슬)을 한다. 사슬은 본 정답에 있는 (엔티티, 경로)만 본다."""
    extra = changes()
    base = timeline.chains()
    merged: dict[tuple, list[dict]] = defaultdict(list)
    for k, v in base.items():
        merged[k] = list(v)
    for c in extra:
        k = (f"{diff.family(c['kind'])}:{c['entity']}", c["path"])
        if k in base:
            merged[k].append(c)
    for v in merged.values():
        v.sort(key=lambda c: (c["merged_at"], c["pr"]))
    S, E = timeline.snapshot(timeline.MASTER_START), timeline.snapshot(timeline.MASTER_END)

    def rate(ch):
        st = defaultdict(lambda: [0, 0])
        for (uid, path), cs in ch.items():
            if path == "":
                continue
            s = timeline._snap_has(S, uid, path, cs[0]["old"])
            e = timeline._snap_has(E, uid, path, cs[-1]["new"])
            links = [cs[k]["old"] == cs[k - 1]["new"] for k in range(1, len(cs))]
            for name, ok in (("start", s), ("end", e), ("whole_chain", s and e and all(links))):
                st[name][0] += ok
                st[name][1] += 1
            for ok in links:
                st["link"][0] += ok
                st["link"][1] += 1
        return {k: {"ok": a, "n": b, "rate": round(a / b, 3)} for k, (a, b) in sorted(st.items())}

    touched = sum(1 for k in base if len(merged[k]) > len(base[k]))
    res = {"extra_prs": len(list(OUT.glob("*.json"))), "extra_changes": len(extra),
           "chains_touched_by_extra": touched, "base_only": rate(base), "base_plus_audit": rate(merged)}
    Path("reports/timeline_extra.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
    return res
