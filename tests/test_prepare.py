from balancegraph.prepare import clean_text, direction, sections, summary_line
from balancegraph.units import number, parse


def test_units_minutes_vs_meters():
    assert number("1 h 30 m") == 5400
    assert number("2 m", "time") == 120
    assert number("2 m", "longest_side") == 2000
    assert parse("2 kg") == (2000, "mass")
    assert parse("1 kg 3 L") is None  # 차원이 섞이면 수로 보지 않는다
    assert number("much more") is None
    assert number("28 g (0.06 lb)") == 28
    assert number("4 USD 50 cent") == 450


def test_direction_uses_path_units():
    assert direction("2 m", "8 s", "time", "modified") == "decrease"
    assert direction("1 kg", "800 g", "weight", "modified") == "decrease"
    assert direction(["A"], ["A", "B"], "flags", "modified") == "changed"


def test_clean_and_sections():
    body = "<!-- tmpl -->\r\n#### Summary\r\nBalance \"Nerf X\"\r\n#### Purpose of change\r\n> quoted\r\nToo strong"
    t = clean_text(body)
    assert "tmpl" not in t and "quoted" not in t
    sec = sections(t)
    assert sec["purpose"] == "Too strong"
    assert summary_line(sec) == "Nerf X"
