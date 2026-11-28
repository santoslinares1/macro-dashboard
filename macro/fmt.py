"""Formato de números y fechas con convenciones argentinas (compartido por web, feed y avisos)."""

from __future__ import annotations

MONTHS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def fmt_num(v, decimals: int | None = None) -> str:
    """Número con formato argentino: 1.234,5"""
    if v is None:
        return "s/d"
    if decimals is None:
        a = abs(v)
        decimals = 0 if a >= 10000 else 1 if a >= 100 else 2
    s = f"{v:,.{decimals}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def fmt_date(d: str | None, freq: str = "D") -> str:
    if not d:
        return "s/d"
    y, m, day = d[:4], int(d[5:7]), int(d[8:10])
    if freq == "A":
        return y
    if freq == "Q":
        return f"T{(m - 1) // 3 + 1} {y}"
    if freq == "M":
        return f"{MONTHS[m - 1]} {y}"
    return f"{day:02d}/{m:02d}/{y}"


def fmt_change(ch: dict | None) -> str:
    if not ch:
        return ""
    v = ch["value"]
    sign = "+" if v > 0 else ""
    if ch["kind"] == "pp":
        return f"{sign}{fmt_num(v, 2)} pp"
    if ch["kind"] == "pct":
        return f"{sign}{fmt_num(v, 2)} %"
    return f"{sign}{fmt_num(v)}"
