"""raw/를 표준 표로 가공해 runs/processed/에 둔다. 추출, 채점, RAG, 그래프 적재는 이 표만 읽는다.

표(JSONL, 한 줄에 한 행). 스키마는 docs/data.md.
- prs: PR 한 건. 본문은 템플릿 주석을 지우고 #### 절 단위로 나눈다.
- comments: 댓글·리뷰 댓글. 봇 댓글은 is_bot으로 표시하고 토론 글에서 뺀다(봇의 형식 제안에 JSON 코드가 들어 있어
  "diff를 보지 않는다"는 조건이 깨진다). 앞 댓글을 다시 인용한 줄(>)은 지운다. 사람 이름은 남기지 않는다.
- entities: 0.H·0.I 스냅샷의 엔티티(id, type, 이름, 있는 버전, copy-from 부모).
- inherits: copy-from 관계(버전별).
- snapshots/<버전>.jsonl: 버전별 엔티티 원본 객체(3장 시간 축용).
- changes: PR diff 정답(diff.py). 값은 원문과 표준 단위 값을 함께 둔다.
원본을 담고 있어 커밋하지 않는다.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

from . import diff
from .fetch import RAW, VERSIONS
from .units import parse

OUT = Path("runs/processed")
_TEMPLATE = re.compile(r"<!--.*?-->", re.S)
_SECTION = re.compile(r"^#### *(.+?)\s*$", re.M)
SECTION_KEYS = {
    "summary": "summary", "purpose of change": "purpose", "describe the solution": "solution",
    "describe alternatives you've considered": "alternatives", "testing": "testing",
    "additional context": "additional",
}
SKIP_PATHS = ("/mapgen", "/overmap")


def clean_text(s: str) -> str:
    s = _TEMPLATE.sub("", s or "").replace("\r\n", "\n").replace("\r", "\n")
    s = "\n".join(line for line in s.split("\n") if not line.lstrip().startswith(">"))
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def sections(body: str) -> dict[str, str]:
    parts = _SECTION.split(body)
    out = {"preamble": parts[0].strip()} if parts[0].strip() else {}
    for title, text in zip(parts[1::2], parts[2::2], strict=False):
        key = SECTION_KEYS.get(title.strip().lower(), "other")
        out[key] = (out.get(key, "") + "\n" + text.strip()).strip()
    return out


def summary_line(sec: dict[str, str]) -> str:
    m = re.search(r'"([^"]+)"', sec.get("summary", ""))
    return m.group(1) if m else sec.get("summary", "").split("\n")[0].strip()


def _write(name: str, rows) -> int:
    path = OUT / name
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with path.open("w") as w:
        for r in rows:
            w.write(json.dumps(r, ensure_ascii=False) + "\n")
            n += 1
    return n


def read(name: str) -> list[dict]:
    return [json.loads(line) for line in (OUT / name).open()]


def prs_and_comments() -> tuple[list[dict], list[dict]]:
    prs, comments = [], []
    for p in sorted((RAW / "prs").glob("*.json"), key=lambda p: int(p.stem)):
        pr = json.loads(p.read_text())
        body = clean_text(pr["body"])
        sec = sections(body)
        prs.append({
            "pr": pr["number"], "title": pr["title"], "merged_at": pr["merged_at"],
            "labels": pr["labels"], "summary": summary_line(sec), "sections": sec, "body": body,
            "files": [f["filename"] for f in pr["files"]],
        })
        raw = [("comment", c) for c in pr["comments"]] + [("review", c) for c in pr["review_comments"]]
        for i, (kind, c) in enumerate(sorted(raw, key=lambda x: x[1]["at"])):
            text = clean_text(c["body"])
            comments.append({
                "pr": pr["number"], "seq": i, "kind": kind, "at": c["at"],
                "is_bot": c["author"].endswith("[bot]"), "path": c.get("path"),
                "has_suggestion": "```suggestion" in text, "body": text,
            })
    return prs, comments


def entities() -> tuple[list[dict], list[dict], dict[str, list[dict]]]:
    ents: dict[str, dict] = {}
    inherits: list[dict] = []
    snaps: dict[str, list[dict]] = defaultdict(list)
    for ver in VERSIONS:
        root = RAW / "versions" / ver / "data" / "json"
        for p in sorted(root.rglob("*.json")):
            if any(s in p.as_posix() for s in SKIP_PATHS):
                continue
            try:
                data = json.loads(p.read_text())
            except json.JSONDecodeError:
                continue
            rel = p.relative_to(RAW / "versions" / ver).as_posix()
            objs = diff.objects(data, rel)
            for (t, eid), (o, f) in objs.items():
                key = f"{t}:{eid}"
                e = ents.setdefault(key, {"id": eid, "type": t, "names": [], "versions": [], "files": {},
                                          "copy_from": {}, "abstract": "abstract" in o})
                for n in _names(o):
                    if n not in e["names"]:
                        e["names"].append(n)
                e["versions"].append(ver)
                e["files"][ver] = f
                e.setdefault("raw_types", {})[ver] = o.get("type")  # 0.H의 ARMOR·GUN 같은 원래 종류
                if "copy-from" in o:
                    e["copy_from"][ver] = o["copy-from"]
                    inherits.append({"version": ver, "child": eid, "child_type": t, "parent": o["copy-from"]})
                snaps[ver].append({"id": eid, "type": t, "obj": o})
    return list(ents.values()), inherits, snaps


def _names(o: dict) -> list[str]:
    n = o.get("name")
    if isinstance(n, str):
        return [n]
    if isinstance(n, dict):
        return [v for k, v in n.items() if k in ("str", "str_sp", "str_pl") and isinstance(v, str)]
    return []


def direction(old, new, path: str, op: str) -> str:
    if path == "" or op != "modified":
        return op
    a, b = parse(old, path), parse(new, path)
    if not a or not b or a[1] != b[1]:
        return "changed"
    return "increase" if b[0] > a[0] else "decrease" if b[0] < a[0] else "changed"


def changes(inherits: list[dict], snaps: dict[str, list[dict]]) -> list[dict]:
    children: dict[str, list[str]] = defaultdict(list)
    for r in inherits:
        if r["version"] == "0.I":
            children[r["parent"]].append(r["child"])
    objs = {s["id"]: s["obj"] for s in snaps["0.I"] if "copy-from" in s["obj"]}
    rows = []
    for p in sorted((RAW / "prs").glob("*.json"), key=lambda p: int(p.stem)):
        pr = json.loads(p.read_text())
        ch = diff.pr_changes(pr)
        for c in ch + diff.inherited(ch, children, objs):
            d = asdict(c)
            d["attr"] = c.attr
            po, pn = parse(c.old, c.path), parse(c.new, c.path)
            d["old_std"], d["new_std"] = (po[0] if po else None), (pn[0] if pn else None)
            d["dim"] = (pn or po or (None, None))[1]
            d["direction"] = direction(c.old, c.new, c.path, c.op)
            d["format_only"] = bool(po and pn and po == pn and c.old != c.new)  # "65000 ml" → "65 L"
            d["cosmetic"] = d["cosmetic"] or d["format_only"]
            d["merged_at"] = pr["merged_at"]
            rows.append(d)
    return rows


def build_v2() -> dict:
    """3·4장 보강: 목록 원소를 내용 키로 부르는 변경 표(changes_v2.jsonl). 1·2장의 changes.jsonl은 그대로 둔다."""
    _, inherits, snaps = entities()
    diff.KEYED = True
    try:
        ch = changes(inherits, snaps)
    finally:
        diff.KEYED = False
    n = _write("changes_v2.jsonl", ch)
    keyed = sum("=" in c["path"] for c in ch if not c["cosmetic"] and not c["inherited_from"])
    return {"changes_v2": n, "direct_noncosmetic": sum(not c["cosmetic"] and not c["inherited_from"] for c in ch),
            "keyed_paths": keyed}


def build() -> dict:
    prs, comments = prs_and_comments()
    ents, inherits, snaps = entities()
    ch = changes(inherits, snaps)
    stats = {
        "prs": _write("prs.jsonl", prs),
        "comments": _write("comments.jsonl", comments),
        "comments_bot": sum(c["is_bot"] for c in comments),
        "entities": _write("entities.jsonl", ents),
        "inherits": _write("inherits.jsonl", inherits),
        "changes": _write("changes.jsonl", ch),
        "changes_direct_noncosmetic": sum(not c["cosmetic"] and not c["inherited_from"] for c in ch),
        "changes_with_std_value": sum(c["new_std"] is not None for c in ch),
        "changes_format_only": sum(c["format_only"] for c in ch),
    }
    for ver, rows in snaps.items():
        stats[f"snapshot_{ver}"] = _write(f"snapshots/{ver}.jsonl", rows)
    (OUT / "manifest.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1))
    return stats


def discussion(pr: dict, comments: list[dict], limit: int = 40000) -> str:
    """모델에게 줄 토론 글. 봇 댓글은 뺀다."""
    parts = [f"# PR #{pr['pr']}: {pr['title']}", "## Description", pr["body"]]
    human = [c for c in comments if not c["is_bot"]]
    for kind, title in (("comment", "## Comments"), ("review", "## Review comments")):
        cs = [c for c in human if c["kind"] == kind]
        if cs:
            parts.append(title)
            parts += [f"[{c['at'][:10]}] {c['body']}" for c in cs]
    return "\n\n".join(parts)[:limit]
