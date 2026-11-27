from balancegraph.diff import Change, inherited, leaf_diff, obj_key, objects


def test_obj_key_variants():
    assert obj_key({"type": "GUN", "id": "glock"}) == ("ITEM", "glock")  # 아이템 종류는 ITEM으로 묶는다
    assert obj_key({"type": "recipe", "result": "rope", "id_suffix": "short"}) == ("recipe", "rope_short")
    assert obj_key({"type": "ARMOR", "abstract": "base_vest"}) == ("ITEM", "base_vest")
    assert obj_key({"type": "mapgen", "om_terrain": "house"}) is None


def test_leaf_diff_nested_and_lists():
    a = {"weight": "1 kg", "armor": [{"covers": ["torso"], "encumbrance": 10}], "flags": ["A", "B"]}
    b = {"weight": "2 kg", "armor": [{"covers": ["torso"], "encumbrance": 12}], "flags": ["B", "A"], "x": 1}
    got = {p: (o, n) for p, o, n in leaf_diff(a, b)}
    assert got == {"weight": ("1 kg", "2 kg"), "armor[0].encumbrance": (10, 12), "x": (None, 1)}


def test_leaf_diff_list_length_change_is_whole_value():
    got = leaf_diff({"f": ["A"]}, {"f": ["A", "B"]})
    assert got == [("f", ["A"], ["A", "B"])]


def test_attr_strips_indices():
    assert Change(1, "ARMOR", "x", "armor[0].encumbrance", "modified").attr == "encumbrance"


def test_objects_dedups_keys():
    out = objects([{"type": "GUN", "id": "a"}, {"type": "GUN", "id": "a"}], "f.json")
    assert set(out) == {("ITEM", "a"), ("ITEM", "a#2")}


def test_inherited_stops_at_override():
    children = {"parent": ["kid", "kid2"], "kid": ["grandkid"]}
    objs = {"kid": {"type": "GUN", "copy-from": "parent"},
            "kid2": {"type": "GUN", "copy-from": "parent", "range": 5},
            "grandkid": {"type": "GUN", "copy-from": "kid"}}
    ch = [Change(1, "GUN", "parent", "range", "modified", 10, 12)]
    got = {c.entity for c in inherited(ch, children, objs)}
    assert got == {"kid", "grandkid"}
