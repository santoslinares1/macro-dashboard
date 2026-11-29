"""Capa de series derivadas: se calculan a partir de observaciones ya guardadas.

No pide nada a internet y no inventa valores faltantes. Si falta un insumo,
esa fecha (o toda la serie) se omite. Se corre al final de cada ingesta.

Fórmulas (declaradas en config/series.yaml):
- gap: ((numerador / denominador) - 1) * 100. El denominador se toma "as of":
  el último valor con fecha igual o anterior, hasta max_lag_days.
- fisher_exante: (1 + tasa/100) / (1 + inflación esperada/100) - 1, en %.
  La inflación esperada también es "as of", con un rezago máximo más largo
  porque el REM es mensual.
- annualize_mom: ((1 + m/100) ** 12 - 1) * 100
- annualize_3m: (producto de 3 meses consecutivos) ** 4 - 1, en %
- yoy_from_mom: producto de 12 meses consecutivos - 1, en %
- yoy_pct: (valor / valor del mismo mes un año antes - 1) * 100, sobre una serie mensual
"""

from __future__ import annotations

import logging
from datetime import date

from . import alerts, db
from .catalog import Catalog, SeriesSpec, load_catalog
from .normalize import Observation

log = logging.getLogger("macro.derive")

# Días máximos que se puede atrasar el insumo "as of" antes de omitir el punto.
GAP_MAX_LAG_DAYS = 7
EXPECTATIONS_MAX_LAG_DAYS = 100


def load_points(conn, series_id: str) -> list[tuple[str, float]]:
    rows = conn.execute(
        "SELECT date, value FROM observations WHERE series_id = ? ORDER BY date", (series_id,)
    ).fetchall()
    return [(r["date"], float(r["value"])) for r in rows]


def as_of_join(
    left: list[tuple[str, float]],
    right: list[tuple[str, float]],
    max_lag_days: int,
) -> list[tuple[str, float, float]]:
    """Para cada fecha de `left`, el último valor de `right` en o antes de esa fecha,
    si el rezago no supera max_lag_days. No se interpola ni se proyecta hacia adelante."""
    j = -1
    out: list[tuple[str, float, float]] = []
    for d, v in left:
        while j + 1 < len(right) and right[j + 1][0] <= d:
            j += 1
        if j < 0:
            continue
        rd, rv = right[j]
        lag = (date.fromisoformat(d) - date.fromisoformat(rd)).days
        if lag <= max_lag_days and rv != 0:
            out.append((d, v, rv))
    return out


def month_shift(iso: str, months: int) -> str:
    d = date.fromisoformat(iso)
    m = d.month - 1 + months
    y = d.year + m // 12
    m = m % 12 + 1
    return date(y, m, 1).isoformat()


def consecutive_months(dates: list[str]) -> bool:
    return all(month_shift(dates[i], 1) == dates[i + 1] for i in range(len(dates) - 1))


def fisher(rate: float, expected: float) -> float:
    return ((1.0 + rate / 100.0) / (1.0 + expected / 100.0) - 1.0) * 100.0


def compute_gap(num: list[tuple[str, float]], den: list[tuple[str, float]]) -> list[Observation]:
    return [Observation(d, (n / official - 1.0) * 100.0) for d, n, official in as_of_join(num, den, GAP_MAX_LAG_DAYS)]


def compute_fisher_exante(rate: list[tuple[str, float]], expected: list[tuple[str, float]]) -> list[Observation]:
    return [Observation(d, fisher(i, pi)) for d, i, pi in as_of_join(rate, expected, EXPECTATIONS_MAX_LAG_DAYS)]


def compute_annualize_mom(cpi: list[tuple[str, float]]) -> list[Observation]:
    return [Observation(d, ((1.0 + m / 100.0) ** 12 - 1.0) * 100.0) for d, m in cpi]


def compute_annualize_3m(cpi: list[tuple[str, float]]) -> list[Observation]:
    out: list[Observation] = []
    for i in range(2, len(cpi)):
        window = cpi[i - 2 : i + 1]
        if not consecutive_months([d for d, _ in window]):
            continue
        prod = 1.0
        for _, m in window:
            prod *= 1.0 + m / 100.0
        out.append(Observation(window[-1][0], (prod ** 4 - 1.0) * 100.0))
    return out


def compute_yoy_from_mom(cpi: list[tuple[str, float]]) -> list[Observation]:
    out: list[Observation] = []
    for i in range(11, len(cpi)):
        window = cpi[i - 11 : i + 1]
        if not consecutive_months([d for d, _ in window]):
            continue
        prod = 1.0
        for _, m in window:
            prod *= 1.0 + m / 100.0
        out.append(Observation(window[-1][0], (prod - 1.0) * 100.0))
    return out


def compute_yoy_pct(level: list[tuple[str, float]]) -> list[Observation]:
    """Variación porcentual contra el mismo mes del año anterior. Si falta ese mes, se omite el punto."""
    by_date = dict(level)
    out: list[Observation] = []
    for d, v in level:
        prev = by_date.get(month_shift(d, -12))
        if prev:
            out.append(Observation(d, (v / prev - 1.0) * 100.0))
    return out


FORMULAS = {
    "yoy_pct": ("level", None, lambda a, _b: compute_yoy_pct(a)),
    "gap": ("numerator", "denominator", compute_gap),
    "fisher_exante": ("rate", "expected_inflation", compute_fisher_exante),
    "annualize_mom": ("cpi_mom", None, lambda a, _b: compute_annualize_mom(a)),
    "annualize_3m": ("cpi_mom", None, lambda a, _b: compute_annualize_3m(a)),
    "yoy_from_mom": ("cpi_mom", None, lambda a, _b: compute_yoy_from_mom(a)),
}


def inputs_map(spec: SeriesSpec) -> dict[str, str]:
    return dict(spec.inputs)


def compute_spec(conn, spec: SeriesSpec) -> list[Observation]:
    if spec.formula not in FORMULAS:
        raise ValueError(f"{spec.id}: fórmula desconocida {spec.formula}")
    key_a, key_b, fn = FORMULAS[spec.formula]
    roles = inputs_map(spec)
    if key_a not in roles:
        raise ValueError(f"{spec.id}: falta el input {key_a}")
    a = load_points(conn, roles[key_a])
    b: list[tuple[str, float]] = []
    if key_b:
        if key_b not in roles:
            raise ValueError(f"{spec.id}: falta el input {key_b}")
        b = load_points(conn, roles[key_b])
        if not b:
            return []
    if not a:
        return []
    return fn(a, b)


def run(conn, catalog: Catalog | None = None, series_ids: list[str] | None = None,
        run_id: int | None = None) -> dict:
    """Recalcula las series derivadas y las guarda con el mismo upsert idempotente."""
    catalog = catalog or load_catalog()
    totals = {"inserted": 0, "revised": 0, "errors": 0, "series_ok": 0, "skipped": 0, "alerts": 0}
    targets = catalog.derived()
    if series_ids:
        only = set(series_ids)
        # Si piden un insumo, igual se recalculan las derivadas que lo usan.
        uses = {s.id for s in targets if only & set(inputs_map(s).values())}
        targets = [s for s in targets if s.id in only or s.id in uses]
        if not targets:
            return totals

    for spec in targets:
        try:
            obs = compute_spec(conn, spec)
        except Exception as exc:  # noqa: BLE001
            log.error("%s: %s", spec.id, exc)
            totals["errors"] += 1
            totals.setdefault("error_details", []).append((spec.id, str(exc)))
            continue
        if not obs:
            log.warning("%s: no se pudo calcular (faltan insumos)", spec.id)
            totals["skipped"] += 1
            continue
        prev_last = db.last_date(conn, spec.id)
        events: list = []
        stats = db.upsert_observations(conn, spec.id, obs, events)
        totals["alerts"] += alerts.record(conn, run_id, spec, events, prev_last)
        totals["inserted"] += stats["inserted"]
        totals["revised"] += stats["revised"]
        totals["series_ok"] += 1
        log.info("%-28s %5d nuevas %4d revisadas  último dato %s",
                 spec.id, stats["inserted"], stats["revised"], obs[-1].date)
    return totals
