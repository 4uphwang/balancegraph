from balancegraph import timeline


def test_get_nested_path():
    o = {"armor": [{"coverage": 90, "covers": ["torso"]}], "weight": "1 kg"}
    assert timeline.get(o, "armor[0].coverage") == 90
    assert timeline.get(o, "weight") == "1 kg"
    assert timeline.get(o, "armor[1].coverage") is timeline.MISSING
    assert timeline.get(o, "volume") is timeline.MISSING


def test_entity_add_remove_value_from_op():
    added = {"path": "", "op": "added", "old": None, "new": None}
    removed = {"path": "", "op": "removed", "old": None, "new": None}
    assert timeline._val(added, "old") is None and timeline._val(added, "new") is True
    assert timeline._val(removed, "old") is True and timeline._val(removed, "new") is None


def test_as_of_walks_chain():
    cs = [{"path": "weight", "op": "modified", "old": "1 kg", "new": "2 kg", "merged_at": "2024-05-01T00:00:00Z", "pr": 1},
          {"path": "weight", "op": "modified", "old": "2 kg", "new": "3 kg", "merged_at": "2025-01-01T00:00:00Z", "pr": 2}]
    ch = {("ITEM:x", "weight"): cs}
    assert timeline.as_of("ITEM:x", "weight", "2024-01-01T00:00:00Z", ch) == "1 kg"
    assert timeline.as_of("ITEM:x", "weight", "2024-06-01T00:00:00Z", ch) == "2 kg"
    assert timeline.as_of("ITEM:x", "weight", "2025-01-01T00:00:00Z", ch) == "3 kg"
    assert timeline.as_of("ITEM:y", "weight", "2025-01-01T00:00:00Z", ch) is timeline.MISSING
    iv = timeline.intervals(cs)
    assert [r["value"] for r in iv] == ["1 kg", "2 kg", "3 kg"] and iv[-1]["to"] == "0.I"


# ---- v2: 목록 원소를 내용 키로 ----
def test_keyed_diff_matches_by_content():
    from balancegraph import diff

    a = {"entries": [{"item": "a", "prob": 5}, {"item": "b", "prob": 1}]}
    b = {"entries": [{"item": "x", "prob": 2}, {"item": "a", "prob": 7}, {"item": "b", "prob": 1}]}
    diff.KEYED = True
    try:
        got = diff.leaf_diff(a, b)
    finally:
        diff.KEYED = False
    assert ("entries[item=a].prob", 5, 7) in got
    assert ("entries[item=x]", None, {"item": "x", "prob": 2}) in got
    assert len(got) == 2  # 원소가 끼어도 b의 경로는 밀리지 않는다
    assert diff.leaf_diff(a, b) == [("entries", a["entries"], b["entries"])]  # v1: 길이가 다르면 목록 통째


def test_keyed_diff_falls_back_without_unique_keys():
    from balancegraph import diff

    a = {"armor": [{"covers": ["torso"], "encumbrance": 5}]}
    b = {"armor": [{"covers": ["torso"], "encumbrance": 7}]}
    diff.KEYED = True
    try:
        assert diff.leaf_diff(a, b) == [("armor[0].encumbrance", 5, 7)]
    finally:
        diff.KEYED = False


def test_get_keyed_path_and_attr():
    from balancegraph import diff, time_qa, timeline

    o = {"entries": [{"group": "g.1", "prob": 3}, {"item": "a", "prob": 5}]}
    assert timeline.get(o, "entries[item=a].prob") == 5
    assert timeline.get(o, "entries[group=g.1].prob") == 3
    assert timeline.get(o, "entries[item=zz].prob") is timeline.MISSING
    assert diff.Change(1, "ITEM", "x", "entries[group=g.1].prob", "modified").attr == "prob"
    assert time_qa.attr_phrase("entries[item=a].prob") == "prob (in entries [item=a])"


def test_lenient_unit_grade():
    from balancegraph import qa

    q = {"qtype": "before_pr", "entity": "ITEM:x", "path": "use_action.moves", "pr": 1}
    ch = {("ITEM:x", "use_action.moves"): [{"pr": 1, "old": 150, "new": 100, "merged_at": "2025-01-01"}]}
    assert qa.grade(q, {"value": "150 moves"}, ch, {}, {})["ok"] == 1.0
    assert qa.grade(q, {"value": "15 moves"}, ch, {}, {})["ok"] == 0.0
