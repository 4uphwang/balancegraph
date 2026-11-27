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
