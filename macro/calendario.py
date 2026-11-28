"""Calendario de publicaciones de INDEC y BCRA.

Fuentes (las dos son páginas públicas, sin API documentada):

* INDEC, "Calendario de difusión": https://www.indec.gob.ar/indec/web/Calendario-Fecha-0
  La página arma el calendario con un pedido AJAX a /Calendario/Fecha/0, que devuelve HTML
  con el JSON embebido en una variable JavaScript (`var CalendarJson = '...'`). Trae
  los años 2019 en adelante y las fechas ya confirmadas para lo que viene (hoy llega
  hasta setiembre de 2027).
* BCRA, "Calendario de informes": https://www.bcra.gob.ar/calendario-de-informes/
  Una tabla con el cronograma anual (REM, Informe Monetario Mensual, IPOM, Boletín
  Estadístico, etc.). El propio BCRA aclara que las fechas pueden reprogramarse.

Lo que NO hay: el BCRA no publica un calendario de reuniones ni de anuncios de la tasa de
política monetaria, y la página de comunicados solo lista los ya emitidos. Por eso esos
anuncios no figuran. Ninguna fecha se estima ni se completa a mano.

Uso:
    python -m macro.calendario            # baja las dos fuentes y actualiza la base
    python -m macro.calendario --source indec
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import logging
import re
import sqlite3
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from . import db
from .catalog import Catalog, load_catalog
from .connectors.base import ConnectorError, HttpClient

log = logging.getLogger("macro.calendario")

AR_TZ = timezone(timedelta(hours=-3))  # Argentina no tiene horario de verano

SOURCES = {
    "indec": {
        "name": "INDEC, Calendario de difusión",
        "short": "INDEC",
        "page": "https://www.indec.gob.ar/indec/web/Calendario-Fecha-0",
        "fetch": "https://www.indec.gob.ar/Calendario/Fecha/0",
    },
    "bcra": {
        "name": "BCRA, Calendario de informes",
        "short": "BCRA",
        "page": "https://www.bcra.gob.ar/calendario-de-informes/",
        "fetch": "https://www.bcra.gob.ar/calendario-de-informes/",
    },
}

MONTHS_ES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
             "septiembre", "octubre", "noviembre", "diciembre"]
MONTH_ABBR = {"ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6, "jul": 7, "ago": 8,
              "sep": 9, "set": 9, "oct": 10, "nov": 11, "dic": 12}
QUARTERS = {"primer": 1, "segundo": 4, "tercer": 7, "cuarto": 10}  # mes en que empieza el trimestre


@dataclass(frozen=True)
class Event:
    id: str
    source: str
    date: str            # YYYY-MM-DD
    time: str | None     # HH:MM (hora argentina)
    title: str
    period: str | None   # YYYY-MM-01
    url: str


# ---------- período de referencia ----------

def parse_period(title: str) -> str | None:
    """Período al que se refiere la publicación, a partir del final del título
    ("... Octubre de 2026", "... Tercer trimestre de 2026"). None si es ambiguo."""
    t = title.strip().rstrip(".").lower()
    if len(re.findall(r"\bde (?:19|20)\d\d", t)) != 1:
        return None
    m = re.search(r"(" + "|".join(MONTHS_ES) + r") de ((?:19|20)\d\d)$", t)
    if m:
        return f"{m.group(2)}-{MONTHS_ES.index(m.group(1)) + 1:02d}-01"
    m = re.search(r"(primer|segundo|tercer|cuarto) trimestre de ((?:19|20)\d\d)$", t)
    if m:
        return f"{m.group(2)}-{QUARTERS[m.group(1)]:02d}-01"
    return None


def _prev_month(d: str) -> str:
    y, m = int(d[:4]), int(d[5:7])
    y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return f"{y}-{m:02d}-01"


# ---------- parsers ----------

def parse_indec(page: str) -> list[Event]:
    m = re.search(r"var CalendarJson = '(.*?)';\s*\n", page, re.S) or re.search(r"var CalendarJson = '(.*?)';", page, re.S)
    if not m:
        raise ConnectorError("INDEC: no se encontró CalendarJson en la página (cambió el formato)")
    try:
        items = json.loads(m.group(1).replace("\\'", "'"))
    except ValueError as exc:
        raise ConnectorError(f"INDEC: CalendarJson no es JSON válido: {exc}") from exc
    events, seen = [], set()
    for it in items:
        if not it.get("publicado"):
            continue
        title = " ".join(str(it.get("titulo_espaniol") or "").split())
        fecha = str(it.get("fechaPublicacion") or "")[:10]
        if not title or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", fecha):
            continue
        hora = str(it.get("hora") or "")
        time = f"{hora[:2]}:{hora[2:4]}" if re.fullmatch(r"\d{4}", hora) else None
        eid = f"indec-{it['id']}"
        if eid in seen:
            continue
        seen.add(eid)
        archivo = (it.get("urlArchivo") or "").strip()
        url = f"https://www.indec.gob.ar/{archivo.lstrip('/')}" if archivo else SOURCES["indec"]["page"]
        events.append(Event(eid, "indec", fecha, time, title, parse_period(title), url))
    return sorted(events, key=lambda e: (e.date, e.time or "", e.title))


def parse_bcra(page: str) -> list[Event]:
    rows = re.findall(r"<tr>\s*<td>(.*?)</td>\s*<td>(.*?)</td>\s*</tr>", page, re.S)
    events, seen = [], set()
    for title_html, date_html in rows:
        title = " ".join(html.unescape(re.sub(r"<[^>]+>", "", title_html)).split())
        m = re.fullmatch(r"(\d{1,2}) ([a-záéíóú]{3,4})\.? (\d{4})", html.unescape(date_html).strip().lower())
        if not title or not m or m.group(2)[:3] not in MONTH_ABBR:
            continue
        d = date(int(m.group(3)), MONTH_ABBR[m.group(2)[:3]], int(m.group(1))).isoformat()
        slug = hashlib.sha1(title.lower().encode()).hexdigest()[:8]
        eid = f"bcra-{d}-{slug}"
        if eid in seen:
            continue
        seen.add(eid)
        # El REM de un mes se publica a principios del siguiente y se refiere al relevamiento
        # de fin del mes anterior (lo dice el propio informe: "publicado el 5 de noviembre,
        # relevamiento del 28 al 30 de octubre").
        period = _prev_month(d) if title.startswith("Relevamiento de Expectativas de Mercado") else None
        events.append(Event(eid, "bcra", d, None, title, period, SOURCES["bcra"]["page"]))
    return sorted(events, key=lambda e: (e.date, e.title))


PARSERS = {"indec": parse_indec, "bcra": parse_bcra}


# ---------- descarga y guardado ----------

def fetch_source(source: str, http: HttpClient | None = None) -> list[Event]:
    own = http is None
    http = http or HttpClient(min_interval=1.0)
    try:
        headers = {"X-Requested-With": "XMLHttpRequest"} if source == "indec" else None
        page = http.get_text(SOURCES[source]["fetch"], headers=headers)
    finally:
        if own:
            http.close()
    events = PARSERS[source](page)
    if not events:
        raise ConnectorError(f"{source}: la página no devolvió ninguna publicación")
    return events


def store(conn: sqlite3.Connection, source: str, events: list[Event], today: str | None = None) -> dict:
    """Guarda los eventos. Lo ya publicado (fecha anterior a hoy) se conserva siempre;
    de las fechas futuras se borra lo que la fuente ya no lista (reprogramaciones)."""
    today = today or datetime.now(AR_TZ).date().isoformat()
    now = db.utcnow()
    ids = {e.id for e in events}
    with db.transaction(conn):
        for e in events:
            conn.execute(
                """INSERT INTO calendar_events(id, source, event_date, event_time, title, period, url, fetched_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET event_date=excluded.event_date, event_time=excluded.event_time,
                       title=excluded.title, period=excluded.period, url=excluded.url, fetched_at=excluded.fetched_at""",
                (e.id, e.source, e.date, e.time, e.title, e.period, e.url, now),
            )
        stale = [r["id"] for r in conn.execute(
            "SELECT id FROM calendar_events WHERE source = ? AND event_date >= ?", (source, today)) if r["id"] not in ids]
        conn.executemany("DELETE FROM calendar_events WHERE id = ?", [(i,) for i in stale])
        dates = [e.date for e in events]
        conn.execute(
            """INSERT INTO calendar_sources(source, name, url, fetched_at, n_events, first_date, last_date)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(source) DO UPDATE SET name=excluded.name, url=excluded.url, fetched_at=excluded.fetched_at,
                   n_events=excluded.n_events, first_date=excluded.first_date, last_date=excluded.last_date""",
            (source, SOURCES[source]["name"], SOURCES[source]["page"], now, len(events), min(dates), max(dates)),
        )
    return {"events": len(events), "removed": len(stale)}


def refresh(conn: sqlite3.Connection, sources: list[str] | None = None, http: HttpClient | None = None,
            today: str | None = None) -> dict[str, dict]:
    """Actualiza cada fuente por separado: si una falla, queda lo que había y se sigue."""
    db.init_db(conn)
    out: dict[str, dict] = {}
    for source in sources or list(SOURCES):
        try:
            out[source] = store(conn, source, fetch_source(source, http), today)
        except Exception as exc:  # noqa: BLE001
            log.error("%s: %s", source, exc)
            out[source] = {"error": str(exc)}
    return out


# ---------- consulta ----------

def _rules(catalog: Catalog) -> list[tuple[str, re.Pattern, list[str]]]:
    return [(r["source"], re.compile(r["match"]), r["series"]) for r in catalog.calendar_links]


def linked_series(catalog: Catalog, source: str, title: str) -> list[str]:
    for src, pat, ids in _rules(catalog):
        if src == source and pat.search(title):
            return ids
    return []


STATUS_LABEL = {
    "hoy": "Hoy",
    "proximo": "Próximo",
    "cargado": "Cargado en la base",
    "parcial": "Cargado en parte",
    "pendiente": "Salió, falta cargar",
    "pasado": "Fecha pasada",
}


def now_ar() -> datetime:
    return datetime.now(AR_TZ)


def list_events(
    conn: sqlite3.Connection,
    catalog: Catalog,
    start: str | None = None,
    end: str | None = None,
    source: str | None = None,
    only_linked: bool = False,
    series_id: str | None = None,
    q: str | None = None,
    now: datetime | None = None,
    limit: int | None = None,
    descending: bool = False,
) -> list[dict]:
    now = now or now_ar()
    where, args = [], []
    if start:
        where.append("event_date >= ?")
        args.append(start)
    if end:
        where.append("event_date <= ?")
        args.append(end)
    if source:
        where.append("source = ?")
        args.append(source)
    if q:
        where.append("title LIKE ?")
        args.append(f"%{q}%")
    sql = "SELECT * FROM calendar_events" + (" WHERE " + " AND ".join(where) if where else "")
    sql += " ORDER BY event_date " + ("DESC" if descending else "ASC") + ", COALESCE(event_time, '') , title"
    last = {r["id"]: r["last_date"] for r in conn.execute("SELECT id, last_date FROM series")}
    names = {s.id: s.name for s in catalog.series}
    out = []
    for r in conn.execute(sql, args):
        ids = linked_series(catalog, r["source"], r["title"])
        if series_id and series_id not in ids:
            continue
        if only_linked and not ids:
            continue
        out.append(_event_dict(conn, dict(r), ids, last, names, now))
        if limit and len(out) >= limit:
            break
    return out


def _event_dict(conn, r: dict, ids: list[str], last: dict, names: dict, now: datetime) -> dict:
    when = datetime.fromisoformat(r["event_date"] + "T" + (r["event_time"] or "00:00")).replace(tzinfo=AR_TZ)
    today = now.date().isoformat()
    series = []
    for sid in ids:
        loaded = bool(r["period"] and last.get(sid) and last[sid] >= r["period"])
        det = None
        if loaded:
            row = conn.execute(
                "SELECT MIN(detected_at) AS d FROM releases WHERE series_id = ? AND kind = 'new' AND obs_date >= ?",
                (sid, r["period"])).fetchone()
            det = row["d"]
        series.append({"id": sid, "name": names.get(sid, sid), "loaded": loaded, "detected_at": det,
                       "url": f"/serie/{sid}"})
    if r["event_date"] > today or (r["event_date"] == today and r["event_time"] and now < when):
        status = "proximo" if r["event_date"] != today else "hoy"
    elif ids and r["period"]:
        n = sum(s["loaded"] for s in series)
        status = "cargado" if n == len(series) else "parcial" if n else "pendiente"
    elif r["event_date"] == today:
        status = "hoy"
    else:
        status = "pasado"
    return {
        "id": r["id"], "source": r["source"], "source_name": SOURCES[r["source"]]["short"],
        "date": r["event_date"], "time": r["event_time"], "title": r["title"], "period": r["period"],
        "url": r["url"], "status": status, "status_label": STATUS_LABEL[status], "series": series,
    }


def coverage(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM calendar_sources ORDER BY source")]


# ---------- iCalendar ----------

def _ics_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> list[str]:
    """Doblado de líneas a 75 octetos (RFC 5545 §3.1), sin partir caracteres UTF-8."""
    raw, out, cur = line, [], ""
    for ch in raw:
        if len((cur + ch).encode()) > (75 if not out else 74):
            out.append(cur)
            cur = ch
        else:
            cur += ch
    out.append(cur)
    return [out[0]] + [" " + x for x in out[1:]]


def to_ics(events: list[dict], base_url: str = "", name: str = "Macro Dashboard · Publicaciones INDEC y BCRA") -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//macro-dashboard//calendario//ES", "CALSCALE:GREGORIAN",
        f"X-WR-CALNAME:{_ics_escape(name)}", "X-WR-TIMEZONE:America/Argentina/Buenos_Aires",
        "BEGIN:VTIMEZONE", "TZID:America/Argentina/Buenos_Aires",
        "BEGIN:STANDARD", "DTSTART:19700101T000000", "TZOFFSETFROM:-0300", "TZOFFSETTO:-0300", "TZNAME:-03",
        "END:STANDARD", "END:VTIMEZONE",
    ]
    for e in events:
        d = e["date"].replace("-", "")
        lines += ["BEGIN:VEVENT", f"UID:{e['id']}@macro-dashboard", f"DTSTAMP:{stamp}"]
        if e["time"]:
            lines += [f"DTSTART;TZID=America/Argentina/Buenos_Aires:{d}T{e['time'].replace(':', '')}00", "DURATION:PT30M"]
        else:
            nxt = (date.fromisoformat(e["date"]) + timedelta(days=1)).strftime("%Y%m%d")
            lines += [f"DTSTART;VALUE=DATE:{d}", f"DTEND;VALUE=DATE:{nxt}"]
        lines.append(f"SUMMARY:{_ics_escape(e['source_name'] + ': ' + e['title'])}")
        desc = f"Fuente: {SOURCES[e['source']]['name']}."
        if e["source"] == "bcra":
            desc += " Fecha prevista; el BCRA puede reprogramarla. Se publica al cierre del día hábil."
        if e["series"]:
            desc += " Series del dashboard: " + ", ".join(s["name"] for s in e["series"]) + "."
        lines += [f"DESCRIPTION:{_ics_escape(desc)}", f"URL:{e['url']}", "TRANSP:TRANSPARENT", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(part for line in lines for part in _fold(line)) + "\r\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Actualiza el calendario de publicaciones")
    p.add_argument("--source", action="append", choices=list(SOURCES), help="solo esta fuente")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    conn = db.connect()
    res = refresh(conn, args.source)
    for src, r in res.items():
        print(f"{src}: " + (f"error: {r['error']}" if "error" in r else f"{r['events']} publicaciones, {r['removed']} fechas futuras retiradas"))
    # Falla solo si ninguna fuente respondió.
    return 1 if all("error" in r for r in res.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
