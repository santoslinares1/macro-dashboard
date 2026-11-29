"""Capa de lectura que comparten la API JSON y las páginas HTML, con caché en proceso."""

from __future__ import annotations

import time
import unicodedata
from functools import wraps
from typing import Any

from . import db
from .catalog import Catalog

CACHE_TTL = 600  # segundos
_cache: dict[tuple, tuple[float, object]] = {}

# Unidades en las que la variación se expresa en puntos y no en porcentaje.
RATE_HINTS = ("%",)


def cached(fn):
    """Cachea por (función, argumentos, versión de datos). Una ingesta nueva cambia la
    versión y vuelve inválido todo lo cacheado sin necesidad de borrarlo."""

    @wraps(fn)
    def wrapper(conn: db.Connection, *args, **kwargs):
        key = (fn.__name__, conn.target, args, tuple(sorted(kwargs.items())), db.data_version(conn))
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_TTL:
            return hit[1]
        value = fn(conn, *args, **kwargs)
        _cache[key] = (time.monotonic(), value)
        if len(_cache) > 512:
            _cache.clear()
        return value

    return wrapper


def is_rate(unit: str) -> bool:
    return any(h in unit for h in RATE_HINTS)


def _series_row(r: Any) -> dict:
    d = dict(r)
    d["official"] = bool(d.get("official", 1))
    d["forecast"] = bool(d.get("forecast", 0))
    return d


SERIES_SELECT = """
SELECT s.id, s.source_id, s.source_key, s.indicator, s.name, s.country, s.category, s.unit,
       s.frequency, s.source_url, s.notes, s.forecast, s.last_date, s.updated_at,
       src.name AS source_name, src.short AS source_short, src.url AS source_home, src.official
FROM series s JOIN sources src ON src.id = s.source_id
WHERE s.active = 1
"""


def latest_two(conn: db.Connection, series_id: str) -> tuple[dict | None, dict | None]:
    rows = conn.execute(
        "SELECT date, value FROM observations WHERE series_id = ? ORDER BY date DESC LIMIT 2", (series_id,)
    ).fetchall()
    last = dict(rows[0]) if rows else None
    prev = dict(rows[1]) if len(rows) > 1 else None
    return last, prev


def change(last: dict | None, prev: dict | None, unit: str) -> dict | None:
    """Variación del último dato contra el anterior. Tasas en puntos, niveles en %."""
    if not last or not prev:
        return None
    diff = last["value"] - prev["value"]
    if is_rate(unit) or prev["value"] == 0:
        return {"value": diff, "kind": "pp" if is_rate(unit) else "abs"}
    return {"value": diff / abs(prev["value"]) * 100, "kind": "pct"}


def summarize(conn: db.Connection, s: dict) -> dict:
    last, prev = latest_two(conn, s["id"])
    return {**s, "last": last, "prev": prev, "change": change(last, prev, s["unit"])}


def fold(text: str) -> str:
    """Minúsculas y sin tildes, para que 'inflacion' encuentre 'Inflación'."""
    nfkd = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in nfkd if not unicodedata.combining(c))


@cached
def list_series(conn, q: str = "", country: str = "", category: str = "", source: str = "") -> list[dict]:
    """Búsqueda simple sin tildes sobre nombre, id, indicador, categoría, país y fuente.
    Con decenas de series alcanza filtrar en memoria; a escala se pasa a full text (ver ARCHITECTURE)."""
    sql, params = SERIES_SELECT, []
    if country:
        sql += " AND s.country = ?"
        params.append(country)
    if category:
        sql += " AND s.category = ?"
        params.append(category)
    if source:
        sql += " AND s.source_id = ?"
        params.append(source)
    sql += " ORDER BY s.country = 'ARG' DESC, s.country, s.category, s.name"
    rows = [_series_row(r) for r in conn.execute(sql, params)]
    terms = fold(q).split()
    if terms:
        def haystack(s):
            return fold(" ".join([s["name"], s["id"], s["indicator"], s["category"], s["source_short"] or "",
                                  COUNTRY_NAMES.get(s["country"], "")]))
        rows = [s for s in rows if all(t in haystack(s) for t in terms)]
    return [summarize(conn, s) for s in rows if s["last_date"]]


COUNTRY_NAMES = {"ARG": "Argentina", "BRA": "Brasil", "CHL": "Chile", "MEX": "México",
                 "USA": "Estados Unidos EEUU", "WLD": "Mundo", "URY": "Uruguay", "PRY": "Paraguay",
                 "BOL": "Bolivia", "PER": "Perú", "COL": "Colombia"}


def get_series(conn, series_id: str) -> dict | None:
    r = conn.execute(SERIES_SELECT + " AND s.id = ?", (series_id,)).fetchone()
    return summarize(conn, _series_row(r)) if r else None


def observations(conn, series_id: str, start: str | None = None, end: str | None = None) -> list[dict]:
    sql, params = "SELECT date, value FROM observations WHERE series_id = ?", [series_id]
    if start:
        sql += " AND date >= ?"
        params.append(start)
    if end:
        sql += " AND date <= ?"
        params.append(end)
    return [dict(r) for r in conn.execute(sql + " ORDER BY date", params)]


def sparkline(conn, series_id: str, n: int = 60) -> list[float]:
    rows = conn.execute(
        "SELECT value FROM observations WHERE series_id = ? ORDER BY date DESC LIMIT ?", (series_id, n)
    ).fetchall()
    return [r["value"] for r in reversed(rows)]


def forecast(conn, series_id: str) -> dict | None:
    pts = [dict(r) for r in conn.execute(
        "SELECT date, model, yhat, lo80, hi80, created_at FROM forecasts WHERE series_id = ? ORDER BY date",
        (series_id,))]
    if not pts:
        return None
    metrics = [dict(r) for r in conn.execute(
        "SELECT model, horizon, n_origins, mae, mape, naive_mae, selected FROM forecast_metrics "
        "WHERE series_id = ? ORDER BY mae", (series_id,))]
    return {"model": pts[0]["model"], "created_at": pts[0]["created_at"], "points": pts, "metrics": metrics,
            "label": "Modelo estadístico, no es un dato oficial"}


@cached
def compare(conn, catalog_compare: tuple, countries: tuple) -> list[dict]:
    """Tabla indicador x país con el último dato disponible."""
    rows = []
    for indicator, label in catalog_compare:
        cells = {}
        unit = ""
        for c in countries:
            r = conn.execute(SERIES_SELECT + " AND s.indicator = ? AND s.country = ?", (indicator, c)).fetchone()
            if not r:
                continue
            s = summarize(conn, _series_row(r))
            unit = s["unit"]
            cells[c] = s
        rows.append({"indicator": indicator, "label": label, "unit": unit, "cells": cells})
    return rows


def indicator_series(conn, indicator: str) -> list[dict]:
    return [summarize(conn, _series_row(r)) for r in
            conn.execute(SERIES_SELECT + " AND s.indicator = ? ORDER BY s.country", (indicator,))]


def runs(conn, limit: int = 15) -> list[dict]:
    out = []
    for r in conn.execute("SELECT * FROM ingestion_runs ORDER BY id DESC LIMIT ?", (limit,)):
        d = dict(r)
        d["error_list"] = [dict(e) for e in conn.execute(
            "SELECT series_id, message FROM ingestion_errors WHERE run_id = ?", (r["id"],))]
        out.append(d)
    return out


# Días desde el inicio del último período a partir de los cuales una serie se considera atrasada.
# Contempla el rezago normal de publicación (el EMAE sale ~50 días después del mes).
STALE_DAYS = {"D": 10, "M": 125, "Q": 280, "A": 900}


def freshness(conn) -> list[dict]:
    from datetime import date

    today = date.today()
    out = []
    for r in conn.execute(SERIES_SELECT + " ORDER BY s.source_id, s.id"):
        s = _series_row(r)
        n = conn.execute("SELECT COUNT(*) AS n, SUM(revision_count) AS rev FROM observations WHERE series_id = ?",
                         (s["id"],)).fetchone()
        s["n_obs"], s["revisions"] = n["n"], n["rev"] or 0
        if s["last_date"]:
            s["age_days"] = (today - date.fromisoformat(s["last_date"])).days
            s["stale"] = s["age_days"] > STALE_DAYS[s["frequency"]]
        else:
            s["age_days"], s["stale"] = None, True
        out.append(s)
    return out


def catalog_tuple(catalog: Catalog) -> tuple:
    return tuple((c["indicator"], c["label"]) for c in catalog.compare)
