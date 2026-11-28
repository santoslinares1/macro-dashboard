"""Normalización de observaciones crudas: fechas, escala, nulos y duplicados."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime


@dataclass(frozen=True)
class Observation:
    date: str  # ISO YYYY-MM-DD
    value: float


def period_start(d: date, frequency: str) -> date:
    """Lleva una fecha al inicio de su período según la frecuencia."""
    if frequency == "D":
        return d
    if frequency == "M":
        return d.replace(day=1)
    if frequency == "Q":
        return date(d.year, 3 * ((d.month - 1) // 3) + 1, 1)
    if frequency == "A":
        return date(d.year, 1, 1)
    raise ValueError(f"frecuencia inválida: {frequency}")


def parse_date(raw) -> date:
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    s = str(raw).strip()
    if len(s) == 4 and s.isdigit():  # año: "2024"
        return date(int(s), 1, 1)
    if len(s) == 7:  # "2024-03"
        return date(int(s[:4]), int(s[5:7]), 1)
    return date.fromisoformat(s[:10])


def to_float(raw) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        raw = raw.strip().replace(",", ".") if raw.count(",") == 1 and "." not in raw else raw.strip()
        if raw in {"", "-", "..", "NA", "N/A", "null", "None"}:
            return None
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return None
    if math.isnan(v) or math.isinf(v):
        return None
    return v


def normalize(raw_points, frequency: str, scale: float = 1.0) -> list[Observation]:
    """Convierte pares (fecha, valor) crudos en observaciones limpias y ordenadas.

    - descarta nulos y no numéricos (no se rellena nada)
    - lleva la fecha al inicio del período
    - aplica la escala de unidad
    - si hay dos valores para el mismo período, se queda con el último que llegó
    """
    by_date: dict[str, float] = {}
    for raw_date, raw_value in raw_points:
        v = to_float(raw_value)
        if v is None:
            continue
        try:
            d = period_start(parse_date(raw_date), frequency)
        except (ValueError, TypeError):
            continue
        by_date[d.isoformat()] = round(v * scale, 10)
    return [Observation(d, v) for d, v in sorted(by_date.items())]
