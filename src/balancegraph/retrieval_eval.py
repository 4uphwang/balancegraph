"""검색 기준선 채점. 정답 변경에서 틀(템플릿)로 질문을 만들어, 맞는 PR을 찾는지 본다. LLM을 쓰지 않는다.

질문 두 꼴
- attr: "Why was the {속성} of {이름} changed?"  정답: 그 (엔티티, 속성 경로)를 바꾼 PR 모두
- entity: "When was {이름} added/removed?"      정답: 그 엔티티를 추가·삭제한 PR 모두
PR마다 서로 다른 엔티티로 최대 3문항(seed 고정). 평가 파일에는 PR 번호와 엔티티 id·경로만 둔다.
지표: 검색한 청크를 PR로 묶은 순위에서 hit@1·5·10과 MRR.
mentioned: 그 엔티티 이름이나 id가 정답 PR 토론 글에 그대로 나오는가(2장의 상한과 같은 판정).
"""

from __future__ import annotations

import json
import random
from collections import defaultdict
from pathlib import Path

from . import prepare
from .diff import family
from .link import mentioned

EVAL = Path("eval/retrieval_questions.json")


def make(seed: int = 20261127, per_pr: int = 3) -> list[dict]:
    names = {f"{e['type']}:{e['id']}": e["names"][0] for e in prepare.read("entities.jsonl") if e["names"]}
    gold = [c for c in prepare.read("changes.jsonl") if not c["cosmetic"] and not c["inherited_from"]]
    who: dict[tuple, set[int]] = defaultdict(set)  # 같은 질문의 정답이 되는 PR 모두
    for c in gold:
        uid = f"{family(c['kind'])}:{c['entity']}"
        key = (uid, c["path"], c["op"] if c["path"] == "" else "modified")
        who[key].add(c["pr"])
    rng = random.Random(seed)
    by_pr: dict[int, list[tuple]] = defaultdict(list)
    for key in who:
        if key[0] in names and (key[1] == "" or not key[1].startswith("//")):
            for p in who[key]:
                by_pr[p].append(key)
    qs = []
    for p in sorted(by_pr):
        keys = sorted(set(by_pr[p]))
        rng.shuffle(keys)
        seen = set()
        for uid, path, op in keys:
            if uid in seen:
                continue
            seen.add(uid)
            qs.append({"qid": f"{p}-{len(seen)}", "source_pr": p, "entity": uid, "path": path, "op": op,
                       "answer_prs": sorted(who[(uid, path, op)])})
            if len(seen) >= per_pr:
                break
    EVAL.write_text(json.dumps({"seed": seed, "note": "PR 번호와 엔티티 id·경로만. 질문 글은 retrieval_eval.text()로 만든다.",
                                "questions": qs}, ensure_ascii=False, indent=0))
    return qs


def text(q: dict, names: dict[str, str]) -> str:
    name = names[q["entity"]]
    if q["path"] == "":
        return f"When was {name} {'added' if q['op'] == 'added' else 'removed'}?"
    attr = q["path"].split("[")[0].replace(".", " ").replace("_", " ")
    return f"Why was the {attr} of {name} changed?"


def run(index, split: list[int], k: int = 50) -> dict:
    qs = [q for q in json.loads(EVAL.read_text())["questions"] if q["source_pr"] in set(split)]
    names = {f"{e['type']}:{e['id']}": e["names"][0] for e in prepare.read("entities.jsonl") if e["names"]}
    prs = {r["pr"]: r for r in prepare.read("prs.jsonl")}
    comments: dict[int, list[dict]] = defaultdict(list)
    for c in prepare.read("comments.jsonl"):
        comments[c["pr"]].append(c)
    texts = [text(q, names) for q in qs]
    results = index.search(texts, k)
    rows = []
    for q, _t, res in zip(qs, texts, results, strict=False):
        ranked: list[int] = []
        for _, ch in res:
            if ch["pr"] not in ranked:
                ranked.append(ch["pr"])
        rank = next((i + 1 for i, p in enumerate(ranked) if p in q["answer_prs"]), None)
        disc = prepare.discussion(prs[q["source_pr"]], comments[q["source_pr"]])
        rows.append({"qid": q["qid"], "kind": "entity" if q["path"] == "" else "attr", "rank": rank,
                     "mentioned": mentioned(disc, q["entity"].split(":", 1)[1])})

    def agg(rs: list[dict]) -> dict:
        n = len(rs)
        if not n:
            return {"n": 0}
        hit = lambda k_: round(sum(r["rank"] is not None and r["rank"] <= k_ for r in rs) / n, 3)
        return {"n": n, "hit@1": hit(1), "hit@5": hit(5), "hit@10": hit(10),
                "mrr": round(sum(1 / r["rank"] for r in rs if r["rank"]) / n, 3)}

    return {
        "all": agg(rows),
        "attr": agg([r for r in rows if r["kind"] == "attr"]),
        "entity_add_remove": agg([r for r in rows if r["kind"] == "entity"]),
        "mentioned": agg([r for r in rows if r["mentioned"]]),
        "not_mentioned": agg([r for r in rows if not r["mentioned"]]),
        "rows": rows,
    }


# ---- 사람 말투 질문(로컬 LLM, 비용 없음) ----
PARA = Path("eval/retrieval_paraphrases.json")
PARA_PROMPT = """You rewrite search questions about the game Cataclysm: Dark Days Ahead so they sound like a real player or game designer.
Rules: keep exactly the same meaning and the same game thing. You may use a shorter, casual or descriptive name for it,
synonyms for the attribute, and natural wording. Do not add facts, numbers, PR numbers or new conditions.
Return JSON only: {"en": "<natural English question>", "ko": "<natural Korean question; keep the game name in English>"}"""


def make_paraphrases(model: str = "qwen3.5:9b") -> dict:
    """틀 질문을 로컬 LLM(Ollama)으로 사람 말투 영어·한국어로 바꿔 쓴다. 시험셋으로 먼저 고정하고 그 뒤에는 고치지 않는다."""
    import httpx

    qs = json.loads(EVAL.read_text())["questions"]
    names = {f"{e['type']}:{e['id']}": e["names"][0] for e in prepare.read("entities.jsonl") if e["names"]}
    out = json.loads(PARA.read_text())["questions"] if PARA.exists() else {}
    with httpx.Client(timeout=300) as c:
        for n, q in enumerate(qs):
            if q["qid"] in out:
                continue
            for _ in range(3):
                r = c.post("http://localhost:11434/api/chat", json={
                    "model": model, "stream": False, "think": False, "format": "json",
                    "options": {"temperature": 0.4, "seed": n},
                    "messages": [{"role": "system", "content": PARA_PROMPT},
                                 {"role": "user", "content": text(q, names)}]})
                try:
                    j = json.loads(r.json()["message"]["content"])
                    if j.get("en") and j.get("ko"):
                        out[q["qid"]] = {"en": j["en"].strip(), "ko": j["ko"].strip()}
                        break
                except (ValueError, KeyError):
                    continue
            if n % 50 == 0:
                print(f"  {n}/{len(qs)}", flush=True)
                PARA.write_text(json.dumps({"model": model, "note": "틀 질문을 바꿔 쓴 시험셋. 만든 뒤 고치지 않음", "questions": out},
                                           ensure_ascii=False, indent=0))
    PARA.write_text(json.dumps({"model": model, "note": "틀 질문을 바꿔 쓴 시험셋. 만든 뒤 고치지 않음", "questions": out},
                               ensure_ascii=False, indent=0))
    return out
