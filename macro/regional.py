"""Panel regional: Argentina frente a los países de la región.

Todo sale de series que ya están en la base. El panel no calcula ni completa nada: si un país no
tiene la serie (la fuente no la publica) o no tiene datos, la celda queda vacía y dice por qué.
Qué indicadores se comparan y qué serie aporta cada país se declara en el bloque `regional` de
config/series.yaml.

Las fechas no coinciden entre países (hay datos mensuales, anuales y diarios, y cada fuente publica
con distinto rezago), así que cada celda lleva su propia fecha y frecuencia, y cada indicador avisa
si las fechas difieren.
"""

from __future__ import annotations

from datetime import date

from .catalog import Catalog

FREQ_LABEL = {"D": "Diaria", "M": "Mensual", "Q": "Trimestral", "A": "Anual"}
# Historia que se devuelve por defecto en los gráficos.
DEFAULT_HISTORY_START = {"D": "-2y", "M": "-10y", "Q": "-15y", "A": "2005-01-01"}
# A partir de cuántos días de atraso contra el país con el dato más nuevo se marca "rezagado".
LAG_DAYS = {"D": 30, "M": 90, "Q": 180, "A": 365}
BASE_COUNTRY = "ARG"


def series_id_for(item: dict, country: str) -> str:
    return (item.get("series") or {}).get(country) or f"{country.lower()}-{item['indicator'].replace('_', '-')}"


def _years_ago(n: int, today: date) -> str:
    try:
        return today.replace(year=today.year - n).isoformat()
    except ValueError:  # 29 de febrero
        return today.replace(year=today.year - n, day=28).isoformat()


def _start_for(freq: str, today: date) -> str:
    spec = DEFAULT_HISTORY_START.get(freq, "2005-01-01")
    return _years_ago(int(spec[1:-1]), today) if spec.startswith("-") else spec


def _lagging(freq: str, d: str, newest: str) -> bool:
    return (date.fromisoformat(newest) - date.fromisoformat(d)).days > LAG_DAYS.get(freq, 90)


def _latest(conn, ids: list[str]) -> dict[str, dict]:
    if not ids:
        return {}
    marks = ", ".join("?" for _ in ids)
    rows = conn.execute(
        f"""SELECT s.id, s.name, s.unit, s.frequency, s.source_id, s.source_url, s.last_date,
                   so.short AS source_short, so.official AS official, o.value AS value
            FROM series s
            JOIN sources so ON so.id = s.source_id
            JOIN observations o ON o.series_id = s.id AND o.date = s.last_date
            WHERE s.active = 1 AND s.id IN ({marks})""",
        ids,
    ).fetchall()
    return {r["id"]: dict(r) for r in rows}


def _cell(country: str, series_id: str, row: dict | None, today: date) -> dict:
    if row is None:
        return {"country": country, "series_id": None, "value": None, "date": None, "frequency": None,
                "source": None, "official": None, "estimate": False, "lagging": False}
    d = row["last_date"]
    estimate = row["source_id"] == "imf" and int(d[:4]) >= today.year
    return {"country": country, "series_id": series_id, "value": row["value"], "date": d,
            "frequency": row["frequency"], "source": row["source_short"], "official": bool(row["official"]),
            "estimate": estimate, "lagging": False, "source_url": row["source_url"]}


def panel(conn, catalog: Catalog, today: date | None = None) -> dict:
    """Matriz indicador x país con el último dato de cada serie y el ranking regional (de mayor a menor,
    solo con datos vigentes; los rezagados van aparte)."""
    today = today or date.today()
    reg = catalog.regional
    if not reg:
        return {"countries": [], "indicators": [], "default_country": None}
    countries = list(reg["countries"])
    wanted = {(it["indicator"], c): series_id_for(it, c) for it in reg["indicators"] for c in countries}
    latest = _latest(conn, sorted(set(wanted.values())))
    specs = {s.id: s for s in catalog.series}

    indicators = []
    for it in reg["indicators"]:
        cells = {}
        for c in countries:
            sid = wanted[(it["indicator"], c)]
            cells[c] = _cell(c, sid, latest.get(sid), today)
            # distingue "la fuente no publica este país" (no hay serie en el catálogo) de "todavía sin datos"
            cells[c]["has_series"] = sid in specs
            if cells[c]["series_id"] and latest[sid]["source_id"] == "derived":
                # una serie calculada se rotula con la fuente de la que sale
                base = specs.get(dict(specs[sid].inputs).get("level", next(iter(dict(specs[sid].inputs).values()), "")))
                if base:
                    cells[c]["source"] = f"Calculado sobre {catalog.sources[base.source].short}"
                    cells[c]["source_url"] = base.source_url
                    cells[c]["official"] = catalog.sources[base.source].official
        have = [c for c in cells.values() if c["value"] is not None]
        ref = next((latest[c["series_id"]] for c in have), None)
        spec = next((specs[c["series_id"]] for c in have if c["series_id"] in specs), None)
        freq = ref["frequency"] if ref else (spec.frequency if spec else "")
        newest = max((c["date"] for c in have), default=None)
        for c in have:
            c["lagging"] = _lagging(freq, c["date"], newest)
        # El ranking solo incluye datos vigentes: un dato muy viejo (por ejemplo, la última tasa de
        # política de Argentina, de junio de 2025) no se puede ordenar contra datos de hoy.
        current = sorted((c for c in have if not c["lagging"]), key=lambda c: c["value"], reverse=True)
        ranking = [{**c, "rank": i + 1} for i, c in enumerate(current)]
        lagging = sorted((c for c in have if c["lagging"]), key=lambda c: c["value"], reverse=True)
        missing = [c for c in cells.values() if c["value"] is None]
        arg = next((r for r in ranking if r["country"] == BASE_COUNTRY), None)
        indicators.append({
            "indicator": it["indicator"], "label": it["label"], "group": it.get("group", ""),
            "note": it.get("note", ""), "country_notes": it.get("country_notes") or {},
            "unit": ref["unit"] if ref else "", "frequency": freq, "frequency_label": FREQ_LABEL.get(freq, ""),
            "cells": cells, "ranking": ranking, "lagging": lagging, "missing": [m["country"] for m in missing],
            "n": len(ranking), "n_with_data": len(have), "arg_rank": arg["rank"] if arg else None,
            "dates": sorted({c["date"] for c in have}),
            "mixed_dates": len({c["date"] for c in have}) > 1,
            "newest_date": newest,
        })
    return {
        "countries": [{"code": c, "name": catalog.countries.get(c, c)} for c in countries],
        "default_country": reg["default_country"],
        "indicators": indicators,
        "as_of": today.isoformat(),
    }


def _diff_unit(unit: str) -> str:
    """La diferencia de dos porcentajes se expresa en puntos porcentuales."""
    if unit.startswith("%"):
        return "pp"
    return "pb" if "básicos" in unit else unit


def versus(data: dict, country: str) -> list[dict]:
    """Argentina contra un país, indicador por indicador, a partir de la matriz ya armada."""
    rows = []
    for ind in data["indicators"]:
        a, b = ind["cells"].get(BASE_COUNTRY), ind["cells"].get(country)
        diff, diff_note = None, ""
        if a and b and a["value"] is not None and b["value"] is not None:
            if a["lagging"] or b["lagging"]:
                # restar un dato de hace un año contra uno de hoy no dice nada
                diff_note = "dato vencido"
            else:
                diff = a["value"] - b["value"]
        rows.append({
            "indicator": ind["indicator"], "label": ind["label"], "group": ind["group"], "unit": ind["unit"],
            "frequency": ind["frequency"], "frequency_label": ind["frequency_label"],
            "arg": a, "other": b, "diff": diff, "diff_note": diff_note, "diff_unit": _diff_unit(ind["unit"]),
            "same_date": bool(a and b and a["date"] and a["date"] == b["date"]),
            "country_notes": {k: v for k, v in ind["country_notes"].items() if k in (BASE_COUNTRY, country)},
        })
    return rows


def history(conn, catalog: Catalog, indicator: str, countries: list[str] | None = None,
            start: str | None = None, today: date | None = None) -> dict | None:
    """Serie histórica de un indicador para varios países (insumo del gráfico multi-país)."""
    today = today or date.today()
    reg = catalog.regional
    item = next((i for i in reg.get("indicators", []) if i["indicator"] == indicator), None)
    if item is None:
        return None
    chosen = [c for c in (countries or reg["countries"]) if c in reg["countries"]]
    ids = {c: series_id_for(item, c) for c in chosen}
    latest = _latest(conn, list(ids.values()))
    freq = next((latest[s]["frequency"] for s in ids.values() if s in latest), "")
    start = start or _start_for(freq, today)
    out = {}
    for c, sid in ids.items():
        if sid not in latest:
            out[c] = {"series_id": None, "points": []}
            continue
        rows = conn.execute("SELECT date, value FROM observations WHERE series_id = ? AND date >= ? ORDER BY date",
                            (sid, start)).fetchall()
        out[c] = {"series_id": sid, "points": [{"date": r["date"], "value": r["value"]} for r in rows]}
    ref = next((latest[s] for s in ids.values() if s in latest), None)
    return {"indicator": indicator, "label": item["label"], "unit": ref["unit"] if ref else "",
            "frequency": freq, "frequency_label": FREQ_LABEL.get(freq, ""), "note": item.get("note", ""),
            "start": start, "series": out}
