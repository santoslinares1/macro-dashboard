"""FastAPI: API JSON en /api y páginas HTML renderizadas en el servidor."""

from __future__ import annotations

import csv
import io
import sqlite3
from pathlib import Path
from typing import Iterator

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .. import __version__, db, queries
from ..catalog import load_catalog
from ..fmt import fmt_change, fmt_date, fmt_num

HERE = Path(__file__).parent

app = FastAPI(
    title="Macro Dashboard API",
    version=__version__,
    description="Series macroeconómicas de fuentes oficiales (INDEC, BCRA, Banco Mundial, FMI, FRED) "
    "normalizadas en un esquema único.",
)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")
catalog = load_catalog()

HIGHLIGHTS = [
    "arg-inflacion-mensual", "arg-inflacion-interanual", "arg-tc-mayorista", "arg-reservas",
    "arg-tamar", "arg-emae-desest", "arg-desocupacion", "arg-saldo-comercial",
]
MARKETS = ["mkt-sp500", "mkt-bovespa", "mkt-oro", "mkt-petroleo-wti", "mkt-soja", "arg-tc-minorista"]
DERIVED = [
    "arg-brecha-blue", "arg-brecha-mep", "arg-brecha-ccl",
    "arg-tasa-real-badlar", "arg-tasa-real-tamar", "arg-tasa-real-plazo-fijo",
    "arg-inflacion-anualizada", "arg-inflacion-anualizada-3m", "arg-inflacion-ia-compuesta",
    "arg-riesgo-pais",
]
DERIVED_CHARTS = [
    ("Brecha cambiaria contra el A3500", "%", ["arg-brecha-blue", "arg-brecha-mep", "arg-brecha-ccl"]),
    ("Tasas reales ex ante (Fisher, vs. REM)", "%", ["arg-tasa-real-badlar", "arg-tasa-real-tamar", "arg-tasa-real-plazo-fijo"]),
    ("Inflación anualizada", "%", ["arg-inflacion-anualizada", "arg-inflacion-anualizada-3m", "arg-inflacion-ia-compuesta"]),
]
COUNTRIES = ("ARG", "BRA", "CHL", "MEX", "USA")
FREQ_LABEL = {"D": "Diaria", "M": "Mensual", "Q": "Trimestral", "A": "Anual"}


def get_conn() -> Iterator[sqlite3.Connection]:
    conn = db.connect()
    db.init_db(conn)
    try:
        yield conn
    finally:
        conn.close()


@app.middleware("http")
async def cache_headers(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/api/") and response.status_code == 200:
        response.headers["Cache-Control"] = "public, max-age=300"
    return response


# ---------- formato (filtros Jinja) ----------

templates.env.filters.update(num=fmt_num, fdate=fmt_date, chg=fmt_change)
templates.env.globals.update(countries=catalog.countries, freq_label=FREQ_LABEL, version=__version__)


# ---------- API JSON ----------

@app.get("/api/health", tags=["meta"])
def health(conn=Depends(get_conn)):
    n = conn.execute("SELECT COUNT(*) AS n FROM observations").fetchone()["n"]
    return {"status": "ok", "observations": n, "data_version": db.data_version(conn)}


@app.get("/api/series", tags=["series"])
def api_series(q: str = "", country: str = "", category: str = "", source: str = "", conn=Depends(get_conn)):
    """Lista y búsqueda de series con su último dato."""
    return queries.list_series(conn, q=q, country=country, category=category, source=source)


@app.get("/api/series/{series_id}", tags=["series"])
def api_series_detail(series_id: str, conn=Depends(get_conn)):
    s = queries.get_series(conn, series_id)
    if not s:
        raise HTTPException(404, "serie inexistente")
    spec = catalog.get(series_id)
    if spec and spec.formula:
        s["formula"] = spec.formula
        s["inputs"] = dict(spec.inputs)
    return s


@app.get("/api/series/{series_id}/observations", tags=["series"])
def api_observations(series_id: str, start: str | None = Query(None, description="YYYY-MM-DD"),
                     end: str | None = None, conn=Depends(get_conn)):
    if not queries.get_series(conn, series_id):
        raise HTTPException(404, "serie inexistente")
    return queries.observations(conn, series_id, start, end)


@app.get("/api/series/{series_id}/observations.csv", tags=["series"], response_class=PlainTextResponse)
def api_observations_csv(series_id: str, conn=Depends(get_conn)):
    s = queries.get_series(conn, series_id)
    if not s:
        raise HTTPException(404, "serie inexistente")
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["date", "value", "unit", "source"])
    for o in queries.observations(conn, series_id):
        w.writerow([o["date"], o["value"], s["unit"], s["source_name"]])
    return PlainTextResponse(buf.getvalue(), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{series_id}.csv"'})


@app.get("/api/series/{series_id}/forecast", tags=["pronóstico"])
def api_forecast(series_id: str, conn=Depends(get_conn)):
    f = queries.forecast(conn, series_id)
    if not f:
        raise HTTPException(404, "la serie no tiene pronóstico")
    return f


@app.get("/api/indicators/{indicator}", tags=["comparación"])
def api_indicator(indicator: str, conn=Depends(get_conn)):
    """Todas las series de un indicador (una por país) con su último dato."""
    rows = queries.indicator_series(conn, indicator)
    if not rows:
        raise HTTPException(404, "indicador inexistente")
    return rows


@app.get("/api/compare", tags=["comparación"])
def api_compare(conn=Depends(get_conn)):
    return queries.compare(conn, queries.catalog_tuple(catalog), COUNTRIES)


@app.get("/api/runs", tags=["meta"])
def api_runs(conn=Depends(get_conn)):
    return queries.runs(conn)


@app.get("/api/derived", tags=["series"])
def api_derived(conn=Depends(get_conn)):
    """Series calculadas a partir de otras series, más el riesgo país (ingestado, no oficial)."""
    out = []
    for sid in DERIVED:
        s = queries.get_series(conn, sid)
        if s and s.get("last"):
            spec = catalog.get(sid)
            if spec:
                s["formula"] = spec.formula or None
                s["inputs"] = dict(spec.inputs)
            out.append(s)
    return out


# ---------- páginas ----------

def _cards(conn, ids):
    out = []
    for sid in ids:
        s = queries.get_series(conn, sid)
        if s and s["last"]:
            s["spark"] = queries.sparkline(conn, sid, 90 if s["frequency"] == "D" else 36)
            out.append(s)
    return out


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def home(request: Request, conn=Depends(get_conn)):
    last_run = conn.execute("SELECT * FROM ingestion_runs ORDER BY id DESC LIMIT 1").fetchone()
    charts = []
    for title, unit, ids in DERIVED_CHARTS:
        series = [queries.get_series(conn, i) for i in ids]
        series = [s for s in series if s and s.get("last")]
        if not series:
            continue
        data = {s["id"]: queries.observations(conn, s["id"], start="2018-01-01") for s in series}
        charts.append({"title": title, "unit": unit, "ids": [s["id"] for s in series],
                       "labels": {s["id"]: s["name"] for s in series}, "data": data})
    return templates.TemplateResponse(request, "home.html", {
        "highlights": _cards(conn, HIGHLIGHTS),
        "markets": _cards(conn, MARKETS),
        "derived": _cards(conn, DERIVED),
        "derived_charts": charts,
        "compare": queries.compare(conn, queries.catalog_tuple(catalog), COUNTRIES),
        "compare_countries": COUNTRIES,
        "n_series": len(queries.list_series(conn)),
        "last_run": dict(last_run) if last_run else None,
    })


@app.get("/indicadores", response_class=HTMLResponse, include_in_schema=False)
def indicators_page(request: Request, q: str = "", country: str = "", category: str = "", source: str = "",
                    conn=Depends(get_conn)):
    rows = queries.list_series(conn, q=q, country=country, category=category, source=source)
    cats = sorted({s.category for s in catalog.series})
    return templates.TemplateResponse(request, "indicators.html", {
        "rows": rows, "q": q, "country": country, "category": category, "source": source,
        "categories": cats, "sources": catalog.sources,
    })


@app.get("/serie/{series_id}", response_class=HTMLResponse, include_in_schema=False)
def series_page(request: Request, series_id: str, conn=Depends(get_conn)):
    s = queries.get_series(conn, series_id)
    if not s:
        raise HTTPException(404, "serie inexistente")
    obs = queries.observations(conn, series_id)
    related = [r for r in queries.indicator_series(conn, s["indicator"]) if r["id"] != series_id]
    spec = catalog.get(series_id)
    inputs = []
    if spec and spec.inputs:
        for role, sid in spec.inputs:
            parent = queries.get_series(conn, sid) or {"id": sid, "name": sid}
            inputs.append({"role": role, **parent})
    return templates.TemplateResponse(request, "series.html", {
        "s": s, "obs": obs, "fc": queries.forecast(conn, series_id), "related": related,
        "n_obs": len(obs), "first_date": obs[0]["date"] if obs else None,
        "formula": spec.formula if spec else "", "inputs": inputs,
    })


@app.get("/comparar/{indicator}", response_class=HTMLResponse, include_in_schema=False)
def compare_page(request: Request, indicator: str, conn=Depends(get_conn)):
    rows = queries.indicator_series(conn, indicator)
    if not rows:
        raise HTTPException(404, "indicador inexistente")
    data = {r["id"]: queries.observations(conn, r["id"], start="2000-01-01") for r in rows}
    label = next((c["label"] for c in catalog.compare if c["indicator"] == indicator), rows[0]["name"])
    return templates.TemplateResponse(request, "compare.html", {
        "rows": rows, "data": data, "label": label, "indicator": indicator,
        "options": catalog.compare,
    })


@app.get("/estado", response_class=HTMLResponse, include_in_schema=False)
def status_page(request: Request, conn=Depends(get_conn)):
    return templates.TemplateResponse(request, "status.html", {
        "runs": queries.runs(conn), "fresh": queries.freshness(conn),
    })
