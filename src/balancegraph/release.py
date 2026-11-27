"""3장: PR이 어느 릴리스에 실렸나. "master에 머지됨"과 "릴리스에 들어감"은 다르다.

CDDA는 안정판을 master에서 갈라 따로 다듬는다. 0.H 태그는 2024-01-04에, 0.I 태그는 2025-07-08에 master에서 갈라진 브랜치에 있다.
그래서 수집 기간(2024-01-22 ~ 2026-06-06)에 머지된 PR이라도 0.I 갈라진 뒤라면, 백포트되지 않은 한 0.I에 없다.

판정(LLM 없음, GitHub compare API)
- ancestor: 머지 커밋이 0.I 태그의 조상이면 0.I에 들어 있다.
- 아니면 backport 여부를 내용으로 본다: 그 PR의 속성 변경 새 값이 0.I 스냅샷에 그대로 있는 비율.
결과는 runs/processed/releases.jsonl(PR 번호와 판정만)과 reports/release_membership.json.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from . import prepare, timeline
from .diff import family
from .fetch import REPO, _client, _get

CACHE = Path("raw/release")
I_BRANCH_POINT = "2025-07-08T16:37:06Z"


def _status(c, sha: str) -> str:
    p = CACHE / f"{sha}.json"
    if p.exists():
        return json.loads(p.read_text())["status"]
    js = _get(c, f"/repos/{REPO}/compare/{sha}...0.I").json()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"status": js["status"], "ahead_by": js["ahead_by"], "behind_by": js["behind_by"]}))
    return js["status"]


def survived(pr: int, snap_i: dict, rows: list[dict]) -> tuple[int, int]:
    """그 PR의 직접 속성 변경 가운데 새 값이 0.I에 그대로 있는 수."""
    xs = [r for r in rows if r["pr"] == pr]
    ok = sum(timeline._snap_has(snap_i, f"{family(r['kind'])}:{r['entity']}", r["path"], r["new"]) for r in xs)
    return ok, len(xs)


def build() -> dict:
    snap_i = timeline.snapshot("0.I")
    rows = [c for c in prepare.read("changes.jsonl") if not c["cosmetic"] and not c["inherited_from"] and c["path"]]
    out = []
    with _client() as c:
        for p in sorted(prepare.read("prs.jsonl"), key=lambda x: x["merged_at"]):
            raw = json.loads((Path("raw/prs") / f"{p['pr']}.json").read_text())
            st = _status(c, raw["merge_commit_sha"])
            ok, n = survived(p["pr"], snap_i, rows)
            anc = st in ("ahead", "identical")  # 0.I가 그 커밋보다 앞서 있다 = 조상
            if anc:
                rel = "0.I"
            elif n and ok / n >= 0.8:
                rel = "0.I_backport_likely"
            else:
                rel = "after_0.I"
            out.append({"pr": p["pr"], "merged_at": p["merged_at"], "ancestor_of_0.I": anc,
                        "survived": ok, "attr_changes": n, "release": rel})
    (prepare.OUT / "releases.jsonl").write_text("\n".join(json.dumps(r) for r in out))
    after_bp = [r for r in out if r["merged_at"] > I_BRANCH_POINT]
    before_bp = [r for r in out if r["merged_at"] <= I_BRANCH_POINT]

    def surv(rs):
        a, b = sum(r["survived"] for r in rs), sum(r["attr_changes"] for r in rs)
        return {"changes": b, "survived": a, "rate": round(a / b, 3) if b else None}

    res = {
        "prs": len(out),
        "release": dict(Counter(r["release"] for r in out)),
        "merged_before_0I_branch": {"prs": len(before_bp), "ancestor": sum(r["ancestor_of_0.I"] for r in before_bp),
                                    "value_in_0I": surv(before_bp)},
        "merged_after_0I_branch": {"prs": len(after_bp), "ancestor": sum(r["ancestor_of_0.I"] for r in after_bp),
                                   "value_in_0I": surv(after_bp)},
        "note": "value_in_0I: 그 PR이 바꾼 속성의 새 값이 0.I 스냅샷에 그대로 있는 비율. 뒤의 PR이 다시 바꾸면 낮아진다.",
    }
    Path("reports/release_membership.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
    return res
