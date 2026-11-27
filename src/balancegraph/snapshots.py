"""PR마다 바뀐 JSON 파일의 머지 전·후 전체 내용을 받는다.

PR patch는 바뀐 줄 근처만 보여 줘서 어느 객체의 어느 속성인지 알 수 없을 때가 많다.
그래서 머지 커밋과 그 첫 부모에서 파일 전체를 받아 객체 단위로 비교한다(diff.py).
raw/files/<커밋>/<경로>에 캐시한다. raw/는 커밋하지 않는다.
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .fetch import REPO, RAW, _client, _get

FILES = RAW / "files"
SKIP_DIRS = ("data/json/mapgen", "data/json/mapgen_palettes", "data/json/overmap")


def wanted(path: str) -> bool:
    return path.startswith("data/json/") and not path.startswith(SKIP_DIRS)


def _parent(c, sha: str) -> str:
    cache = RAW / "parents.json"
    parents = json.loads(cache.read_text()) if cache.exists() else {}
    if sha not in parents:
        parents[sha] = _get(c, f"/repos/{REPO}/commits/{sha}").json()["parents"][0]["sha"]
        cache.write_text(json.dumps(parents))
    return parents[sha]


def _file(c, sha: str, path: str) -> None:
    dest = FILES / sha / path
    if dest.exists():
        return
    r = c.get(f"/repos/{REPO}/contents/{path}", params={"ref": sha},
              headers={"Accept": "application/vnd.github.raw"})
    dest.parent.mkdir(parents=True, exist_ok=True)
    if r.status_code == 404:  # 이 커밋에 없는 파일(추가·삭제)
        dest.write_text("")
        return
    r.raise_for_status()
    dest.write_bytes(r.content)


def fetch_all() -> None:
    prs = [json.loads(p.read_text()) for p in sorted((RAW / "prs").glob("*.json"))]
    with _client() as c:
        jobs = []
        for i, pr in enumerate(prs):
            after = pr["merge_commit_sha"]
            before = _parent(c, after)
            pr_paths = [f["filename"] for f in pr["files"] if wanted(f["filename"])]
            jobs += [(s, p) for p in pr_paths for s in (before, after)]
            if i % 50 == 0:
                print(f"부모 커밋 {i}/{len(prs)}")
        print(f"파일 {len(jobs)}개")
        with ThreadPoolExecutor(8) as ex:
            for k, _ in enumerate(ex.map(lambda j: _file(c, *j), jobs)):
                if k % 200 == 0:
                    print(f"  {k}/{len(jobs)}")


def before_after(pr: dict) -> tuple[str, str]:
    parents = json.loads((RAW / "parents.json").read_text())
    return parents[pr["merge_commit_sha"]], pr["merge_commit_sha"]


def load(sha: str, path: str):
    text = (FILES / sha / path).read_text()
    return json.loads(text) if text.strip() else []
