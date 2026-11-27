"""CDDA 밸런스 PR과 버전별 게임 JSON을 받아 raw/ 아래에 둔다.

raw/는 .gitignore에 있다. PR 토론 원문은 작성자에게 권리가 있어 저장소에 올리지 않고,
누구든 이 스크립트로 같은 자료를 다시 받을 수 있게 한다.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import httpx

REPO = "CleverRaven/Cataclysm-DDA"
API = "https://api.github.com"
RAW = Path("raw")

# 0.H(2024-01-21)와 0.I(2026-06-06) 사이에 합쳐진, 코어(모드 제외) 밸런스 JSON PR
DEFAULT_QUERY = (
    f'repo:{REPO} is:pr is:merged label:"Game: Balance" label:[JSON] '
    "merged:2024-01-22..2026-06-06 -label:Mods"
)
VERSIONS = ["0.H", "0.I"]


def _token() -> str:
    tok = os.environ.get("GITHUB_TOKEN")
    if tok:
        return tok
    # 로그인된 gh의 토큰을 쓴다. 값은 출력하지 않는다
    return subprocess.run(
        ["gh", "auth", "token"], capture_output=True, text=True, check=True
    ).stdout.strip()


def _client() -> httpx.Client:
    return httpx.Client(
        base_url=API,
        headers={
            "Authorization": f"Bearer {_token()}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "balancegraph-research",
        },
        timeout=30,
    )


def _get(c: httpx.Client, url: str, params: dict | None = None) -> httpx.Response:
    for attempt in range(5):
        r = c.get(url, params=params)
        if r.status_code in (403, 429) and "rate limit" in r.text.lower():
            reset = int(r.headers.get("x-ratelimit-reset", time.time() + 60))
            time.sleep(max(5, reset - time.time() + 2))
            continue
        if r.status_code >= 500:
            time.sleep(2**attempt)
            continue
        r.raise_for_status()
        return r
    r.raise_for_status()
    return r


def _paged(c: httpx.Client, url: str) -> list[dict]:
    out: list[dict] = []
    page = 1
    while True:
        items = _get(c, url, {"per_page": 100, "page": page}).json()
        out.extend(items)
        if len(items) < 100:
            return out
        page += 1


def list_prs(c: httpx.Client, query: str = DEFAULT_QUERY) -> list[int]:
    nums: list[int] = []
    for page in range(1, 11):  # 검색 API는 최대 1000건
        data = _get(c, "/search/issues", {"q": query, "per_page": 100, "page": page}).json()
        nums.extend(i["number"] for i in data["items"])
        if len(data["items"]) < 100:
            break
        time.sleep(2)  # 검색 API는 분당 30회
    return sorted(set(nums))


def _login(x: dict) -> str:
    # 탈퇴한 계정은 user가 null로 온다
    return (x.get("user") or {}).get("login") or "ghost"


def fetch_pr(c: httpx.Client, n: int) -> dict:
    pr = _get(c, f"/repos/{REPO}/pulls/{n}").json()
    files = _paged(c, f"/repos/{REPO}/pulls/{n}/files")
    comments = _paged(c, f"/repos/{REPO}/issues/{n}/comments")
    reviews = _paged(c, f"/repos/{REPO}/pulls/{n}/comments")
    return {
        "number": n,
        "title": pr["title"],
        "body": pr.get("body") or "",
        "author": _login(pr),
        "merged_at": pr["merged_at"],
        "merge_commit_sha": pr["merge_commit_sha"],
        "labels": [lb["name"] for lb in pr["labels"]],
        "files": [
            {
                "filename": f["filename"],
                "status": f["status"],
                "patch": f.get("patch"),  # 아주 큰 diff는 GitHub가 생략한다
            }
            for f in files
            if f["filename"].startswith("data/json/")
        ],
        "comments": [
            {"author": _login(x), "body": x.get("body") or "", "at": x["created_at"]}
            for x in comments
        ],
        "review_comments": [
            {
                "author": _login(x),
                "body": x.get("body") or "",
                "path": x.get("path"),
                "at": x["created_at"],
            }
            for x in reviews
        ],
    }


def fetch_prs(limit: int | None = None) -> None:
    out = RAW / "prs"
    out.mkdir(parents=True, exist_ok=True)
    with _client() as c:
        nums = list_prs(c)
        (RAW / "pr_list.json").write_text(json.dumps(nums))
        print(f"PR {len(nums)}건")
        for i, n in enumerate(nums[:limit] if limit else nums):
            path = out / f"{n}.json"
            if path.exists():
                continue
            path.write_text(json.dumps(fetch_pr(c, n), ensure_ascii=False))
            if i % 25 == 0:
                print(f"  {i}/{len(nums)} #{n}")


def fetch_versions() -> None:
    """버전 태그마다 data/json만 받아 raw/versions/<태그>/에 둔다."""
    for tag in VERSIONS:
        dest = RAW / "versions" / tag
        if (dest / "data" / "json").exists():
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                "git", "clone", "--quiet", "--depth", "1", "--branch", tag,
                "--filter=blob:none", "--sparse",
                f"https://github.com/{REPO}.git", str(dest),
            ],
            check=True,
        )
        subprocess.run(["git", "-C", str(dest), "sparse-checkout", "set", "data/json"], check=True)
        print(f"{tag} 받음")
