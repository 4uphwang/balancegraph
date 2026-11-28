"""PR 토론(제목, 본문, 댓글, 리뷰 댓글)만 보고 변경·이유·반대를 뽑는다. diff는 보여 주지 않는다.

출력은 ontology/schema.md의 Change, Rationale, Objection에 맞춘 pydantic 모델이다.
엔티티는 토론에 나온 말 그대로(id든 게임 속 이름이든) 받고, id로 잇는 일은 link.py가 한다.
"""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from enum import Enum
from pathlib import Path

from pydantic import BaseModel, Field

from . import llm, prepare


class Direction(str, Enum):
    increase = "increase"
    decrease = "decrease"
    added = "added"        # 속성이나 엔티티를 새로 넣음
    removed = "removed"    # 속성이나 엔티티를 뺌
    changed = "changed"    # 크기 비교가 안 되는 변경(재료 교체 등)
    unknown = "unknown"


class ExChange(BaseModel):
    entity: str = Field(description="entity id or in-game name as written in the discussion")
    attribute: str = Field(description="changed property, as a CDDA JSON key when possible")
    old_value: str | None
    new_value: str | None
    direction: Direction
    evidence: str = Field(description="short quote from the discussion, 25 words max")


class RationaleKind(str, Enum):
    too_strong = "too_strong"
    too_weak = "too_weak"
    realism = "realism"
    consistency = "consistency"
    game_feel = "game_feel"
    bug_fix = "bug_fix"
    other = "other"


class ExRationale(BaseModel):
    kind: RationaleKind
    summary: str
    about: list[str] = Field(description="entities the reason refers to, including comparison targets")


class ObjectionOutcome(str, Enum):
    accepted = "accepted"   # 반영됨
    rejected = "rejected"
    unclear = "unclear"


class ExObjection(BaseModel):
    summary: str
    outcome: ObjectionOutcome


class Extraction(BaseModel):
    changes: list[ExChange]
    rationales: list[ExRationale]
    objections: list[ExObjection]


def strict_schema(model: type[BaseModel]) -> dict:
    """pydantic 스키마를 structured outputs strict 형식으로 바꾼다(모든 키 필수, 추가 키 금지, $ref 펼침)."""
    s = model.model_json_schema()
    defs = s.pop("$defs", {})

    def fix(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return fix(dict(defs[node["$ref"].split("/")[-1]]))
            node = {k: fix(v) for k, v in node.items() if k not in ("title", "default")}
            if node.get("type") == "object":
                node["additionalProperties"] = False
                node["required"] = list(node.get("properties", {}))
            return node
        if isinstance(node, list):
            return [fix(x) for x in node]
        return node

    return fix(s)


PROMPT_VERSION = "v2"
SYSTEM = """You extract balance changes from the discussion of a Cataclysm: Dark Days Ahead pull request.
You see only the PR title, description and comments, not the code diff.

Return JSON with:
- changes: every concrete change to a game entity's property that the discussion states or clearly implies.
  One row per (entity, attribute).
  entity must be exactly ONE entity, written as its id if the text gives it (e.g. `acidchitin`), otherwise its
  bare in-game name as written ("plow", "kukri", "zombie brute"). No descriptions, categories or parentheses
  ("plow vehicle part" -> "plow"). If a sentence covers several named entities, write one row for each.
  If the text only names a group without members ("all chitin armor"), write the group once as it is written.
  An entity mentioned only as a comparison ("now weaker than the kukri") is not a change.
  Use CDDA JSON key names for attribute when you can (weight, volume, price, encumbrance,
  coverage, material_thickness, damage, dispersion, range, hp, speed, armor, melee_dmg, time, components,
  qualities, flags, ...). old_value/new_value only if the text gives them, else null.
  Do not invent changes the text does not support. Skip pure text/description/name edits.
- rationales: why the change was made. kind is one of too_strong, too_weak, realism, consistency, game_feel,
  bug_fix, other. about lists the entities the reason refers to, including ones used for comparison.
- objections: concerns, counter-proposals or requested changes raised by reviewers/commenters, and whether
  the author accepted them (accepted / rejected / unclear).
Quote evidence briefly. Output JSON only."""

CAND_NOTE = """

A list of candidate entity ids from the game data follows the discussion. It was found by matching words
in the text, so most candidates are NOT changed. Use it only to write the right id:
- When an entity in the text is one of the candidates, write the candidate id instead of the name.
- When the text names a group ("all acid chitin armor", "extended fishing rods") and some candidates are
  clearly members of that group, write one row per member candidate.
- Never add a change just because an entity is in the list. Entities not in the list are written as before."""

_TEMPLATE = re.compile(r"<!--.*?-->", re.S)


def discussion_raw(pr: dict, limit: int = 40000) -> str:
    """v1·v2 추출이 받은 입력(raw에서 바로 만든 글, 봇 댓글 포함). 재현용으로 남긴다. v3부터는 prepare.discussion."""
    body = _TEMPLATE.sub("", pr["body"]).strip()
    parts = [f"# PR #{pr['number']}: {pr['title']}", "## Description", body]
    if pr["comments"]:
        parts.append("## Comments")
        parts += [f"[{c['at'][:10]}] {c['body'].strip()}" for c in pr["comments"]]
    if pr["review_comments"]:
        parts.append("## Review comments")
        parts += [f"[{c['at'][:10]}] {c['body'].strip()}" for c in pr["review_comments"]]
    text = "\n\n".join(parts)
    return text[:limit]


def run(model: str, prs: list[int], out_dir: Path, workers: int = 6, max_tokens: int = 12000, cand: bool = False) -> list[dict]:
    """PR마다 결과를 out_dir/<번호>.json에 둔다. 이미 있으면 건너뛴다."""
    out_dir.mkdir(parents=True, exist_ok=True)
    schema = strict_schema(Extraction)
    wanted = list(prs)  # 넘겨받은 분할만 돈다(전에는 아래 표로 덮어써 늘 348건을 돌았다)
    prs = {p["pr"]: p for p in prepare.read("prs.jsonl")}
    comments: dict[int, list[dict]] = {}
    for c in prepare.read("comments.jsonl"):
        comments.setdefault(c["pr"], []).append(c)

    blocks: dict[int, str] = {}
    if cand:  # 임베딩 모델은 한 스레드에서 미리 돌린다
        from .candidates import block

        blocks = {n: block(prepare.discussion(prs[n], comments.get(n, []))) for n in wanted
                  if not (out_dir / f"{n}.json").exists()}

    def one(n: int) -> dict:
        path = out_dir / f"{n}.json"
        if path.exists():
            return json.loads(path.read_text())
        pr, cs = prs[n], comments.get(n, [])
        rec: dict = {"pr": n, "model": model, "prompt": PROMPT_VERSION + ("c" if cand else ""), "input": "processed",
                     "max_tokens": max_tokens}
        text = prepare.discussion(pr, cs)
        system = SYSTEM + (CAND_NOTE if cand else "")
        if cand:
            text = text + "\n\n" + blocks[n]
        try:
            for _attempt in range(3):  # v2: 빈 답(deepseek에서 40건 중 2건)이면 다시 묻는다
                rep = llm.chat(model, system, text, schema=schema, max_tokens=max_tokens)
                if rep.text.strip():
                    break
            rec.update(prompt_tokens=rep.prompt_tokens, output_tokens=rep.output_tokens, cost=rep.cost,
                       seconds=round(rep.seconds, 2))
            rec["extraction"] = Extraction.model_validate(llm.parse_json(rep.text)).model_dump(mode="json")
        except Exception as e:  # 실패도 기록해 채점에서 빈 추출로 센다
            rec["error"] = f"{type(e).__name__}: {e}"[:500]
        path.write_text(json.dumps(rec, ensure_ascii=False, indent=1))
        return rec

    with ThreadPoolExecutor(workers) as ex:
        return list(ex.map(one, wanted))
