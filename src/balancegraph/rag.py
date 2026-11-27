"""0장 기준선: PR 글을 청크로 잘라 벡터 검색만 한다. 그래프는 쓰지 않는다.

- 청크: PR 본문은 절(Summary, Purpose …) 단위, 댓글은 사람 댓글만(봇 제외) 이어 붙여 자른다.
  한 청크 최대 1,800자, 넘으면 200자 겹치게 자른다. 청크 앞에 "PR #번호: 제목"을 붙인다.
- 임베딩: 로컬 Ollama의 bge-m3(1024차원, 비용 없음). 코사인 유사도.
- 색인: runs/rag/<모델>/chunks.jsonl, vectors.npy(원본 글이 들어 있어 커밋하지 않는다).
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import numpy as np

from . import prepare

OLLAMA = "http://localhost:11434/api/embed"
MAX_CHARS, OVERLAP = 1800, 200
SECTION_ORDER = ("preamble", "summary", "purpose", "solution", "alternatives", "testing", "additional", "other")


def _split(text: str) -> list[str]:
    if len(text) <= MAX_CHARS:
        return [text]
    out, i = [], 0
    while i < len(text):
        out.append(text[i:i + MAX_CHARS])
        i += MAX_CHARS - OVERLAP
    return out


def chunks() -> list[dict]:
    comments: dict[int, list[dict]] = {}
    for c in prepare.read("comments.jsonl"):
        if not c["is_bot"] and c["body"]:
            comments.setdefault(c["pr"], []).append(c)
    out = []
    for p in prepare.read("prs.jsonl"):
        head = f"PR #{p['pr']}: {p['title']}"
        for key in SECTION_ORDER:
            text = p["sections"].get(key, "").strip()
            if not text or (key == "testing" and len(text) < 40):
                continue
            for k, piece in enumerate(_split(text)):
                out.append({"pr": p["pr"], "part": f"body:{key}:{k}", "text": f"{head}\n[{key}]\n{piece}"})
        buf, n = "", 0
        for c in comments.get(p["pr"], []):  # 짧은 댓글은 이어 붙인다
            line = f"[{c['kind']} {c['at'][:10]}] {c['body']}\n"
            if buf and len(buf) + len(line) > MAX_CHARS:
                out.append({"pr": p["pr"], "part": f"comments:{n}", "text": f"{head}\n{buf}"})
                buf, n = "", n + 1
            buf += line
            if len(buf) > MAX_CHARS:
                for piece in _split(buf):
                    out.append({"pr": p["pr"], "part": f"comments:{n}", "text": f"{head}\n{piece}"})
                    n += 1
                buf = ""
        if buf:
            out.append({"pr": p["pr"], "part": f"comments:{n}", "text": f"{head}\n{buf}"})
    return out


def embed(texts: list[str], model: str = "bge-m3", batch: int = 32) -> np.ndarray:
    vecs = []
    with httpx.Client(timeout=300) as c:
        for i in range(0, len(texts), batch):
            r = c.post(OLLAMA, json={"model": model, "input": texts[i:i + batch]})
            r.raise_for_status()
            vecs += r.json()["embeddings"]
    v = np.asarray(vecs, dtype=np.float32)
    return v / np.linalg.norm(v, axis=1, keepdims=True)


def build(model: str = "bge-m3") -> dict:
    d = Path("runs/rag") / model
    d.mkdir(parents=True, exist_ok=True)
    cs = chunks()
    v = embed([c["text"] for c in cs], model)
    np.save(d / "vectors.npy", v)
    (d / "chunks.jsonl").write_text("\n".join(json.dumps(c, ensure_ascii=False) for c in cs))
    lens = sorted(len(c["text"]) for c in cs)
    return {"chunks": len(cs), "prs": len({c["pr"] for c in cs}), "dim": int(v.shape[1]),
            "chars_median": lens[len(lens) // 2], "chars_max": lens[-1]}


class Index:
    def __init__(self, model: str = "bge-m3"):
        d = Path("runs/rag") / model
        self.model = model
        self.vectors = np.load(d / "vectors.npy")
        self.chunks = [json.loads(line) for line in (d / "chunks.jsonl").open()]

    def search(self, queries: list[str], k: int = 10) -> list[list[tuple[float, dict]]]:
        q = embed(queries, self.model)
        sims = q @ self.vectors.T
        out = []
        for row in sims:
            top = np.argsort(-row)[:k]
            out.append([(float(row[i]), self.chunks[i]) for i in top])
        return out
