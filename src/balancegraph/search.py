"""0장 검색을 끝까지 올려 보기. "이 변경을 한 PR"을 1위로 찾는가(hit@1). API 비용 없음(로컬 모델만).

갈래 두 개를 따로 보고한다.
- 글만(text): PR 토론 글 조각만 쓴다. 벡터(bge-m3), BM25, 두 순위의 RRF, 재정렬(bge-reranker-v2-m3 cross-encoder).
- 그래프(graph): 질문 속 엔티티를 그래프의 엔티티로 잇고, 그 엔티티를 실제로 바꾼 PR을 후보로 좁힌 뒤 글 점수로 줄 세운다.
  변경 기록을 직접 쓰므로 글만 쓰는 검색보다 쉬운 문제다. 그래서 따로 적는다.

질문 셋 세 가지(정답은 같다): 틀 질문(영어), 사람 말투 영어, 사람 말투 한국어(eval/retrieval_paraphrases.json, 로컬 LLM이 만들고 고정).
dev에서 고르고 test는 마지막에 한 번만 잰다.
"""

from __future__ import annotations

import contextlib
import json
import math
import re
from collections import Counter, defaultdict
from functools import cache
from pathlib import Path

import numpy as np

from . import prepare, rag, retrieval_eval, timeline
from .diff import family
from .diff import plain as timeline_plain

_TOK = re.compile(r"[a-z0-9]+")


def tokens(s: str) -> list[str]:
    """영어 낱말 토큰. snake_case id도 낱말로 나눈다(heavy_flashlight → heavy, flashlight)."""
    return _TOK.findall(s.lower().replace("_", " "))


class BM25:
    def __init__(self, docs: list[str], k1: float = 1.2, b: float = 0.75):
        self.k1, self.b = k1, b
        self.tf = [Counter(tokens(d)) for d in docs]
        self.len = np.array([sum(t.values()) for t in self.tf], dtype=np.float32)
        self.avg = float(self.len.mean())
        df: Counter = Counter()
        for t in self.tf:
            df.update(t.keys())
        n = len(docs)
        self.idf = {w: math.log(1 + (n - c + 0.5) / (c + 0.5)) for w, c in df.items()}
        self.post: dict[str, list[tuple[int, int]]] = defaultdict(list)
        for i, t in enumerate(self.tf):
            for w, c in t.items():
                self.post[w].append((i, c))

    def scores(self, q: str) -> np.ndarray:
        s = np.zeros(len(self.tf), dtype=np.float32)
        for w in set(tokens(q)):
            idf = self.idf.get(w)
            if idf is None:
                continue
            for i, c in self.post[w]:
                s[i] += idf * c * (self.k1 + 1) / (c + self.k1 * (1 - self.b + self.b * self.len[i] / self.avg))
        return s


def to_prs(order: list[int], chunks: list[dict]) -> list[int]:
    """조각 순위를 PR 순위로(PR의 가장 높은 조각 순서)."""
    out: list[int] = []
    seen = set()
    for i in order:
        p = chunks[i]["pr"]
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


def rrf(*orders: list[int], k: int = 60) -> list[int]:
    s: dict[int, float] = defaultdict(float)
    for order in orders:
        for r, i in enumerate(order):
            s[i] += 1 / (k + r + 1)
    return sorted(s, key=lambda i: -s[i])


@cache
def _reranker():
    from sentence_transformers import CrossEncoder

    return CrossEncoder("BAAI/bge-reranker-v2-m3", max_length=512)


class Searcher:
    def __init__(self):
        self.index = rag.Index()
        self.chunks = self.index.chunks
        self.bm25 = BM25([c["text"] for c in self.chunks])
        self.changed: dict[str, set[int]] = defaultdict(set)  # uid -> 그 엔티티를 바꾼 PR
        self.changed_path: dict[tuple[str, str], set[int]] = defaultdict(set)
        for c in prepare.read(timeline.CHANGES):
            if c["cosmetic"] or c["inherited_from"]:
                continue
            uid = f"{family(c['kind'])}:{c['entity']}"
            self.changed[uid].add(c["pr"])
            self.changed_path[(uid, c["path"])].add(c["pr"])
        from .qa import Resolver

        self.resolve = Resolver()
        self.lexicon = Resolver(include_changes=False)  # 게임 데이터(두 스냅샷)의 이름·id만. 변경 기록은 안 씀

    CACHE = Path("runs/search_cache")

    def _qvec(self, qs: list[str]) -> np.ndarray:
        """질문 임베딩(디스크 캐시). 반복 실험을 빠르게."""
        self.CACHE.mkdir(parents=True, exist_ok=True)
        f = self.CACHE / "qvec.json"
        if not hasattr(self, "_qv"):
            self._qv = json.loads(f.read_text()) if f.exists() else {}
        miss = [q for q in dict.fromkeys(qs) if q not in self._qv]
        if miss:
            for q, v in zip(miss, rag.embed(miss), strict=True):
                self._qv[q] = v.tolist()
            f.write_text(json.dumps(self._qv))
        return np.asarray([self._qv[q] for q in qs], dtype=np.float32)

    def _ce(self, pairs: list[tuple[str, int]]) -> list[float]:
        """재정렬 점수 (질문, 조각 번호) → 점수, 디스크 캐시."""
        f = self.CACHE / "ce.json"
        if not hasattr(self, "_cs"):
            self._cs = json.loads(f.read_text()) if f.exists() else {}
        key = lambda q, i: f"{i}\t{q}"
        miss = [(q, i) for q, i in dict.fromkeys(pairs) if key(q, i) not in self._cs]
        if miss:
            sc = _reranker().predict([(q, self.chunks[i]["text"][:2000]) for q, i in miss], batch_size=16)
            for (q, i), s in zip(miss, sc, strict=True):
                self._cs[key(q, i)] = float(s)
            self.CACHE.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps(self._cs))
        return [self._cs[key(q, i)] for q, i in pairs]

    def dense(self, qs: list[str]) -> list[list[int]]:
        q = self._qvec(qs)
        sims = q @ self.index.vectors.T
        return [list(np.argsort(-row)[:200]) for row in sims]

    def dense_qwen(self, qs: list[str]) -> list[list[int]]:
        """Qwen3-Embedding-0.6B(로컬, sentence-transformers). 조각 벡터는 runs/rag/qwen3에 저장."""
        from sentence_transformers import SentenceTransformer

        if not hasattr(self, "_qwen"):
            self._qwen = SentenceTransformer("Qwen/Qwen3-Embedding-0.6B")
            f = Path("runs/rag/qwen3/vectors.npy")
            if f.exists():
                self._qwen_v = np.load(f)
            else:
                f.parent.mkdir(parents=True, exist_ok=True)
                self._qwen_v = self._qwen.encode([c["text"] for c in self.chunks], batch_size=8,
                                                 normalize_embeddings=True, show_progress_bar=True)
                np.save(f, self._qwen_v)
        q = self._qwen.encode(qs, prompt_name="query", normalize_embeddings=True)
        sims = q @ self._qwen_v.T
        return [list(np.argsort(-row)[:200]) for row in sims]

    def sparse(self, qs: list[str]) -> list[list[int]]:
        return [list(np.argsort(-self.bm25.scores(q))[:200]) for q in qs]

    def rerank(self, q: str, order: list[int], n: int = 30) -> list[int]:
        top = order[:n]
        sc = self._ce([(q, i) for i in top])
        return [top[j] for j in np.argsort(-np.asarray(sc))] + order[n:]

    @staticmethod
    def _stem(w: str) -> str:
        return w[:-1] if len(w) > 3 and w.endswith("s") else w

    def graph_order(self, q: str, prs: list[int]) -> list[int]:
        """그래프 후보(질문 속 엔티티를 바꾼 PR)를 앞으로. 후보끼리는 질문 낱말과 바뀐 경로 낱말이 많이 겹치는 순, 같으면 글 순위.
        글 검색에 안 잡힌 후보도 빠뜨리지 않는다(v1 버그: 후보가 글 상위 200 조각에 없으면 순위에서 빠졌다)."""
        uids = [u for _, us in self.resolve(q, k=3) for u in us]
        if not uids:
            return prs
        qw = {self._stem(w) for w in tokens(q)}
        overlap: dict[int, int] = defaultdict(int)
        for u in uids:
            for p in self.changed.get(u, ()):
                overlap[p] = max(overlap[p], 0)
        for (u, path), ps in self.changed_path.items():
            if u in uids:
                pw = {self._stem(w) for w in tokens(path)}
                for p in ps:
                    overlap[p] = max(overlap[p], len(qw & pw))
        pos = {p: i for i, p in enumerate(prs)}
        cand = sorted(overlap, key=lambda p: (-overlap[p], pos.get(p, 10**6), p))
        return cand + [p for p in prs if p not in overlap]

    def expand(self, q: str) -> str:
        """질문 속 엔티티 이름을 게임 데이터의 id로 넓힌다(예: medium steel kukri → mc_kukri)."""
        extra = []
        for _, uids in self.lexicon(q, k=3):
            for u in uids[:4]:
                i = u.split(":", 1)[1]
                if i.lower() not in q.lower():
                    extra.append(i)
        return q + (" (" + " ".join(dict.fromkeys(extra)) + ")" if extra else "")

    # ---- 임베딩 엔티티 잇기(graphx): 이름이 글자 그대로 같지 않아도(바꿔 부른 이름, 한국어) 잇는다 ----
    def _ent_index(self):
        """변경 기록이 있는 엔티티의 이름·id를 bge-m3(로컬, sentence-transformers)로 색인. 그래프 갈래에서만 쓴다."""
        if hasattr(self, "_ent_v"):
            return
        from sentence_transformers import SentenceTransformer

        names: dict[str, list[str]] = defaultdict(list)
        for e in prepare.read("entities.jsonl"):
            uid = f"{e['type']}:{e['id']}"
            if uid in self.changed:
                names[uid] = list(dict.fromkeys([*e["names"][:3], e["id"].replace("_", " ")]))
        for uid in self.changed:  # 두 스냅샷에 없는 유령 엔티티는 id만
            names.setdefault(uid, [uid.split(":", 1)[1].replace("_", " ")])
        self._ent_rows = [(uid, n) for uid, ns in names.items() for n in ns]
        self._m3 = SentenceTransformer("BAAI/bge-m3")
        f = Path("runs/search_cache/ent_v.npy")
        if f.exists() and len(np.load(f)) == len(self._ent_rows):
            self._ent_v = np.load(f)
        else:
            self._ent_v = self._m3.encode([n for _, n in self._ent_rows], batch_size=64, normalize_embeddings=True,
                                          show_progress_bar=True)
            f.parent.mkdir(parents=True, exist_ok=True)
            np.save(f, self._ent_v)

    def link(self, q: str, k: int = 5) -> list[tuple[str, float]]:
        """질문과 가까운 엔티티 상위 k개(uid, 유사도). 글자 일치(Resolver)로 찾은 것은 맨 앞."""
        self._ent_index()
        exact = [u for _, us in self.resolve(q, k=3) for u in us]
        v = self._m3.encode([q], normalize_embeddings=True)[0]
        sims = self._ent_v @ v
        best: dict[str, float] = {}
        for i in np.argsort(-sims)[:50]:
            uid = self._ent_rows[i][0]
            best[uid] = max(best.get(uid, -1.0), float(sims[i]))
        out = [(u, 1.0) for u in exact] + sorted(((u, s) for u, s in best.items() if u not in exact), key=lambda x: -x[1])
        return out[:k]

    def graphx_order(self, q: str, prs: list[int], k: int = 3) -> list[int]:
        """임베딩으로 이은 엔티티 상위 k개가 바꾼 PR을 앞으로. 엔티티 순위 → 경로 낱말 겹침 → 글 순위."""
        ents = self.link(q, k)
        if not ents:
            return prs
        qw = {self._stem(w) for w in tokens(q)}
        pos = {p: i for i, p in enumerate(prs)}
        key: dict[int, tuple] = {}
        for rank, (u, _) in enumerate(ents):
            for p in self.changed.get(u, ()):
                ov = max((len(qw & {self._stem(w) for w in tokens(path)}) for (uu, path), ps in self.changed_path.items()
                          if uu == u and p in ps), default=0)
                kk = (rank, -ov, pos.get(p, 10**6))
                key[p] = min(key.get(p, kk), kk)
        cand = sorted(key, key=lambda p: key[p])
        return cand + [p for p in prs if p not in key]

    def _path_vec(self, paths: list[str]) -> np.ndarray:
        """속성 경로를 사람이 읽는 말로 바꿔 임베딩(캐시). entries[item=x].prob → "prob entries x"."""
        if not hasattr(self, "_pv"):
            self._pv = {}
        miss = [p for p in dict.fromkeys(paths) if p not in self._pv]
        if miss:
            words = [" ".join(reversed(tokens(timeline_plain(p)))) or "added or removed" for p in miss]
            for p, v in zip(miss, self._m3.encode(words, normalize_embeddings=True), strict=True):
                self._pv[p] = v
        return np.asarray([self._pv[p] for p in paths])

    def graphs_order(self, q: str, prs: list[int], k: int = 5, wa: float = 0.5, wt: float = 0.3) -> list[int]:
        """점수 합치기: 엔티티 유사도 + wa·속성 유사도 + wt·글 순위 점수. 후보는 임베딩으로 이은 엔티티 상위 k개가 바꾼 PR."""
        ents = self.link(q, k)
        if not ents:
            return prs
        qv = self._m3.encode([q], normalize_embeddings=True)[0]
        pos = {p: i for i, p in enumerate(prs)}
        best: dict[int, float] = {}
        for u, es in ents:
            items = [(path, ps) for (uu, path), ps in self.changed_path.items() if uu == u]
            if not items:
                continue
            asim = self._path_vec([path for path, _ in items]) @ qv
            for (_, ps), a in zip(items, asim, strict=True):
                for p in ps:
                    s = es + wa * float(a) + wt / (1 + pos.get(p, 200) / 10)
                    best[p] = max(best.get(p, -9.0), s)
        cand = sorted(best, key=lambda p: -best[p])
        return cand + [p for p in prs if p not in best]

    def card(self, p: int) -> str:
        """PR 카드: 제목과 그 PR이 바꾼 엔티티 이름·속성(변경 기록). 그래프 갈래의 재정렬에서만 쓴다."""
        if not hasattr(self, "_cards"):
            nm = {f"{e['type']}:{e['id']}": e["names"][0] for e in prepare.read("entities.jsonl") if e["names"]}
            title = {r["pr"]: r["title"] for r in prepare.read("prs.jsonl")}
            per: dict[int, list[str]] = defaultdict(list)
            for (u, path), ps in self.changed_path.items():
                line = f"{nm.get(u, u.split(':', 1)[1])} ({u.split(':', 1)[1]}): {' '.join(tokens(timeline_plain(path))) or 'added/removed'}"
                for pp in ps:
                    per[pp].append(line)
            self._cards = {pp: f"PR #{pp}: {title.get(pp, '')}\nChanged: " + "; ".join(sorted(per[pp])[:60]) for pp in title}
        return self._cards.get(p, f"PR #{p}")

    def card_rerank(self, q: str, prs: list[int], n: int = 10) -> list[int]:
        top = prs[:n]
        sc = self._ce_text([(q, self.card(p)) for p in top])
        return [top[j] for j in np.argsort(-np.asarray(sc), kind="stable")] + prs[n:]

    def _ce_text(self, pairs: list[tuple[str, str]]) -> list[float]:
        if not hasattr(self, "_ct"):
            self._ct = {}
        miss = [pq for pq in dict.fromkeys(pairs) if pq not in self._ct]
        if miss:
            for pq, s in zip(miss, _reranker().predict([(a, b[:2000]) for a, b in miss], batch_size=16), strict=True):
                self._ct[pq] = float(s)
        return [self._ct[pq] for pq in pairs]

    PARSE_PROMPT = """You parse a search question about the game Cataclysm: Dark Days Ahead (it may be Korean or English).
Return JSON only: {"entity": "<the game thing asked about, as its English in-game name or id; translate Korean names>",
"attribute": "<the property asked about in English, e.g. weight, volume, recipe, special attacks; empty if the whole thing was added/removed>",
"en": "<the whole question in natural English>"}"""

    def parse(self, q: str) -> dict:
        """질문 해석(로컬 qwen3.5:9b, 캐시): 엔티티 이름·속성을 영어로 뽑고 질문을 영어로 옮긴다."""
        import httpx

        f = self.CACHE / "parse.json"
        if not hasattr(self, "_parse"):
            self._parse = json.loads(f.read_text()) if f.exists() else {}
        if q not in self._parse:
            out = {"entity": "", "attribute": "", "en": q}
            for seed in range(3):
                r = httpx.post("http://localhost:11434/api/chat", timeout=300, json={
                    "model": "qwen3.5:9b", "stream": False, "think": False, "format": "json",
                    "options": {"temperature": 0, "seed": seed},
                    "messages": [{"role": "system", "content": self.PARSE_PROMPT}, {"role": "user", "content": q}]})
                try:
                    j = json.loads(r.json()["message"]["content"])
                    out = {"entity": str(j.get("entity") or ""), "attribute": str(j.get("attribute") or ""), "en": str(j.get("en") or q)}
                    break
                except (ValueError, KeyError):
                    continue
            self._parse[q] = out
            self.CACHE.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps(self._parse, ensure_ascii=False))
        return self._parse[q]

    def link_parsed(self, q: str, k: int = 5) -> list[tuple[str, float]]:
        """해석한 엔티티 이름으로 잇기: 글자 일치 → 이름 임베딩. 질문 전체로 이은 결과와 합친다."""
        self._ent_index()
        pq = self.parse(q)
        name = pq["entity"].strip()
        found: dict[str, float] = {}
        if name:
            for _, us in self.resolve(name, k=2):
                for u in us:
                    found[u] = 1.0
            v = self._m3.encode([name], normalize_embeddings=True)[0]
            sims = self._ent_v @ v
            for i in np.argsort(-sims)[:50]:
                u = self._ent_rows[i][0]
                found[u] = max(found.get(u, -1.0), float(sims[i]))
        for u, s in self.link(pq["en"], k):
            found[u] = max(found.get(u, -1.0), s - 0.05)  # 질문 전체로 이은 것은 조금 낮게
        return sorted(found.items(), key=lambda x: -x[1])[:k]

    def graphp_order(self, q: str, prs: list[int], k: int = 5, wa: float = 0.5, wt: float = 0.3) -> list[int]:
        """graphs_order와 같지만 엔티티는 해석한 이름으로, 속성 유사도는 해석한 속성(없으면 영어 질문)으로."""
        ents = self.link_parsed(q, k)
        if not ents:
            return prs
        pq = self.parse(q)
        av = self._m3.encode([pq["attribute"] or pq["en"]], normalize_embeddings=True)[0]
        pos = {p: i for i, p in enumerate(prs)}
        best: dict[int, float] = {}
        for u, es in ents:
            items = [(path, ps) for (uu, path), ps in self.changed_path.items() if uu == u]
            if not items:
                continue
            asim = self._path_vec([path for path, _ in items]) @ av
            for (_, ps), a in zip(items, asim, strict=True):
                for p in ps:
                    s = es + wa * float(a) + wt / (1 + pos.get(p, 200) / 10)
                    best[p] = max(best.get(p, -9.0), s)
        cand = sorted(best, key=lambda p: -best[p])
        return cand + [p for p in prs if p not in best]

    LIST_PROMPT = """You pick which merged pull request (PR) of the game Cataclysm: Dark Days Ahead a user's question is about.
Each candidate shows the PR title and the game things and attributes it changed. The question may be Korean or English,
casual, and may name things loosely. Return JSON only: {"pick": <candidate number>}"""

    def llm_pick(self, q: str, prs: list[int], n: int = 5) -> list[int]:
        """목록형 재정렬(로컬 qwen3.5:9b, 캐시): 후보 n개의 PR 카드를 나란히 보여 주고 하나를 고르게 해 1위로 올린다."""
        import httpx

        top = prs[:n]
        if len(top) < 2:
            return prs
        f = self.CACHE / "pick.json"
        if not hasattr(self, "_pick"):
            self._pick = json.loads(f.read_text()) if f.exists() else {}
        key = f"{q}\t{','.join(map(str, top))}"
        if key not in self._pick:
            cards = "\n\n".join(f"[{i + 1}] {self.card(p)[:700]}" for i, p in enumerate(top))
            pick = 1
            r = httpx.post("http://localhost:11434/api/chat", timeout=300, json={
                "model": "qwen3.5:9b", "stream": False, "think": False, "format": "json", "options": {"temperature": 0},
                "messages": [{"role": "system", "content": self.LIST_PROMPT},
                             {"role": "user", "content": f"Question: {q}\n\nCandidates:\n{cards}"}]})
            with contextlib.suppress(ValueError, KeyError, TypeError):
                pick = int(json.loads(r.json()["message"]["content"])["pick"])
            self._pick[key] = pick if 1 <= pick <= len(top) else 1
            self.CACHE.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps(self._pick, ensure_ascii=False))
        i = self._pick[key] - 1
        return [top[i]] + [p for p in prs if p != top[i]]

    def graph_prs(self, q: str) -> set[int]:
        """질문 속 엔티티(이름·id)를 이어 그 엔티티를 바꾼 PR."""
        prs: set[int] = set()
        for _, uids in self.resolve(q, k=3):
            for u in uids:
                prs |= self.changed.get(u, set())
        return prs

    def run(self, qs: list[str], method: str) -> list[list[int]]:
        """method = "검색기들|선택지…". 검색기: bge, qwen, bm25(여럿이면 RRF). 선택지:
        lex(사전 확장을 모든 검색기에), lexb(BM25에만), rerankN(상위 N 조각 재정렬), graph(그래프 후보를 앞으로).
        예전 이름도 받는다: dense=bge, rrf=bge+bm25, +rerank=|rerank30, +graph=|graph."""
        method = (method.replace("rrf", "bge+bm25").replace("dense", "bge")
                  .replace("+rerank", "|rerank").replace("+graph", "|graph").replace("+lexb", "|lexb").replace("+lex", "|lex"))
        parts = method.split("|")
        rets, opts = parts[0].split("+"), parts[1:]
        lex_all, lex_b = "lex" in opts, "lexb" in opts
        qx = [self.expand(q) for q in qs] if (lex_all or lex_b) else qs
        lists = []
        for r in rets:
            src = qx if (lex_all or (lex_b and r == "bm25")) else qs
            lists.append({"bge": self.dense, "qwen": self.dense_qwen, "bm25": self.sparse}[r](src))
        rr = next((o for o in opts if o.startswith("rerank")), None)
        out = []
        for n, q in enumerate(qs):
            order = rrf(*[lst[n] for lst in lists]) if len(lists) > 1 else lists[0][n]
            if rr:
                order = self.rerank(q, order, int(rr[6:] or 30))
            prs = to_prs(order, self.chunks)
            if "graph" in opts:
                prs = self.graph_order(q, prs)
            gs = next((o for o in opts if o.startswith("graphs")), None)
            if gs:
                prs = self.graphs_order(q, prs, int(gs[6:] or 5))
            hangul = bool(re.search(r"[가-힣]", q))
            ga = next((o for o in opts if o.startswith("graphauto")), None)
            if ga:  # 한국어 질문만 해석(graphp), 영어는 원문(graphs)
                k = int(ga[9:] or 5)
                prs = self.graphp_order(q, prs, k) if hangul else self.graphs_order(q, prs, k)
            gp = next((o for o in opts if o.startswith("graphp")), None)
            if gp:
                prs = self.graphp_order(q, prs, int(gp[6:] or 5))
            cr = next((o for o in opts if o.startswith("card")), None)
            if cr:
                cq = self.parse(q)["en"] if (gp or (ga and hangul)) else q  # 해석을 쓰면 영어로 옮긴 질문으로 재정렬
                fuse = cr.startswith("cardf")
                n = int(cr[5 if fuse else 4:] or 10)
                re_ = self.card_rerank(cq, prs, n)
                # cardf: 그래프 순서와 카드 재정렬 순서를 RRF로 합친다(재정렬만 믿지 않음)
                prs = rrf(prs[:n], re_[:n], k=5) + prs[n:] if fuse else re_
            lp = next((o for o in opts if o.startswith("llm")), None)
            if lp:
                prs = self.llm_pick(q, prs, int(lp[3:] or 5))
            gx = next((o for o in opts if o.startswith("graphx")), None)
            if gx:
                prs = self.graphx_order(q, prs, int(gx[6:] or 3))
            out.append(prs)
        return out


def question_sets(split: str) -> dict[str, list[tuple[dict, str]]]:
    ids = set(json.loads(Path("eval/split.json").read_text())[split])
    qs = [q for q in json.loads(retrieval_eval.EVAL.read_text())["questions"] if q["source_pr"] in ids]
    names = {f"{e['type']}:{e['id']}": e["names"][0] for e in prepare.read("entities.jsonl") if e["names"]}
    sets = {"template": [(q, retrieval_eval.text(q, names)) for q in qs]}
    if retrieval_eval.PARA.exists():
        para = json.loads(retrieval_eval.PARA.read_text())["questions"]
        for lang in ("en", "ko"):
            sets[f"natural_{lang}"] = [(q, para[q["qid"]][lang]) for q in qs if q["qid"] in para]
    return sets


def metrics(qs: list[dict], ranked: list[list[int]]) -> dict:
    ranks = [next((i + 1 for i, p in enumerate(r) if p in q["answer_prs"]), None) for q, r in zip(qs, ranked, strict=True)]
    n = len(ranks)
    hit = lambda k: round(sum(r is not None and r <= k for r in ranks) / n, 3)
    return {"n": n, "hit@1": hit(1), "hit@5": hit(5), "hit@10": hit(10),
            "mrr": round(sum(1 / r for r in ranks if r) / n, 3)}


# test에 한 번 잰 판: 기준선, 글만 쓰는 길의 단계, 그래프 길의 단계(맨 끝이 dev에서 고른 최종)
METHODS = ["bge", "bge+bm25", "qwen+bm25", "qwen+bm25|rerank50",
           "bge|graph", "bge|graphx3", "bge|graphs5", "bge|graphs5|card5", "bge|graphauto5|card5"]


def evaluate(split: str = "dev", methods: list[str] | None = None, searcher: Searcher | None = None) -> dict:
    s = searcher or Searcher()
    res: dict[str, dict] = {}
    for name, pairs in question_sets(split).items():
        qs, texts = [p[0] for p in pairs], [p[1] for p in pairs]
        res[name] = {m: metrics(qs, s.run(texts, m)) for m in (methods or METHODS)}
    out = {"split": split, "results": res}
    Path(f"reports/search_{split}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
    return out
