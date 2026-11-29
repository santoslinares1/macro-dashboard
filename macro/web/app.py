"""FastAPI: API JSON en /api y páginas HTML renderizadas en el servidor."""

from __future__ import annotations

import csv
import io
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Iterator

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .. import __version__, alerts, calendario, db, queries, regional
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
DOW = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MONTH_NAMES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
               "octubre", "noviembre", "diciembre"]
COUNTRIES = ("ARG", "BRA", "CHL", "MEX", "USA")
FREQ_LABEL = {"D": "Diaria", "M": "Mensual", "Q": "Trimestral", "A": "Anual"}


_READY: set[str] = set()  # bases cuyo esquema ya se verificó en este proceso


def get_conn() -> Iterator[db.Connection]:
    conn = db.connect()
    if conn.target not in _READY:
        db.init_db(conn)
        _READY.add(conn.target)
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


def _regional_country(code: str) -> str:
    code = code.upper()
    if code not in catalog.regional.get("countries", []):
        raise HTTPException(404, f"país fuera del panel regional: {code}")
    return code


@app.get("/api/regional", tags=["región"])
def api_regional(conn=Depends(get_conn)):
    """Panel regional: para cada indicador, el último dato de cada país con su fecha, frecuencia y
    fuente, y el ranking de mayor a menor. Un país sin serie o sin datos viene con `value: null`."""
    return regional.panel(conn, catalog)


@app.get("/api/regional/vs/{country}", tags=["región"])
def api_regional_vs(country: str, conn=Depends(get_conn)):
    """Argentina contra un país de la región, indicador por indicador."""
    code = _regional_country(country)
    return {"country": code, "name": catalog.countries.get(code, code),
            "rows": regional.versus(regional.panel(conn, catalog), code)}


@app.get("/api/regional/{indicator}", tags=["región"])
def api_regional_indicator(
        indicator: str,
        countries: str = Query("", description="Códigos ISO3 separados por coma. Vacío = todos los del panel."),
        start: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$", description="YYYY-MM-DD"),
        conn=Depends(get_conn)):
    """Serie histórica de un indicador para varios países, lista para graficar."""
    chosen = [c.strip().upper() for c in countries.split(",") if c.strip()]
    out = regional.history(conn, catalog, indicator, chosen or None, start)
    if out is None:
        raise HTTPException(404, "indicador fuera del panel regional")
    return out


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


@app.get("/api/alerts", tags=["novedades"])
def api_alerts(
    limit: int = Query(100, ge=1, le=500),
    kind: str = Query("", pattern="^(new|revision)?$", description="new = dato nuevo, revision = valor revisado"),
    series: str = "", source: str = "", country: str = "",
    freq: str = Query("", description="frecuencias separadas por coma, por ejemplo M,Q,A"),
    run_id: int | None = None,
    since: str = Query("", description="solo novedades detectadas desde esta fecha/hora ISO"),
    conn=Depends(get_conn),
):
    """Datos nuevos y revisiones detectados en cada ingesta, del más reciente al más antiguo."""
    freqs = [f for f in freq.upper().split(",") if f in FREQ_LABEL] or None
    return alerts.list_alerts(conn, limit, kind or None, series or None, source or None,
                              country or None, freqs, run_id, since or None)


@app.get("/api/calendar", tags=["calendario"])
def api_calendar(
    desde: str = Query("", alias="from", description="YYYY-MM-DD"),
    hasta: str = Query("", alias="to", description="YYYY-MM-DD"),
    source: str = Query("", pattern="^(indec|bcra)?$"),
    series: str = Query("", description="solo publicaciones que actualizan esta serie"),
    linked: bool = Query(False, description="solo publicaciones vinculadas a series del dashboard"),
    q: str = "",
    limit: int = Query(500, ge=1, le=5000),
    conn=Depends(get_conn),
):
    """Calendario de publicaciones de INDEC y BCRA. Sin `from`, arranca hoy."""
    start = desde or calendario.now_ar().date().isoformat()
    return {
        "sources": calendario.coverage(conn),
        "events": calendario.list_events(conn, catalog, start, hasta or None, source or None,
                                         linked, series or None, q or None, limit=limit),
    }


@app.get("/calendario.ics", tags=["calendario"])
def calendar_ics(request: Request, source: str = Query("", pattern="^(indec|bcra)?$"),
                 linked: bool = False, series: str = "", todo: bool = False, conn=Depends(get_conn)):
    """Exportación iCalendar (Google Calendar, Outlook, Apple). Desde 7 días atrás, o todo con `todo=1`."""
    today = calendario.now_ar().date()
    start = None if todo else (today - timedelta(days=7)).isoformat()
    ev = calendario.list_events(conn, catalog, start, None, source or None, linked, series or None)
    return Response(calendario.to_ics(ev, str(request.base_url)), media_type="text/calendar; charset=utf-8",
                    headers={"Content-Disposition": 'inline; filename="macro-dashboard.ics"'})


@app.get("/feed.atom", tags=["novedades"])
def feed_atom(request: Request, diarias: bool = False, limit: int = Query(50, ge=1, le=200),
              conn=Depends(get_conn)):
    """Feed Atom de novedades. Sin series diarias salvo `diarias=1`."""
    items = alerts.list_alerts(conn, limit, frequencies=None if diarias else ["M", "Q", "A"])
    return Response(alerts.atom_feed(items, str(request.base_url)), media_type="application/atom+xml; charset=utf-8")


# ---------- páginas ----------

def _cards(conn, ids):
    out = []
    for sid in ids:
        s = queries.get_series(conn, sid)
        if s and s["last"]:
            s["spark"] = queries.sparkline(conn, sid, 90 if s["frequency"] == "D" else 36)
            out.append(s)
    return out


def _home_next(conn) -> list[dict]:
    now = calendario.now_ar()
    return calendario.list_events(conn, catalog, now.date().isoformat(), None, only_linked=True, now=now, limit=6)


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
        "home_news": alerts.list_alerts(conn, 6, frequencies=["M", "Q", "A"]),
        "home_next": _home_next(conn),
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
        "news": alerts.list_alerts(conn, 5, series_id=series_id),
        "next_release": next(iter(calendario.list_events(
            conn, catalog, calendario.now_ar().date().isoformat(), None, series_id=series_id, limit=1)), None),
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


@app.get("/paises", response_class=HTMLResponse, include_in_schema=False)
def regional_page(request: Request, pais: str = "", indicador: str = "", conn=Depends(get_conn)):
    data = regional.panel(conn, catalog)
    codes = [c["code"] for c in data["countries"]]
    pais = pais.upper() if pais.upper() in codes and pais.upper() != regional.BASE_COUNTRY else data["default_country"]
    ind = next((i for i in data["indicators"] if i["indicator"] == indicador), data["indicators"][0])
    hist = regional.history(conn, catalog, ind["indicator"])
    return templates.TemplateResponse(request, "paises.html", {
        "data": data, "pais": pais, "pais_name": catalog.countries.get(pais, pais), "ind": ind,
        "vs": regional.versus(data, pais), "hist": hist, "base": regional.BASE_COUNTRY,
        "options": [c for c in data["countries"] if c["code"] != regional.BASE_COUNTRY],
    })


@app.get("/estado", response_class=HTMLResponse, include_in_schema=False)
def status_page(request: Request, conn=Depends(get_conn)):
    return templates.TemplateResponse(request, "status.html", {
        "runs": queries.runs(conn), "fresh": queries.freshness(conn),
    })


@app.get("/novedades", response_class=HTMLResponse, include_in_schema=False)
def news_page(request: Request, kind: str = "", source: str = "", country: str = "", diarias: bool = False,
              conn=Depends(get_conn)):
    items = alerts.list_alerts(conn, 200, kind if kind in ("new", "revision") else None, None,
                               source or None, country or None, None if diarias else ["M", "Q", "A"])
    days: dict[str, list] = {}
    for a in items:
        days.setdefault(a["detected_at"][:10], []).append(a)
    total = conn.execute("SELECT COUNT(*) AS n FROM releases").fetchone()["n"]
    return templates.TemplateResponse(request, "novedades.html", {
        "days": days, "kind": kind, "source": source, "country": country, "diarias": diarias,
        "sources": catalog.sources, "total": total, "n": len(items),
    })


def _month_nav(mes: str) -> tuple[str, str]:
    y, m = int(mes[:4]), int(mes[5:7])
    prev = f"{y - 1}-12" if m == 1 else f"{y}-{m - 1:02d}"
    nxt = f"{y + 1}-01" if m == 12 else f"{y}-{m + 1:02d}"
    return prev, nxt


def _group_days(events: list[dict]) -> list[dict]:
    out: dict[str, dict] = {}
    for e in events:
        if e["date"] not in out:
            d = date.fromisoformat(e["date"])
            out[e["date"]] = {"date": e["date"], "dow": DOW[d.weekday()], "day": d.day,
                              "month": MONTH_NAMES[d.month - 1], "events": []}
        out[e["date"]]["events"].append(e)
    return list(out.values())


@app.get("/calendario", response_class=HTMLResponse, include_in_schema=False)
def calendar_page(request: Request, fuente: str = "", mes: str = "", series: bool = False, conn=Depends(get_conn)):
    now = calendario.now_ar()
    today = now.date()
    fuente = fuente if fuente in ("indec", "bcra") else ""
    if mes and re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", mes):
        first = date.fromisoformat(mes + "-01")
        last = (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        upcoming = calendario.list_events(conn, catalog, first.isoformat(), last.isoformat(), fuente or None,
                                          series, now=now)
        recent = []
        prev, nxt = _month_nav(mes)
        title = f"{MONTH_NAMES[first.month - 1].capitalize()} de {first.year}"
    else:
        mes = ""
        prev = nxt = ""
        title = ""
        upcoming = calendario.list_events(conn, catalog, today.isoformat(), (today + timedelta(days=45)).isoformat(),
                                          fuente or None, series, now=now)
        recent = calendario.list_events(conn, catalog, (today - timedelta(days=14)).isoformat(),
                                        (today - timedelta(days=1)).isoformat(), fuente or None, series,
                                        now=now, descending=True)
    return templates.TemplateResponse(request, "calendario.html", {
        "upcoming": _group_days(upcoming), "recent": _group_days(recent), "n_upcoming": len(upcoming),
        "fuente": fuente, "mes": mes, "series_only": series, "month_title": title, "prev": prev, "nxt": nxt,
        "this_month": today.strftime("%Y-%m"), "coverage": {c["source"]: c for c in calendario.coverage(conn)},
        "today": today.isoformat(), "sources_info": calendario.SOURCES,
    })
