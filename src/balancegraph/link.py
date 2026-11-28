"""토론에 나온 엔티티 표현을 CDDA id에 잇는다.

색인은 0.H와 0.I 스냅샷 전체(맵 생성 제외)의 id와 게임 속 이름이다. PR이 무엇을 바꿨는지(정답)는 쓰지 않는다.
1) id 그대로 2) 이름 그대로(정규화 후) 3) 같은 단어를 가진 후보 가운데 글자 유사도 0.88 이상.
"""

from __future__ import annotations

import json
import os
import re
from collections import defaultdict
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

INDEX = Path("runs/name_index.json")

# 채점 결과 파일 이름에 남긴다. v1: 정규화+유사도만, v2: 괄호·종류 설명 제거,
# v3: v2 + 쉼표·and 목록 나누기 + 이름 임베딩(bge-m3) 최근접. BG_LINK=v3로 고른다
LINK_VERSION = os.environ.get("BG_LINK", "v2")
_DROP = re.compile(r"^(a |an |the |pairs? of |set of )")
_WORD = re.compile(r"[a-z0-9]+")


def norm(s: str) -> str:
    s = s.lower().replace("_", " ").replace("-", " ").strip(" `'\".")
    s = _DROP.sub("", s)
    s = " ".join(_WORD.findall(s))
    return s[:-1] if s.endswith("s") and not s.endswith("ss") else s


def build_index() -> dict[str, list[str]]:
    """정규화한 이름·id → id 목록. prepare가 만든 entities 표에서 만든다."""
    from .prepare import read

    idx: dict[str, set[str]] = defaultdict(set)
    for e in read("entities.jsonl"):
        idx[norm(e["id"])].add(e["id"])
        for n in e["names"]:
            idx[norm(n)].add(e["id"])
    out = {k: sorted(v) for k, v in idx.items() if k}
    INDEX.parent.mkdir(exist_ok=True)
    INDEX.write_text(json.dumps(out))
    return out


@lru_cache(1)
def index() -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    idx = json.loads(INDEX.read_text()) if INDEX.exists() else build_index()
    by_word: dict[str, list[str]] = defaultdict(list)
    for k in idx:
        for w in set(k.split()):
            by_word[w].append(k)
    return idx, by_word


_PAREN = re.compile(r"\([^)]*\)")
# v2: 모델이 엔티티 뒤에 붙이는 종류 설명. v1에서 "plow vehicle part"가 이어지지 않았다
_SUFFIX = re.compile(r"\s+(vehicle parts?|parts?|recipes?|items?|mutations?|monsters?|traits?|bionics?|"
                     r"materials?|ammo|crafting recipes?|item group|itemgroup|cbm)$", re.I)


def clean(mention: str) -> str:
    m = _PAREN.sub(" ", mention).strip(" `'\"")
    prev = None
    while prev != m:
        prev, m = m, _SUFFIX.sub("", m).strip()
    return m


def link(mention: str) -> list[str]:
    return link3(mention) if LINK_VERSION == "v3" else link2(mention)


def link2(mention: str) -> list[str]:
    """v2: 괄호와 종류 설명을 떼고, 이름이 정확히 맞지 않을 때만 유사도(0.88)를 쓴다."""
    idx, by_word = index()
    raw = clean(mention)
    if raw in idx.get(norm(raw), []):  # id를 그대로 쓴 경우
        return [raw]
    m = norm(raw)
    if not m:
        return []
    if m in idx:
        return idx[m]
    words = m.split()
    # 가장 드문 단어 둘로 후보를 좁힌다
    cands = sorted({c for w in sorted(words, key=lambda w: len(by_word.get(w, [])))[:2]
                    for c in by_word.get(w, [])[:3000]})
    best, score = None, 0.0
    for c in cands:
        r = SequenceMatcher(None, m, c).ratio()
        if r > score:
            best, score = c, r
    return idx[best] if best and score >= 0.88 else []


def mentioned(text: str, entity: str) -> bool:
    """토론 글에 엔티티 id나 이름이 그대로 나오는가(텍스트만으로 찾을 수 있는 상한 진단용)."""
    _idx, _ = index()
    t = " " + norm(text.replace("\n", " ")) + " "
    keys = [norm(entity)] + [k for k, ids in _names_of().get(entity, [])]
    return any(k and f" {k} " in t for k in keys)


@lru_cache(1)
def _names_of() -> dict[str, list[tuple[str, list[str]]]]:
    idx, _ = index()
    rev: dict[str, list] = defaultdict(list)
    for k, ids in idx.items():
        for i in ids:
            rev[i].append((k, ids))
    return rev


# ---- v3 ----
EMB = Path("runs/link_cache/names_bge-m3.npy")
SIM = float(os.environ.get("BG_LINK_SIM", "0.85"))  # dev 40건에서 고른 문턱(id 단위 F1)
_SPLIT = re.compile(r"\s*(?:,|;|/|\band\b|\bor\b|&)\s*", re.I)
_ALL = re.compile(r"^(all|every|each|most|some|other|various|several|many)\s+", re.I)


@lru_cache(1)
def _emb():
    """색인 열쇠(정규화한 id·이름) 전체를 bge-m3로 임베딩. 정답은 보지 않는다(스냅샷 전체)."""
    import numpy as np
    from sentence_transformers import SentenceTransformer

    idx, _ = index()
    keys = sorted(idx)
    m = SentenceTransformer("BAAI/bge-m3")
    if EMB.exists() and len(np.load(EMB)) == len(keys):
        v = np.load(EMB)
    else:
        v = m.encode(keys, batch_size=128, normalize_embeddings=True, show_progress_bar=True).astype(np.float16)
        EMB.parent.mkdir(parents=True, exist_ok=True)
        np.save(EMB, v)
    return m, keys, v


@lru_cache(20000)
def _nearest(m: str) -> tuple[str, float]:
    import numpy as np

    model, keys, v = _emb()
    q = model.encode([m], normalize_embeddings=True)[0].astype(np.float16)
    sims = v @ q
    i = int(np.argmax(sims))
    return keys[i], float(sims[i])


def link3(mention: str) -> list[str]:
    """v3: 목록이면 나눠서 각각 잇고, v2로 안 이어지는 조각만 임베딩 최근접(유사도 SIM 이상)으로 잇는다."""
    idx, _ = index()
    whole = link2(mention)
    if whole:  # 이름 안에 and가 든 엔티티("salt and pepper")를 먼저 지킨다
        return whole
    parts = [_ALL.sub("", x).strip() for x in _SPLIT.split(clean(mention))]
    parts = [x for x in parts if x] or [mention]
    out: list[str] = []
    for part in parts:
        ids = link2(part)
        if not ids and norm(part):
            k, sim = _nearest(norm(part))
            ids = idx[k] if sim >= SIM else []
        out += [i for i in ids if i not in out]
    return out

