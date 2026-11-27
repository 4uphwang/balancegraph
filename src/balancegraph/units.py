"""CDDA 값의 단위를 표준 단위로 바꾼다: 질량 g, 부피 ml, 길이 mm, 시간 s, 에너지 J, 전력 W, 돈 cent.

CDDA에서 "m"은 시간 값("1 h 30 m")에서는 분, 길이 값("2 m")에서는 미터다. 같은 문자열 안의 다른 단위나
속성 경로(time, duration, spoils_in …)로 어느 쪽인지 정한다. 정할 수 없으면 길이로 본다.
"""

from __future__ import annotations

import re

UNITS: dict[str, tuple[str, float]] = {
    "mg": ("mass", 0.001), "g": ("mass", 1), "kg": ("mass", 1000),
    "ml": ("volume", 1), "l": ("volume", 1000),
    "mm": ("length", 1), "cm": ("length", 10), "km": ("length", 1e6),
    "s": ("time", 1), "sec": ("time", 1), "seconds": ("time", 1), "second": ("time", 1),
    "min": ("time", 60), "minutes": ("time", 60), "minute": ("time", 60),
    "h": ("time", 3600), "hours": ("time", 3600), "hour": ("time", 3600),
    "d": ("time", 86400), "days": ("time", 86400), "day": ("time", 86400),
    "turns": ("time", 1), "t": ("time", 1),
    "j": ("energy", 1), "kj": ("energy", 1000), "mj": ("energy", 1e6),
    "w": ("power", 1), "kw": ("power", 1000), "mw": ("power", 0.001),
    "%": ("percent", 1),
    "usd": ("money", 100), "cent": ("money", 1), "cents": ("money", 1),  # price는 "3 USD 50 cent"
}
TIME_HINTS = ("time", "duration", "spoils", "interval", "decay", "rate", "delay", "cooldown", "speed_time",
              "regen", "charge_time", "reload", "freq", "lifespan")
_NUM = re.compile(r"(-?\d+(?:\.\d+)?)\s*([a-zA-Z%]*)")


def parse(v, path: str = "") -> tuple[float, str] | None:
    """(표준 단위 값, 차원). 12 → (12, ''), '2 kg' → (2000, 'mass'), '1 h 30 m' → (5400, 'time')."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v), ""
    if not isinstance(v, str):
        return None
    v = re.sub(r"\([^)]*\)", " ", v)  # "28 g (0.06 lb)"의 괄호 속 환산은 뺀다
    parts = _NUM.findall(v)
    if not parts or _NUM.sub("", v).strip(" ,+"):  # 수와 단위 말고 다른 글자가 있으면 수로 보지 않는다
        return None
    units = [u.lower() for _, u in parts]
    timeish = any(UNITS.get(u, ("",))[0] == "time" for u in units if u != "m") or \
        any(h in path.lower() for h in TIME_HINTS)
    total, dim = 0.0, None
    for num, u in parts:
        u = u.lower()
        if u == "":
            d, f = "", 1.0
        elif u == "m":
            d, f = ("time", 60) if timeish else ("length", 1000)
        elif u in UNITS:
            d, f = UNITS[u]
        else:
            return None
        if dim is not None and d != dim:
            return None
        dim = d
        total += float(num) * f
    return total, dim or ""


def number(v, path: str = "") -> float | None:
    p = parse(v, path)
    return p[0] if p else None
