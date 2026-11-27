"""PR의 머지 전·후 JSON을 객체 단위로 비교해 정답 변경 목록을 만든다.

한 줄이 하나의 Change다: (PR, 엔티티 종류, 엔티티 id, 속성 경로, 이전 값, 새 값).

규칙
- 객체 키는 (type, id). 아이템 종류는 ITEM 하나로 묶는다(0.I에서 합쳐짐). id가 없으면 abstract, 레시피는 result(+id_suffix), 그 밖엔 name을 쓴다.
  PR이 건드린 파일 전부를 한 묶음으로 보고 키로 맞추므로, 객체가 파일 사이를 옮겨도 변경으로 치지 않는다.
- 맵 생성(mapgen, 팔레트, 오버맵)과 대사·스니펫은 뺀다. 밸런스 질문과 거리가 멀다(ontology/schema.md).
- 이름·설명·색·기호처럼 수치가 아닌 속성은 cosmetic으로 표시해 두고 채점의 기본 집합에서 뺀다.
- 딕셔너리는 끝 값까지 내려간다. 같은 길이의 객체 목록(armor 부위 등)은 순번으로 내려가고,
  길이가 다르거나 값 목록이면 목록 전체를 한 변경으로 본다.
- v2(KEYED=True, 3·4장 보강): 객체 목록의 원소마다 내용 키(item, group, id …)가 있고 겹치지 않으면
  순번 대신 키로 맞춘다. 경로는 `entries[item=cutlass].prob`. 원소가 끼거나 빠져도 다른 원소의 경로가 밀리지 않고,
  길이가 달라도 원소 단위로 내려간다. 키가 없으면 v1 규칙을 그대로 쓴다. 1·2장은 v1(changes.jsonl)을 그대로 둔다.
- copy-from: 부모 객체의 값이 바뀌면 그 값을 덮어쓰지 않은 자식도 사실상 바뀐다.
  0.I 스냅샷의 상속 관계(prepare의 inherits 표)로 이런 자식을 찾아 inherited로 따로 낸다(채점 기본 집합에는 넣지 않는다).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from . import snapshots

SKIP_TYPES = {
    "mapgen", "palette", "overmap_terrain", "overmap_special", "overmap_location", "city_building",
    "city", "region_settings", "region_overlay", "ascii_art", "snippet", "speech", "dream", "talk_topic",
    "rotatable_symbol", "overmap_connection", "map_extra",
}
COSMETIC = {
    "name", "description", "color", "symbol", "looks_like", "ascii_picture", "snippet_category",
    "bash_message", "sound", "sound_fail", "message", "msg", "info", "//", "//1", "//2", "//3", "//4",
    "variants", "sprite", "revert_msg", "death_drops_message", "use_message",
    "type", "subtypes",  # 아이템 종류 이전(ARMOR → ITEM)은 밸런스 변경이 아니다
}
STRUCTURAL = {"proportional", "relative", "extend", "delete"}  # copy-from 자식의 덮어쓰기 연산자


@dataclass
class Change:
    pr: int
    kind: str          # JSON type
    entity: str        # id
    path: str          # 속성 경로, 엔티티 추가·삭제는 ""
    op: str            # modified | added | removed (속성 또는 엔티티)
    old: object = None
    new: object = None
    file: str = ""
    cosmetic: bool = False
    inherited_from: str | None = None  # copy-from으로 따라 바뀐 경우 부모 id

    @property
    def attr(self) -> str:
        """경로의 마지막 이름(순번 제외). 채점에서 속성 이름 맞추기에 쓴다."""
        parts = [p for p in plain(self.path).split(".") if p]
        return parts[-1] if parts else ""


_BRACKET = re.compile(r"\[[^\]]*\]")


def plain(path: str) -> str:
    """순번·키 꺾쇠를 뺀 경로. 'entries[item=a.b].prob' -> 'entries.prob'."""
    return _BRACKET.sub("", path)


# 0.I에서 아이템 종류(GENERIC, ARMOR, GUN …)가 ITEM 하나로 합쳐졌다. 버전과 PR을 건너 같은 아이템으로 보려고 키에서는 ITEM으로 묶는다
ITEM_TYPES = {"ITEM", "GENERIC", "ARMOR", "TOOL", "GUN", "AMMO", "COMESTIBLE", "BOOK", "MAGAZINE", "GUNMOD",
              "TOOLMOD", "TOOL_ARMOR", "PET_ARMOR", "BIONIC_ITEM", "ENGINE", "WHEEL", "BATTERY"}


def family(t: str) -> str:
    return "ITEM" if t in ITEM_TYPES else t


def obj_key(o: dict) -> tuple[str, str] | None:
    t = family(o.get("type", ""))
    if t in SKIP_TYPES:
        return None
    if "id" in o:
        k = o["id"]
    elif "abstract" in o:
        k = o["abstract"]
    elif "result" in o:
        k = o["result"] + (("_" + o["id_suffix"]) if o.get("id_suffix") else "")
    elif "name" in o:
        k = o["name"]
    else:
        k = json.dumps(o, sort_keys=True)[:80]
    if isinstance(k, list):
        k = ",".join(map(str, k))
    if isinstance(k, dict):  # name이 {"str": ...}인 경우
        k = k.get("str", json.dumps(k, sort_keys=True))
    return (t, str(k))


def objects(data, path: str) -> dict[tuple[str, str], tuple[dict, str]]:
    out: dict = {}
    items = data if isinstance(data, list) else [data]
    for o in items:
        if not isinstance(o, dict):
            continue
        k = obj_key(o)
        if k is None:
            continue
        n, base = 2, k
        while k in out:  # 같은 키가 둘 이상(드묾)
            k = (base[0], f"{base[1]}#{n}")
            n += 1
        out[k] = (o, path)
    return out


def _is_cosmetic(path: str) -> bool:
    path = plain(path)
    top = path.split(".")[0]
    last = path.rsplit(".", 1)[-1]
    return top in COSMETIC or last in COSMETIC or top.startswith("//") or last.startswith("//")


KEYED = False
KEY_FIELDS = ("id", "item", "group", "name", "proficiency", "skill", "monster", "part", "body_part", "effect",
              "ammo_type", "ammo", "result", "flag", "type")


def _elem_key(x) -> str | None:
    if not isinstance(x, dict):
        return None
    for f in KEY_FIELDS:
        v = x.get(f)
        if isinstance(v, (str, int)) and not isinstance(v, bool) and "]" not in str(v):
            return f"{f}={v}"
    return None


def list_keys(xs: list) -> list[str] | None:
    """객체 목록 원소의 내용 키. 모든 원소에 키가 있고 겹치지 않을 때만."""
    ks = [_elem_key(x) for x in xs]
    if not xs or None in ks or len(set(ks)) != len(ks):
        return None
    return ks


def leaf_diff(a, b, path: str = ""):
    """(경로, 이전, 새) 목록. 없던 키는 이전 None, 사라진 키는 새 None."""
    if a == b:
        return []
    if KEYED and isinstance(a, list) and isinstance(b, list):
        ka, kb = list_keys(a), list_keys(b)
        if ka and kb:
            da, db = dict(zip(ka, a, strict=False)), dict(zip(kb, b, strict=False))
            out = []
            for k in ka + [k for k in kb if k not in da]:
                sub = f"{path}[{k}]"
                if k not in db:
                    out.append((sub, da[k], None))
                elif k not in da:
                    out.append((sub, None, db[k]))
                else:
                    out += leaf_diff(da[k], db[k], sub)
            return out
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k in list(a) + [k for k in b if k not in a]:
            sub = f"{path}.{k}" if path else k
            if k not in b:
                out.append((sub, a[k], None))
            elif k not in a:
                out.append((sub, None, b[k]))
            else:
                out += leaf_diff(a[k], b[k], sub)
        return out
    if (isinstance(a, list) and isinstance(b, list) and len(a) == len(b) and a
            and all(isinstance(x, dict) for x in a + b)):
        out = []
        for i, (x, y) in enumerate(zip(a, b, strict=False)):
            out += leaf_diff(x, y, f"{path}[{i}]")
        return out
    if isinstance(a, list) and isinstance(b, list) and sorted(map(json.dumps, a)) == sorted(map(json.dumps, b)):
        return []  # 순서만 바뀐 목록
    return [(path, a, b)]


def pr_changes(pr: dict) -> list[Change]:
    before_sha, after_sha = snapshots.before_after(pr)
    before, after = {}, {}
    for f in pr["files"]:
        p = f["filename"]
        if not snapshots.wanted(p):
            continue
        before.update(objects(snapshots.load(before_sha, p), p))
        after.update(objects(snapshots.load(after_sha, p), p))
    out: list[Change] = []
    n = pr["number"]
    for k in list(before) + [k for k in after if k not in before]:
        t, eid = k
        if k not in after:
            out.append(Change(n, t, eid, "", "removed", file=before[k][1]))
            continue
        if k not in before:
            out.append(Change(n, t, eid, "", "added", file=after[k][1]))
            continue
        (a, _), (b, fb) = before[k], after[k]
        for path, old, new in leaf_diff(a, b):
            op = "added" if old is None else "removed" if new is None else "modified"
            out.append(Change(n, t, eid, path, op, old, new, fb, _is_cosmetic(path)))
    return out


# ---- copy-from 상속 (관계 표는 prepare.entities가 만든다) ----

def inherited(changes: list[Change], children: dict[str, list[str]], objs: dict[str, dict]) -> list[Change]:
    """부모의 직접 변경을 덮어쓰지 않은 자손에게 전파한다(손자까지 따라간다)."""
    out = []
    direct = {(c.entity, c.path.split(".")[0].split("[")[0]) for c in changes}
    for c in changes:
        if c.path == "" or c.cosmetic or c.inherited_from:
            continue
        top = c.path.split(".")[0].split("[")[0]
        stack, seen = list(children.get(c.entity, [])), set()
        while stack:
            kid = stack.pop()
            if kid in seen:
                continue
            seen.add(kid)
            o = objs.get(kid, {})
            if top in o or (kid, top) in direct:  # 자식이 같은 값을 직접 정하면 전파가 끊긴다
                continue
            # proportional/relative는 부모 값에 곱하거나 더하므로 바뀐 것으로 본다(값은 모름)
            out.append(Change(c.pr, o.get("type", c.kind), kid, c.path, "modified", c.old, c.new,
                              c.file, False, c.entity))
            stack += children.get(kid, [])
    return out


def load_gold() -> list[dict]:
    """정답 변경 목록. prepare가 만든 runs/processed/changes.jsonl(표준 단위 값·방향 포함)."""
    from .prepare import read

    return read("changes.jsonl")
