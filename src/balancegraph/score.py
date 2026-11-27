"""토론에서 뽑은 변경을 diff 정답과 맞춰 정밀도·재현율을 잰다.

정답 집합: PR마다 직접 바뀐, cosmetic이 아닌 속성 변경(diff.py). 엔티티 추가·삭제도 포함한다.
세 단계로 맞춘다.
- 엔티티: 추출 행의 엔티티가 link.py로 이은 id 가운데 하나가 정답 엔티티면 맞음.
- 엔티티+속성: 거기에 더해 속성 이름의 단어가 정답 경로의 단어와 겹치면 맞음(material_thickness ↔ thickness).
  엔티티 추가·삭제(경로 "")는 추출 방향이 added/removed면 맞음.
- 값: 엔티티+속성이 맞은 쌍 가운데 추출이 구체적인 새 값(수나 식별자)을 적은 경우, 단위를 맞춘 수가 같으면 맞음.
  정답이 목록(flags 등)이면 추출한 값이 새로 들어간 원소인지 본다.
- 방향: 맞은 쌍 가운데 추출이 increase/decrease/added/removed로 방향을 정한 경우만 센다(changed·unknown은 기권).
마이크로(모든 행을 합쳐서)와 매크로(PR별 F1 평균)를 함께 낸다.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

from .link import link

GENERIC = {"max", "min", "base", "per", "to", "of", "the", "value", "amount", "s", "id", "type", "and", "item"}
UNITS = {
    "mg": 0.001, "g": 1, "kg": 1000,
    "ml": 1, "l": 1000,
    "mm": 1, "cm": 10, "m": 1000, "km": 1e6,
    "s": 1, "sec": 1, "seconds": 1, "min": 60, "minutes": 60, "h": 3600, "hours": 3600, "d": 86400, "days": 86400,
    "w": 1, "kw": 1000, "j": 1, "kj": 1000,
    "%": 1, "": 1,
}
_NUM = re.compile(r"(-?\d+(?:\.\d+)?)\s*([a-zA-Z%]*)")


def tokens(s: str) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9]+", s.lower()) if t and not t.isdigit() and t not in GENERIC}


def number(v) -> float | None:
    """'2 kg' → 2000, '250 ml' → 250, 12 → 12. 단위가 '1 L 250 ml'처럼 둘이면 합친다."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if not isinstance(v, str):
        return None
    total, found = 0.0, False
    for num, unit in _NUM.findall(v):
        u = unit.lower()
        if u not in UNITS:
            return None if not found else total
        total += float(num) * UNITS[u]
        found = True
    return total if found else None


def concrete(v: str | None) -> bool:
    """채점할 수 있는 값인가: 수(단위 포함)나 공백 없는 식별자. "much more" 같은 말은 빼고 센다."""
    if v is None:
        return False
    v = v.strip().strip("\"'`")
    return number(v) is not None or (bool(v) and " " not in v)


def _flat(x) -> set[str]:
    if isinstance(x, list):
        return set().union(*(_flat(y) for y in x)) if x else set()
    return {str(x).lower()} if not isinstance(x, dict) else set()


def value_eq(extracted: str | None, gold, old=None) -> bool:
    if extracted is None:
        return False
    if isinstance(gold, list):  # flags처럼 목록이면, 새로 들어간 원소를 맞혔는가
        e = extracted.strip().strip("\"'`").lower()
        return e in _flat(gold) and e not in _flat(old)
    a, b = number(extracted), number(gold)
    if a is not None and b is not None:
        return abs(a - b) <= 1e-6 * max(1, abs(b))
    return str(extracted).strip().lower().strip("\"'") == json.dumps(gold).strip('"').lower()


def gold_direction(g: dict) -> str:
    if g["path"] == "" or g["op"] != "modified":
        return g["op"]
    a, b = number(g["old"]), number(g["new"])
    if a is None or b is None:
        return "changed"
    return "increase" if b > a else "decrease" if b < a else "changed"


def attr_match(attr: str, g: dict, direction: str) -> bool:
    if g["path"] == "":
        return direction in ("added", "removed") and direction == g["op"]
    return bool(tokens(attr) & tokens(g["path"]))


def f1(p: float, r: float) -> float:
    return 2 * p * r / (p + r) if p + r else 0.0


def score_pr(gold: list[dict], ex: list[dict]) -> dict:
    gold_ents = {g["entity"] for g in gold}
    gold_pairs = {(g["entity"], g["path"]) for g in gold}
    linked = [(e, set(link(e["entity"]))) for e in ex]
    ent_hits_ex = sum(bool(ids & gold_ents) for _, ids in linked)
    ent_hit_gold = {i for _, ids in linked for i in ids & gold_ents}

    pair_hit_ex, pair_hit_gold = 0, set()
    val_n = val_ok = dir_n = dir_ok = 0
    for e, ids in linked:
        ms = [g for g in gold if g["entity"] in ids and attr_match(e["attribute"], g, e["direction"])]
        if not ms:
            continue
        pair_hit_ex += 1
        pair_hit_gold |= {(g["entity"], g["path"]) for g in ms}
        if concrete(e["new_value"]) and any(g["path"] for g in ms):
            val_n += 1
            val_ok += any(value_eq(e["new_value"], g["new"], g["old"]) for g in ms)
        gd = {gold_direction(g) for g in ms} - {"changed"}
        if gd and e["direction"] not in ("unknown", "changed"):  # changed는 방향을 말하지 않은 것(기권)으로 본다
            dir_n += 1
            dir_ok += e["direction"] in gd
    return {
        "n_gold": len(gold_pairs), "n_gold_ent": len(gold_ents), "n_ex": len(ex),
        "ent_tp_ex": ent_hits_ex, "ent_tp_gold": len(ent_hit_gold),
        "pair_tp_ex": pair_hit_ex, "pair_tp_gold": len(pair_hit_gold),
        "val_n": val_n, "val_ok": val_ok, "dir_n": dir_n, "dir_ok": dir_ok,
    }


def aggregate(rows: list[dict]) -> dict:
    s = defaultdict(int)
    for r in rows:
        for k, v in r.items():
            if isinstance(v, int):
                s[k] += v

    def pr(tp_ex, n_ex, tp_gold, n_gold):
        p = tp_ex / n_ex if n_ex else 0.0
        r = tp_gold / n_gold if n_gold else 0.0
        return {"precision": round(p, 3), "recall": round(r, 3), "f1": round(f1(p, r), 3)}

    def macro(tp_ex, n_ex, tp_gold, n_gold):
        fs = []
        for r in rows:
            if not r[n_gold]:
                continue
            p = r[tp_ex] / r[n_ex] if r[n_ex] else 0.0
            rc = r[tp_gold] / r[n_gold]
            fs.append(f1(p, rc))
        return round(sum(fs) / len(fs), 3) if fs else 0.0

    return {
        "prs": len(rows),
        "gold_changes": s["n_gold"], "gold_entities": s["n_gold_ent"], "extracted_rows": s["n_ex"],
        "entity": pr(s["ent_tp_ex"], s["n_ex"], s["ent_tp_gold"], s["n_gold_ent"])
                  | {"macro_f1": macro("ent_tp_ex", "n_ex", "ent_tp_gold", "n_gold_ent")},
        "entity_attr": pr(s["pair_tp_ex"], s["n_ex"], s["pair_tp_gold"], s["n_gold"])
                       | {"macro_f1": macro("pair_tp_ex", "n_ex", "pair_tp_gold", "n_gold")},
        "value_acc": {"n": s["val_n"], "acc": round(s["val_ok"] / s["val_n"], 3) if s["val_n"] else None},
        "direction_acc": {"n": s["dir_n"], "acc": round(s["dir_ok"] / s["dir_n"], 3) if s["dir_n"] else None},
    }


def load_extractions(d: Path) -> dict[int, dict]:
    return {int(p.stem): json.loads(p.read_text()) for p in d.glob("*.json")}
