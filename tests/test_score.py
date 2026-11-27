from balancegraph.score import attr_match, gold_direction, tokens, value_eq
from balancegraph.units import number


def test_number_units():
    assert number("2 kg") == 2000
    assert number("1 L 250 ml") == 1250
    assert number(12) == 12
    assert number("acidchitin") is None


def test_value_eq():
    assert value_eq("2000 g", "2 kg")
    assert value_eq("12", 12)
    assert not value_eq("13", 12)
    assert value_eq("acidchitin", "acidchitin")


def test_attr_match_tokens():
    g = {"path": "armor[0].material_thickness", "op": "modified"}
    assert attr_match("thickness", g, "decrease")
    assert not attr_match("weight", g, "decrease")
    assert attr_match("x", {"path": "", "op": "added"}, "added")
    assert "max" not in tokens("max_charges")


def test_gold_direction():
    assert gold_direction({"path": "weight", "op": "modified", "old": "1 kg", "new": "800 g"}) == "decrease"
    assert gold_direction({"path": "", "op": "added", "old": None, "new": None}) == "added"


def test_value_list_and_concrete():
    from balancegraph.score import concrete
    assert value_eq("BIPOD", ["BIPOD", "SLOW_WIELD"], ["SLOW_WIELD"])
    assert not value_eq("SLOW_WIELD", ["BIPOD", "SLOW_WIELD"], ["SLOW_WIELD"])
    assert concrete("6000 W") or concrete("12")
    assert not concrete("much more")
