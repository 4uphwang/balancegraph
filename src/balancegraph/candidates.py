"""추출 v3c: 토론 글에서 후보 엔티티를 뽑아 프롬프트에 붙인다. 정답(diff)은 보지 않는다(스냅샷 전체 이름 색인만).

세 갈래를 합친다(dev 40건에서 후보 재현율 0.348, PR당 id 약 158개).
1) 글자 일치: 글의 1~4 낱말 묶음이 이름·id 열쇠와 같으면(열쇠 하나가 가리키는 id 5개 이하).
2) 문장 임베딩: 문장마다 bge-m3로 가장 가까운 이름 열쇠 5개. 1)과 합쳐 열쇠 80개까지.
3) 형제: 글에 나온 id 낱말(5자 이상)을 id에 담은 엔티티가 2~10개면 모두("acidchitin" → acidchitin_armor_* 등).
"""

from __future__ import annotations

import re
from collections import Counter
from functools import lru_cache

from . import link, prepare

_STOP = {"this", "that", "with", "from", "have", "been", "were", "they", "more", "than", "also", "make", "which", "would",
         "should", "there", "their", "these", "what", "when", "only", "into", "like", "just", "some", "about", "other",
         "item", "items", "armor", "made"}


@lru_cache(1)
def _meta() -> tuple[dict[str, tuple[str, str]], list[str], set[str]]:
    meta = {e["id"]: (e["type"], e["names"][0] if e["names"] else "") for e in prepare.read("entities.jsonl")}
    idx, _ = link.index()
    words = {x for k in idx for x in k.split()}
    return meta, sorted({i for v in idx.values() for i in v}), words


def candidates(text: str, per: int = 5, cap: int = 80, sib: int = 10) -> list[str]:
    import numpy as np

    idx, _ = link.index()
    meta, allids, words = _meta()
    ws = link.norm(text.replace("\n", " ")).split()
    keys = []
    for n in (4, 3, 2, 1):
        for i in range(len(ws) - n + 1):
            k = " ".join(ws[i:i + n])
            if k in idx and len(idx[k]) <= 5 and (n > 1 or len(k) > 3):
                keys.append(k)
    model, ek, V = link._emb()
    sents = [s for s in re.split(r"(?<=[.!?\n])\s+|\n", text) if 15 < len(s) < 400][:150]
    sc: Counter = Counter()
    if sents:
        S = model.encode(sents, batch_size=64, normalize_embeddings=True).astype(np.float16) @ V.T
        for row in S:
            for j in np.argsort(-row)[:per]:
                sc[ek[j]] = max(sc[ek[j]], float(row[j]))
    keys = list(dict.fromkeys(keys))
    for k, _ in sc.most_common():
        if len(keys) >= cap:
            break
        if k not in keys:
            keys.append(k)
    out = list(dict.fromkeys(i for k in keys[:cap] for i in idx[k]))
    for w in sorted({w for w in re.findall(r"[a-z][a-z0-9_]{4,}", text.lower())} - _STOP):
        if w not in words:
            continue
        hits = [i for i in allids if w in i.lower()]
        if 1 < len(hits) <= sib:
            out += [i for i in hits if i not in out]
    return [i for i in out if i in meta]


def block(text: str) -> str:
    meta, _, _ = _meta()
    lines = [f"{i} | {meta[i][1]} | {meta[i][0]}" for i in candidates(text)]
    return "## Candidate entity ids from the game data (id | in-game name | type)\n" + "\n".join(lines)
